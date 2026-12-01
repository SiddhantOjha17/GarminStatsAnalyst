"""Weekly AI review: ONE call, no tools, fed a compact digest of already-computed results.

Why this shape: statistics stay in code (the model can't invent or mis-compute them), the call is cheap and bounded
(one request, fixed digest size), and it is cached on the data so re-opening the page never re-bills.
The model's job is synthesis: weighing signals against each other and against the user's goals.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime

import anthropic
import pandas as pd

from .. import glossary
from ..analytics import anomalies, baselines, data, hrv, insights as ins_mod, load
from ..coach import rules
from ..config import settings
from . import usage as U
from .tools import _clean

SYSTEM = """You write a weekly training and recovery review for ONE person from a digest of results that a statistics engine has already computed. You are a careful, evidence-based coach, not a doctor.

Hard rules:
- Use only facts in the digest. Never invent numbers, causes, or data. If something isn't in the digest, don't mention it.
- Every claim about the data cites its number and window (for example "resting HR 56 vs usual 57"). Respect the stated confidence: "descriptive" = observation vs the person's own baseline; "suggestive"/"strong" = a statistical association that survived multiple-comparison correction. Associations are not causes.
- Insights marked partly_built_in are partly true by construction of Garmin's metrics (for example Body Battery is computed from stress and sleep). Do not present them as independent discoveries.
- The history is short (see days_of_data). Say so where it limits a conclusion, and don't over-read single weeks.
- Recommendations are options with a reason, tied to the person's goals/injuries/race phase if given. Prefer the engine's own recommendations and readiness as the backbone; explain or adapt them, and say why if you diverge.
- Safety: if illness signals or injuries appear, favour rest and suggest seeing a clinician. No diagnoses or medical claims. Wrist optical HR is unreliable for strength and climbing; Garmin load/readiness numbers are estimates.
- Format (markdown, at most ~350 words): "**The week in one line**", then "**What stands out**" (3 bullets max), "**What to do this week**" (3-4 bullets, concrete), "**Watch / data caveats**" (1-2 bullets)."""


def build_digest(conn: sqlite3.Connection) -> dict:
    df = data.load_frame(conn)
    if df.empty or len(df) < 14:
        raise ValueError("Need at least 14 days of data for a review.")
    profile = data.load_profile(conn)
    rec = rules.recommendations(conn)
    ins = ins_mod.generate(conn)["insights"]
    base = baselines.baseline_summary(df)

    def b(k):
        x = base.get(k)
        return None if not x else {"value": x["value"], "usual": x["baseline"], "z7": x["z7"], "unit": x["unit"], "days_old": x["stale_days"]}

    acts = data.load_activities(conn)
    recent = []
    if not acts.empty:
        a = acts[acts["date"] >= df.index.max() - pd.Timedelta(days=13)]
        recent = [{"date": r.start.strftime("%a %m-%d"), "type": r.type, "name": r.name, "min": round(r.duration_s / 60) if r.duration_s else None,
                   "avg_hr": r.avg_hr, "load": None if pd.isna(r.load) else round(r.load)} for r in a.itertuples()]
    wk = load.weekly_summary(df, 7)
    wk = wk[wk.index <= df.index.max()].tail(6)        # weeks are labelled by their Sunday: drop the unfinished current week
    j = conn.execute("SELECT * FROM journal WHERE date >= ? ORDER BY date", ((df.index.max() - pd.Timedelta(days=13)).strftime("%Y-%m-%d"),)).fetchall()

    keep = [i for i in ins if i["severity"] in ("alert", "watch", "positive") or i["kind"] in ("lag_correlation", "change_point", "weekday")][:12]
    digest = {
        "data": {"days_of_data": len(df), "from": df.index.min().strftime("%Y-%m-%d"), "to": df.index.max().strftime("%Y-%m-%d"),
                 "note": "last day may be partial; totals like steps are excluded for an unfinished day",
                 "metrics_missing": [m for m in ("spo2_avg", "vo2max") if m not in df or df[m].notna().sum() < 5]},
        "profile": {k: v for k, v in profile.items() if v not in (None, "", [])},
        "readiness_today": {"state": rec["readiness"].get("state"),
                            "factors": [f"{f['factor']} ({f['points']}): {f['detail']}" for f in rec["readiness"].get("factors", []) if f["points"]]},
        "engine_recommendations": [{"title": r["title"], "detail": r["detail"]} for r in rec["recommendations"]],
        "training_phase": rec.get("phase"),
        "baselines": {k: b(k) for k in ("rhr", "hrv_overnight_avg", "sleep_h", "stress_avg", "body_battery_high", "skin_temp_dev", "resp_avg")},
        "hrv_trend": hrv.hrv_status(df),
        "illness_check": {"status": anomalies.illness_status(df).get("status")},
        "load": {"status": load.load_status(df), "intensity_28d": load.intensity_distribution(df),
                 "weekly_load_last_6": [None if pd.isna(x) else round(x) for x in wk["load"].tolist()]},
        "workouts_last_14d": recent[-25:],
        "journal_last_14d": [{k: v for k, v in dict(r).items() if v is not None} for r in j],
        "insights": [{"title": i["title"], "text": i["text"][:320], "kind": i["kind"], "confidence": i["confidence"], "n": i["n"],
                      "partly_built_in": any("Partly built in" in c for c in i["caveats"]),
                      **({"stats": {"spearman_rho": round(i["evidence"]["rho"], 2), "adjusted_p": round(i["evidence"]["q"], 4),
                                    "ci95": [round(x, 2) for x in i["evidence"]["ci"]], "paired_days": i["evidence"]["n"]}}
                         if i["kind"] == "lag_correlation" else {})} for i in keep],
    }
    return _clean(digest)


def _hash(digest: dict) -> str:
    return hashlib.sha1(json.dumps(digest, sort_keys=True, default=str).encode()).hexdigest()[:16]


def latest(conn: sqlite3.Connection) -> dict | None:
    r = conn.execute("SELECT * FROM llm_reviews ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def generate(conn: sqlite3.Connection, force: bool = False) -> dict:
    digest = build_digest(conn)
    h = _hash(digest)
    last = latest(conn)
    if last and last["digest_hash"] == h and last["model"] == settings.review_model and not force:
        return {**last, "cached": True}
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set in .env")
    U.check_budget(conn)
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    try:
        msg = client.beta.messages.create(
            model=settings.review_model, max_tokens=8000,
            system=SYSTEM + "\n\n" + glossary.prompt_block(),
            messages=[{"role": "user", "content": "Digest (JSON):\n" + json.dumps(digest, indent=1, default=str)}],
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
    except anthropic.AuthenticationError as e:
        raise RuntimeError("Anthropic rejected the API key (check ANTHROPIC_API_KEY in .env).") from e
    except anthropic.RateLimitError as e:
        raise RuntimeError("Rate limited by the Anthropic API; try again in a minute.") from e
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise RuntimeError("Couldn't reach the Anthropic API. Check your connection.") from e
    u = U.record(conn, "review", settings.review_model, msg.usage)
    if msg.stop_reason == "refusal":
        raise RuntimeError("The model declined to write this review.")
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    if msg.stop_reason == "max_tokens":
        text += "\n\n*(review was cut off)*"
    now = datetime.now()
    conn.execute("INSERT INTO llm_reviews(created_at, week, digest_hash, model, text, cost_usd) VALUES (?,?,?,?,?,?)",
                 (now.isoformat(timespec="seconds"), f"{now.isocalendar().year}-W{now.isocalendar().week:02d}", h, settings.review_model, text, u["cost_usd"]))
    conn.commit()
    return {**latest(conn), "cached": False, "tokens": {k: u[k] for k in ("input", "output", "cache_read", "cache_write")}}
