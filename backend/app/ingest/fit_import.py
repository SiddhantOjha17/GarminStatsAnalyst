"""Workout sessions from the FIT files in a Garmin account export.

Only labelled workout files are read: the `UploadedFiles*.zip` archive(s) under the health folder, and only
files whose `file_id.type` is `activity`. (The `AutoDetectedActivityData` FIT files are generic copies or rejected
detections, so they are ignored; daily monitoring/sleep/HRV FIT files duplicate the JSON data already imported.)

FIT files are untrusted input: they are parsed in memory by `fitdecode` (pure Python, no code execution), with a size cap and
errors ignored per file.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from .. import db

MAX_FIT_BYTES = 8_000_000
MIN_SESSION_S = 120          # shorter "sessions" are button-press artifacts
DEDUPE_WINDOW_S = 180
HEALTH_ROOT = re.compile(r"(^|/)DI[_-]CONNECT(/|$)|(^|/)DI-Connect-[^/]+/", re.I)
UPLOADED_ZIP = re.compile(r"uploadedfiles.*\.zip$", re.I)


def _num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def activity_type(sport, sub_sport) -> tuple[str, str | None]:
    """(type, detail). 'training' is Garmin's umbrella sport, so its sub-sport is the real type when it has a name."""
    sport = str(sport) if sport is not None else "unknown"
    sub = str(sub_sport) if sub_sport is not None else None
    named_sub = sub if sub and not sub.isdigit() and sub != "generic" else None
    if sport == "training":
        return (named_sub or "training"), (None if named_sub else None)
    return sport, named_sub


def session_to_row(sess: dict, offset: timedelta | None, zones: list[float] | None, file_key: str, idx: int):
    """Pure conversion of one FIT `session` message to (id, activity-row). Returns None for artifacts."""
    start = sess.get("start_time")
    dur = _num(sess.get("total_timer_time"))
    if not isinstance(start, datetime) or dur is None or dur < MIN_SESSION_S:
        return None
    local = (start.replace(tzinfo=None) + (offset or timedelta(0))).strftime("%Y-%m-%dT%H:%M:%S")
    typ, detail = activity_type(sess.get("sport"), sess.get("sub_sport"))
    avg_hr, max_hr = _num(sess.get("avg_heart_rate")), _num(sess.get("max_heart_rate"))
    ok = lambda v: v if v is not None and 30 <= v <= 230 else None
    row = {
        "start": local, "type": typ, "name": sess.get("sport_profile_name") or detail,
        "duration_s": dur, "distance_m": _num(sess.get("total_distance")) or None,
        "avg_hr": ok(avg_hr), "max_hr": ok(max_hr),
        "hr_zones_s": json.dumps(zones) if zones and sum(zones) > 0 else None,
        "te_aerobic": _num(sess.get("total_training_effect")) or None,
        "te_anaerobic": _num(sess.get("total_anaerobic_training_effect")) or None,
        "load": _num(sess.get("training_load_peak")) or None,   # Garmin's per-activity training load
        "calories": _num(sess.get("total_calories")), "source": "garmin_fit",
    }
    return f"fit-{file_key}-{idx}", row


def parse_workout_fit(raw: bytes, file_key: str):
    """-> list of (id, row) for one FIT file, [] if it isn't a workout file."""
    import fitdecode

    if len(raw) > MAX_FIT_BYTES:
        return []
    sessions, zones_by_idx, activity, ftype = [], {}, None, None
    try:
        with fitdecode.FitReader(io.BytesIO(raw), check_crc=fitdecode.CrcCheck.DISABLED,
                                 error_handling=fitdecode.ErrorHandling.IGNORE) as fr:
            for f in fr:
                if f.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                vals = {x.name: x.value for x in f.fields}
                if f.name == "file_id":
                    ftype = str(vals.get("type"))
                    if ftype != "activity":      # daily monitoring / sleep / HRV files: skip without decoding the rest
                        return []
                elif f.name == "activity":
                    activity = vals
                elif f.name == "session":
                    sessions.append(vals)
                elif f.name == "time_in_zone" and vals.get("reference_mesg") == "session":
                    z = vals.get("time_in_hr_zone")
                    if isinstance(z, (tuple, list)) and len(z) >= 6:
                        # bins: [below zone1, z1, z2, z3, z4, z5, above max] -> keep zones 1-5
                        zones_by_idx[vals.get("reference_index", 0)] = [_num(v) or 0.0 for v in z[1:6]]
    except Exception:
        return []
    if ftype != "activity":
        return []
    offset = None
    if activity and isinstance(activity.get("local_timestamp"), datetime) and isinstance(activity.get("timestamp"), datetime):
        offset = activity["local_timestamp"].replace(tzinfo=None) - activity["timestamp"].replace(tzinfo=None)
    out = []
    for i, s in enumerate(sessions):
        res = session_to_row(s, offset, zones_by_idx.get(s.get("message_index", i)), file_key, i)
        if res:
            out.append(res)
    return out


def _uploaded_archives(src: Path):
    """Yield (label, zipfile.ZipFile) for every UploadedFiles zip inside the health folder of a dir or zip export."""
    if src.is_dir():
        for p in sorted(src.rglob("*.zip")):
            if UPLOADED_ZIP.search(p.name) and HEALTH_ROOT.search(str(p).replace("\\", "/")):
                yield p.name, zipfile.ZipFile(p)
        return
    with zipfile.ZipFile(src) as outer:
        for n in sorted(outer.namelist()):
            if UPLOADED_ZIP.search(n) and HEALTH_ROOT.search(n):
                yield n, zipfile.ZipFile(io.BytesIO(outer.read(n)))


def import_fit_activities(conn, src: Path, progress=None) -> dict:
    prog = progress or (lambda *a: None)
    n_files = n_sessions = n_bad = 0
    seen: set[str] = set()
    archives = list(_uploaded_archives(Path(src)))
    total = sum(1 for _, z in archives for i in z.infolist() if i.filename.lower().endswith(".fit"))
    done = 0
    for label, z in archives:
        for info in z.infolist():
            if not info.filename.lower().endswith(".fit"):
                continue
            done += 1
            if done % 25 == 0 or done == total:
                prog("workouts", done, total)
            if info.file_size > MAX_FIT_BYTES:
                continue
            n_files += 1
            key = re.sub(r"\W+", "", Path(info.filename).stem)[-16:]
            try:
                rows = parse_workout_fit(z.read(info), key)
            except Exception:
                n_bad += 1
                continue
            for aid, row in rows:
                if aid in seen:
                    continue
                seen.add(aid)
                db.upsert_activity(conn, aid, row)
                n_sessions += 1
    dup = _dedupe_fit_sessions(conn)
    removed = _drop_replaced_by_fit(conn)
    conn.commit()
    return {"fit_files_read": n_files, "fit_sessions": n_sessions - dup, "fit_unreadable": n_bad,
            "fit_duplicates_removed": dup, "other_sources_replaced": removed}


def _score(r) -> int:
    """How complete a workout record is (used to pick the better of two recordings of the same workout)."""
    return 4 * (r["load"] is not None) + 2 * (r["avg_hr"] is not None) + (r["distance_m"] is not None) + (r["hr_zones_s"] is not None)


def _dedupe_fit_sessions(conn) -> int:
    """Two devices (e.g. a watch and a band) can record the same workout. Sessions starting within a couple of minutes
    with a similar duration are one workout: keep the most complete recording."""
    rows = conn.execute("SELECT * FROM activities WHERE id LIKE 'fit-%' AND start IS NOT NULL ORDER BY start").fetchall()
    removed, prev = 0, None
    for r in rows:
        try:
            t = datetime.fromisoformat(r["start"])
        except ValueError:
            continue
        if prev is not None:
            pt, pr = prev
            same = abs((t - pt).total_seconds()) <= 120 and r["duration_s"] and pr["duration_s"] \
                and 0.8 <= r["duration_s"] / pr["duration_s"] <= 1.25
            if same:
                loser = r if _score(pr) >= _score(r) else pr
                conn.execute("DELETE FROM activities WHERE id=?", (loser["id"],))
                removed += 1
                prev = (pt, pr) if loser is r else (t, r)
                continue
        prev = (t, r)
    return removed


def _drop_replaced_by_fit(conn) -> int:
    """Activities from the export's JSON files (summaries / auto-detected) are dropped when a FIT workout starts within a
    few minutes of them: the FIT file has the real sport name, Garmin load and heart-rate zones."""
    fit = [datetime.fromisoformat(r[0]) for r in conn.execute("SELECT start FROM activities WHERE id LIKE 'fit-%'") if r[0]]
    if not fit:
        return 0
    removed = 0
    for aid, start in conn.execute("SELECT id, start FROM activities WHERE id NOT LIKE 'fit-%' AND source LIKE 'garmin_export%'").fetchall():
        try:
            t = datetime.fromisoformat(start)
        except (TypeError, ValueError):
            continue
        if any(abs((t - f).total_seconds()) <= DEDUPE_WINDOW_S for f in fit):
            conn.execute("DELETE FROM activities WHERE id=?", (aid,))
            removed += 1
    return removed
