from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
import threading
from datetime import date, datetime

import numpy as np
import pandas as pd
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import db, synthetic
from ..analytics import constants as C
from ..analytics import anomalies, baselines, data, hrv, insights as ins_mod, load, patterns
from ..analytics.baselines import METRICS
from ..chat import agent, review as review_mod, usage as llm_usage
from ..coach import rules
from ..glossary import get_glossary
from ..config import ROOT, settings
from ..ingest import export_import, garmin_sync
from ..chat.tools import _clean

router = APIRouter(prefix="/api")
SYNC = {"state": "idle", "message": "", "started": None, "result": None}
IMPORT = {"state": "idle", "message": "", "stage": "", "done": 0, "total": 0, "result": None}
_lock = threading.Lock()


def _conn():
    return db.connect()


def _frame_or_404(conn):
    df = data.load_frame(conn)
    if df.empty:
        raise HTTPException(404, "No data yet. Import your Garmin export, sync, or load demo data.")
    return df


# ---------- overview ----------
@router.get("/status")
def status():
    with db.session() as c:
        n = c.execute("SELECT COUNT(*) n, MIN(date) a, MAX(date) b FROM daily").fetchone()
        ls = c.execute("SELECT value FROM sync_state WHERE key='last_synced'").fetchone()
        demo = c.execute("SELECT COUNT(*) FROM activities WHERE source='synthetic'").fetchone()[0] > 0
        return {"days": n["n"], "first": n["a"], "last": n["b"], "last_synced": ls["value"] if ls else None,
                "demo": demo, "chat_configured": bool(settings.anthropic_api_key),
                "garmin_logged_in": garmin_sync.has_tokens(), "sync": SYNC, "import": IMPORT}


@router.get("/summary")
def summary():
    with db.session() as c:
        df = _frame_or_404(c)
        rec = rules.recommendations(c)
        top = [i for i in ins_mod.generate(c)["insights"] if i["severity"] in ("alert", "watch")][:4]
        return _clean({
            "readiness": rec["readiness"], "recommendations": rec["recommendations"], "phase": rec["phase"],
            "baselines": baselines.baseline_summary(df), "hrv": hrv.hrv_status(df),
            "load": load.load_status(df), "illness": anomalies.illness_status(df), "alerts": top,
            "last_date": df.index.max().strftime("%Y-%m-%d"),
        })


@router.get("/series")
def series(metrics: str = "hrv_overnight_avg,rhr", days: int = 120):
    with db.session() as c:
        df = _frame_or_404(c)
        out = {}
        for m in [x for x in metrics.split(",") if x in df.columns][:8]:
            med, sd = baselines.rolling_baseline(df[m])
            t = df.tail(days)
            cps = patterns.change_points(df[m]) if m in METRICS and df[m].notna().sum() >= 60 else []
            out[m] = {
                "label": METRICS.get(m, (m,))[0], "unit": METRICS.get(m, ("", ""))[1],
                "dates": [d.strftime("%Y-%m-%d") for d in t.index],
                "values": t[m].tolist(), "base": med.loc[t.index].tolist(),
                "lo": (med - sd).loc[t.index].tolist(), "hi": (med + sd).loc[t.index].tolist(),
                "change_points": [cp for cp in cps if cp["date"] >= t.index[0].strftime("%Y-%m-%d")],
            }
        return _clean(out)


@router.get("/insights")
def get_insights():
    with db.session() as c:
        return _clean(ins_mod.generate(c))


@router.post("/insights/{iid}/dismiss")
def dismiss(iid: str):
    with db.session() as c:
        c.execute("INSERT OR IGNORE INTO dismissed_insights VALUES (?)", (iid,))
    return {"ok": True}


@router.get("/training")
def training(weeks: int = 12):
    with db.session() as c:
        df = _frame_or_404(c)
        wk = load.weekly_summary(df, weeks).reset_index()
        wk["date"] = wk["date"].dt.strftime("%Y-%m-%d")
        status = load.load_status(df)
        ac = load.acwr(df["load"]).tail(120) if status is not None else None
        acts = data.load_activities(c)
        recent = []
        if not acts.empty:
            r = acts.tail(25).iloc[::-1]
            recent = r[["start", "type", "name", "duration_s", "distance_m", "avg_hr", "load"]].assign(
                start=lambda x: x["start"].dt.strftime("%Y-%m-%d %H:%M")).to_dict("records")
        return _clean({
            "weekly": wk.to_dict("records"), "status": status,
            "enough_activity": status is not None,
            "thresholds": {"acwr_low": C.ACWR_LOW, "acwr_high": C.ACWR_HIGH, "acwr_spike": C.ACWR_SPIKE, "monotony_high": C.MONOTONY_HIGH,
                           "min_active_days": C.MIN_ACTIVE_DAYS_28, "window_days": C.CHRONIC_DAYS},
            "intensity": load.intensity_distribution(df),
            "acwr": None if ac is None else {"dates": [d.strftime("%Y-%m-%d") for d in ac.index],
                                             "acwr": ac["acwr"].tolist(), "acute": ac["acute"].tolist(),
                                             "chronic": ac["chronic"].tolist()},
            "recent_activities": recent,
        })


@router.get("/patterns")
def patterns_view():
    with db.session() as c:
        df = _frame_or_404(c)
        drivers = [d for d in ins_mod.DRIVERS if d in df and df[d].notna().sum() >= patterns.MIN_PAIRS]
        outcomes = [o for o in ins_mod.OUTCOMES if o in df and df[o].notna().sum() >= patterns.MIN_PAIRS]
        grid = patterns.lag_grid(df, drivers, outcomes, skip=ins_mod.TRIVIAL)
        wk = patterns.weekday_effects(df, [m for m in ("sleep_h", "hrv_overnight_avg", "rhr", "stress_avg", "steps") if m in df])
        labels = {m: ins_mod.label(m) for m in {*drivers, *outcomes}}
        return _clean({"grid": grid, "drivers": drivers, "outcomes": outcomes, "labels": labels, "weekday": wk,
                       "tests": len(grid), "days": len(df)})


@router.get("/recommendations")
def recommendations():
    with db.session() as c:
        return _clean(rules.recommendations(c))


# ---------- profile / journal ----------
class Profile(BaseModel):
    goals: list[str] = []
    race_name: str | None = None
    race_date: str | None = None
    race_distance_km: float | None = None
    target_time: str | None = None
    weekly_days_available: int | None = None
    injuries: str | None = None
    max_hr: int | None = None
    sleep_target_h: float | None = None
    notes: str | None = None


@router.get("/profile")
def get_profile():
    with db.session() as c:
        return data.load_profile(c)


@router.put("/profile")
def put_profile(p: Profile):
    if p.race_date:
        try:
            date.fromisoformat(p.race_date)
        except ValueError:
            raise HTTPException(422, "race_date must be YYYY-MM-DD")
    with db.session() as c:
        c.execute("INSERT OR REPLACE INTO profile(id, json) VALUES (1, ?)", (json.dumps(p.model_dump()),))
    return p


class Journal(BaseModel):
    date: str
    weight_kg: float | None = None
    body_fat: float | None = None
    soreness: int | None = None
    mood: int | None = None
    illness: int | None = None
    alcohol: int | None = None
    caffeine: int | None = None
    rpe: int | None = None
    notes: str | None = None


@router.get("/journal")
def get_journal(days: int = 60):
    with db.session() as c:
        rows = c.execute("SELECT * FROM journal ORDER BY date DESC LIMIT ?", (days,)).fetchall()
        return [dict(r) for r in rows]


@router.put("/journal")
def put_journal(j: Journal):
    try:
        date.fromisoformat(j.date)
    except ValueError:
        raise HTTPException(422, "date must be YYYY-MM-DD")
    vals = {k: v for k, v in j.model_dump().items() if k != "date" and v is not None}
    with db.session() as c:
        c.execute("INSERT OR IGNORE INTO journal(date) VALUES (?)", (j.date,))
        if vals:
            c.execute(f"UPDATE journal SET {', '.join(k + '=?' for k in vals)} WHERE date=?", [*vals.values(), j.date])
    return {"ok": True}


# ---------- sync / import ----------
def _run_sync(days):
    SYNC.update(message="Syncing with Garmin…")
    try:
        with db.session() as c:
            res = garmin_sync.sync(c, days, progress=lambda m: SYNC.update(message=m))
        if res.get("failed"):
            SYNC.update(state="error", result=res,
                        message="Most Garmin requests failed, so nothing was marked as synced. "
                                f"First error: {(res['sample_errors'] or ['unknown'])[0]}. "
                                "Re-run the login command if this keeps happening.")
        else:
            SYNC.update(state="done", message="Sync finished", result=res)
    except garmin_sync.AuthRequired as e:
        SYNC.update(state="auth_required", message=str(e))
    except Exception as e:
        SYNC.update(state="error", message=f"{type(e).__name__}: {e}")


@router.post("/sync")
def start_sync(days: int | None = None):
    with _lock:
        if SYNC["state"] == "running" or IMPORT["state"] == "running":
            raise HTTPException(409, "A sync or import is already running")
        # flip state before returning so the UI never polls a stale "idle"/"done"
        SYNC.update(state="running", message="Starting…", started=datetime.now().isoformat(), result=None)
    threading.Thread(target=_run_sync, args=(days,), daemon=True).start()
    return {"started": True}


def _run_import(paths: list[Path]):
    """Background job: import one or more export zips in order, reporting progress, then delete the uploaded copies."""
    def cb(stage, done, total):
        IMPORT.update(stage=stage, done=done, total=total)

    results = []
    try:
        for k, p in enumerate(paths, 1):
            IMPORT.update(message=f"Importing file {k} of {len(paths)}…" if len(paths) > 1 else "Importing…")
            with db.session() as c:
                results.append(export_import.import_export(c, p, progress=cb))
        merged = results[-1]
        merged["daily_rows"] = sum(r["daily_rows"] for r in results) if len(results) > 1 else merged["daily_rows"]
        merged["files_imported"] = len(results)
        IMPORT.update(state="done", message="Import finished", result=merged)
    except export_import.ExportNotRecognized as e:
        IMPORT.update(state="error", message=str(e), result=None)
    except Exception as e:
        IMPORT.update(state="error", message=f"Something went wrong while importing ({type(e).__name__}: {e}). "
                                              "Your existing data was not removed.", result=None)
    finally:
        for p in paths:
            p.unlink(missing_ok=True)      # don't leave a copy of the user's health export lying around


@router.post("/import")
async def import_zip(files: list[UploadFile] = File(...)):
    with _lock:
        if IMPORT["state"] == "running" or SYNC["state"] == "running":
            raise HTTPException(409, "An import or sync is already running; wait for it to finish.")
        IMPORT.update(state="running", message="Uploading…", stage="upload", done=0, total=0, result=None)
    up = ROOT / "data" / "uploads"
    up.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    try:
        for f in files:
            dest = up / f"upload-{uuid.uuid4().hex}.zip"
            with dest.open("wb") as out:
                shutil.copyfileobj(f.file, out, length=1024 * 1024)
            paths.append(dest)
    except Exception as e:
        for p in paths:
            p.unlink(missing_ok=True)
        IMPORT.update(state="error", message=f"Upload failed ({type(e).__name__}).")
        raise HTTPException(400, "Upload failed")
    threading.Thread(target=_run_import, args=(paths,), daemon=True).start()
    return {"started": True, "files": len(paths)}


@router.post("/demo")
def load_demo():
    with db.session() as c:
        if c.execute("SELECT COUNT(*) FROM daily").fetchone()[0] > 0:
            raise HTTPException(409, "Demo data can only be loaded into an empty database.")
        synthetic.load_demo(c)
    return {"ok": True}


# ---------- chat ----------
class ChatIn(BaseModel):
    message: str
    session_id: int | None = None


@router.get("/chat/sessions")
def chat_sessions():
    with db.session() as c:
        return [dict(r) for r in c.execute("SELECT * FROM chat_sessions ORDER BY id DESC LIMIT 30")]


@router.get("/chat/sessions/{sid}")
def chat_history(sid: int):
    with db.session() as c:
        return [dict(r) for r in c.execute("SELECT role, content, cost_usd FROM chat_messages WHERE session_id=? ORDER BY id", (sid,))]


@router.post("/chat")
def chat(body: ChatIn):
    msg = body.message.strip()
    if not msg:
        raise HTTPException(422, "empty message")
    conn = db.connect()
    sid = body.session_id
    if sid is None:
        cur = conn.execute("INSERT INTO chat_sessions(created_at, title) VALUES (?, ?)",
                           (datetime.now().isoformat(), msg[:60]))
        sid = cur.lastrowid
    history = [{"role": r["role"], "content": r["content"]} for r in
               conn.execute("SELECT role, content FROM chat_messages WHERE session_id=? ORDER BY id", (sid,))]
    conn.execute("INSERT INTO chat_messages(session_id, role, content, created_at) VALUES (?,?,?,?)",
                 (sid, "user", msg, datetime.now().isoformat()))
    conn.commit()

    def gen():
        yield agent.sse("session", {"session_id": sid})
        try:
            for chunk in agent.chat_stream(conn, history, msg):
                if chunk.startswith("event: done"):
                    payload = json.loads(chunk.split("data: ", 1)[1])
                    conn.execute("INSERT INTO chat_messages(session_id, role, content, created_at, cost_usd) VALUES (?,?,?,?,?)",
                                 (sid, "assistant", payload["text"], datetime.now().isoformat(), payload.get("usage", {}).get("cost_usd")))
                    conn.commit()
                yield chunk
        finally:
            conn.close()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- AI review + spend ----------
@router.get("/review")
def get_review():
    with db.session() as c:
        return review_mod.latest(c) or {}


@router.post("/review")
def make_review(force: bool = False):
    c = db.connect()
    try:
        return review_mod.generate(c, force=force)
    except llm_usage.BudgetExceeded as e:
        raise HTTPException(429, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))
    finally:
        c.close()


@router.get("/usage")
def get_usage():
    with db.session() as c:
        return llm_usage.summary(c)


@router.get("/glossary")
def glossary():
    return get_glossary()
