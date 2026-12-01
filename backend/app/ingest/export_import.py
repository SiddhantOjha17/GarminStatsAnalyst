"""Import a Garmin account data export (a zip, or the extracted folder).

Only the health/fitness folder (DI_CONNECT / DI-Connect-*) is ever opened; the rest of the export (orders, consent
history, profile, social...) is never read. Files are opened lazily and only if their name matches a known health file.

Built to cope with exports it has not seen: every field is optional, a bad record is skipped (and counted) instead of
aborting the import, and the result carries a plain-language report of what was and wasn't found.

  uv run python -m app.ingest.export_import inspect path/to/export[.zip|/]
  uv run python -m app.ingest.export_import import  path/to/export[.zip|/]

Workouts are read from the FIT files by `fit_import.py` (only the labelled-workout archive; see that module).
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterator

from .. import db
from . import fit_import
from . import normalize as N

HEALTH_ROOT = re.compile(r"(^|/)DI[_-]CONNECT(/|$)|(^|/)DI-Connect-[^/]+/", re.I)

# (kind, filename regex) - matched against the lowercase base name
ROUTES: list[tuple[str, re.Pattern]] = [
    ("uds", re.compile(r"^udsfile_.*\.json$")),
    ("sleep", re.compile(r".*sleepdata\.json$")),
    ("health", re.compile(r".*healthstatusdata\.json$")),
    ("readiness", re.compile(r"^trainingreadinessdto_.*\.json$")),
    ("maxmet", re.compile(r"^metricsmaxmetdata_.*\.json$")),
    ("training_status", re.compile(r"^traininghistory_.*\.json$")),
    ("autodetect", re.compile(r".*_autodetectedactivity\.json$")),
    ("summarized", re.compile(r".*summarizedactivities.*\.json$")),
    ("hrzones", re.compile(r".*heartratezones\.json$")),
]

Opener = Callable[[], object]
Progress = Callable[[str, int, int], None]


class ExportNotRecognized(Exception):
    """The file isn't a Garmin data export (or contains no health data). The message is shown to the user."""


def _iter_files(src: Path) -> Iterator[tuple[str, Opener]]:
    """Yield (path-in-export, lazy JSON loader) for health files only."""
    if src.is_dir():
        for p in sorted(src.rglob("*.json")):
            rel = str(p.relative_to(src)).replace("\\", "/")
            full = str(p).replace("\\", "/")
            if HEALTH_ROOT.search(full):
                yield rel, (lambda p=p: json.loads(p.read_text(encoding="utf-8")))
        return
    with zipfile.ZipFile(src) as z:
        names = [n for n in sorted(z.namelist()) if n.lower().endswith(".json") and HEALTH_ROOT.search(n)]

    def read(n: str):
        # open per file: the loaders outlive this generator, so they must not hold a closed ZipFile
        with zipfile.ZipFile(src) as zz:
            return json.loads(zz.read(n).decode("utf-8"))

    for name in names:
        yield name, (lambda n=name: read(n))


def _route(name: str) -> str | None:
    base = name.rsplit("/", 1)[-1].lower()
    return next((k for k, rx in ROUTES if rx.match(base)), None)


def inspect(src: Path) -> None:
    kinds = defaultdict(list)
    for name, _ in _iter_files(src):
        kinds[_route(name) or "(ignored)"].append(name)
    for k, names in sorted(kinds.items()):
        print(f"{k}: {len(names)} file(s)")
        for n in names[:4]:
            print("   ", n)


def _rows(obj) -> list[dict]:
    if isinstance(obj, dict):
        obj = [obj]
    out = []
    for x in obj or []:
        if isinstance(x, dict) and "summarizedActivitiesExport" in x:
            out.extend(y for y in x["summarizedActivitiesExport"] if isinstance(y, dict))
        elif isinstance(x, dict):
            out.append(x)
    return out


def _day(r: dict) -> str | None:
    v = r.get("calendarDate")
    if isinstance(v, dict):
        v = v.get("date")
    return v[:10] if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v) else None


# metric column -> (label, what you lose without it)
REPORT_METRICS: list[tuple[str, str, str]] = [
    ("rhr", "Resting heart rate", "readiness and the illness check lose a key signal"),
    ("hrv_overnight_avg", "Overnight HRV", "the HRV trend and a main readiness input won't be available"),
    ("sleep_total_s", "Sleep", "sleep insights, sleep debt and bedtime patterns won't be available"),
    ("sleep_score", "Sleep score", "only the sleep-score trend is missing"),
    ("stress_avg", "Stress", "stress trends and related patterns won't be available"),
    ("body_battery_high", "Body Battery", "only Body Battery trends are missing"),
    ("skin_temp_dev", "Skin temperature", "the illness check has one fewer signal"),
    ("resp_avg", "Respiration", "the illness check has one fewer signal"),
    ("spo2_avg", "SpO2", "only SpO2 trends are missing (many devices don't report it)"),
    ("steps", "Steps", "step-based patterns won't be available"),
    ("vo2max", "VO2 max", "only the fitness-estimate trend is missing"),
    ("training_readiness", "Garmin Training Readiness", "only Garmin's own readiness score is missing"),
]


def build_report(conn, counts: dict) -> dict:
    """Plain-language summary of what the database now holds, with warnings a new user needs to know."""
    total = conn.execute("SELECT COUNT(*) FROM daily").fetchone()[0]
    first, last = conn.execute("SELECT MIN(date), MAX(date) FROM daily").fetchone()
    cov = []
    for col, label, lose in REPORT_METRICS:
        n = conn.execute(f"SELECT COUNT({col}) FROM daily").fetchone()[0]
        cov.append({"metric": label, "days": n, "missing": n == 0, "consequence": lose if n == 0 else ""})
    acts = conn.execute("SELECT COUNT(*), COUNT(load), COUNT(avg_hr) FROM activities").fetchone()
    warnings = []
    if total == 0:
        warnings.append("No daily health data was found in this export, so there is nothing to analyse yet.")
    elif total < 14:
        warnings.append(f"Only {total} days of data: that's too few for baselines (they need 14) or patterns (they need about 30).")
    elif total < 30:
        warnings.append(f"{total} days of data is enough for baselines but too short for most patterns, which need about 30 days.")
    if acts[0] == 0:
        warnings.append("No workouts were found. Training-load pages stay empty until some are recorded or synced.")
    elif acts[1] == 0:
        warnings.append("Workouts have no Garmin load values, so training load is estimated from heart rate where possible.")
    if counts.get("partial_days"):
        warnings.append("The newest day in the export was still in progress; its full-day totals were left out.")
    if counts.get("bad_records"):
        warnings.append(f"{counts['bad_records']} record(s) in the export had an unexpected shape and were skipped.")
    if counts.get("fit_unreadable"):
        warnings.append(f"{counts['fit_unreadable']} workout file(s) could not be read.")
    return {"days": total, "first": first, "last": last, "workouts": acts[0], "coverage": cov,
            "missing": [c["metric"] for c in cov if c["missing"]], "warnings": warnings}


def import_export(conn, src: Path, progress: Progress | None = None) -> dict:
    src = Path(src)
    prog = progress or (lambda *a: None)
    prog("reading", 0, 0)
    try:
        listing = list(_iter_files(src))
    except zipfile.BadZipFile as e:
        raise ExportNotRecognized("That file isn't a valid zip archive. Upload the zip Garmin emailed you, without unzipping it.") from e
    has_fit = any(True for _ in fit_import._uploaded_archives(src)) if listing or src.suffix.lower() == ".zip" else False
    if not listing and not has_fit:
        raise ExportNotRecognized("This doesn't look like a Garmin data export: no DI_CONNECT health folder was found. "
                                  "Request your data at garmin.com → Account → Data Management → Export Your Data, "
                                  "then upload the zip they email you.")

    demo_removed = db.clear_demo(conn)       # never blend real data into synthetic demo data
    data: dict[str, list[dict]] = defaultdict(list)
    files = 0
    bad = {"n": 0, "sample": None}

    def safe(fn, *a):
        try:
            return fn(*a)
        except Exception as e:     # one odd record must not abort the import
            bad["n"] += 1
            bad["sample"] = bad["sample"] or f"{type(e).__name__}: {e}"

    for name, opener in listing:
        kind = _route(name)
        if not kind:
            continue
        try:
            data[kind].extend(_rows(opener()))
            files += 1
        except Exception as e:     # unreadable / not JSON / huge: skip this file, keep going
            bad["n"] += 1
            bad["sample"] = bad["sample"] or f"{name}: {type(e).__name__}"

    counts: dict = {"files": files, "daily_rows": 0, "activities": 0}
    days: set[str] = set()

    def put(day, vals):
        if day and vals:
            db.upsert_daily(conn, day, vals)
            days.add(day)

    prog("daily data", 0, 0)
    # 1) daily summaries first: they also give the local-time offset used to localise sleep timestamps
    offsets: dict[str, int] = {}

    def do_uds(r):
        d = _day(r)
        if d and (o := N.tz_offset_seconds(r)) is not None:
            offsets[d] = o
        put(d, N.uds_export_to_daily(r))
        if d and N.is_partial_day(r):          # export taken mid-day: don't store half-day totals as if complete
            db.clear_daily(conn, d, N.CUMULATIVE_DAILY)
            counts.setdefault("partial_days", []).append(d)

    for r in data["uds"]:
        safe(do_uds, r)
    fallback = next(iter(sorted(offsets.items(), reverse=True)), (None, 0))[1] if offsets else 0

    # 2) sleep (rows without a calendarDate are just flags like {"retro": false})
    def do_sleep(r):
        d = _day(r)
        if d:
            put(d, N.sleep_export_to_daily(r, offsets.get(d, fallback)))

    for r in data["sleep"]:
        safe(do_sleep, r)
    # 3) nightly HRV / skin temp / respiration / SpO2
    for r in data["health"]:
        safe(lambda r=r: put(_day(r), N.health_status_to_daily(r)))
    # 4) Training readiness: take the post-wake reading as "today's" score, latest acute load of the day
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in data["readiness"]:
        if _day(r):
            by_day[_day(r)].append(r)

    def do_ready(d, rs):
        rs.sort(key=lambda x: x.get("timestamp") or "")
        wake = next((x for x in rs if x.get("inputContext") == "AFTER_WAKEUP_RESET"), rs[0])
        put(d, {"training_readiness": N.num(wake.get("score")), "acute_load": N.num(rs[-1].get("acuteLoad"))})

    for d, rs in by_day.items():
        safe(do_ready, d, rs)
    # 5) VO2 max (running preferred) and training status
    for r in sorted(data["maxmet"], key=lambda x: x.get("calendarDate") or ""):
        if r.get("sport") == "RUNNING":
            safe(lambda r=r: put(_day(r), {"vo2max": N.num(r.get("vo2MaxValue"))}))
    for r in sorted(data["training_status"], key=lambda x: x.get("timestamp") or ""):
        safe(lambda r=r: put(_day(r), {"training_status": r.get("trainingStatus")}))

    # 6) activities from JSON (the FIT files below replace these where they describe the same workout)
    prog("workouts", 0, 0)

    def do_auto(a):
        res = N.activity_from_autodetect(a)
        if res and res[1].get("start"):
            db.upsert_activity(conn, *res)
            counts["activities"] += 1

    units = N.detect_summary_units(data["summarized"]) if len(data["summarized"]) >= 3 else None

    def do_summ(a):
        aid, vals = N.summarized_activity_from_export(a, units)
        if aid != "None" and vals.get("start"):
            db.upsert_activity(conn, aid, vals)
            counts["activities"] += 1

    for a in data["autodetect"]:
        safe(do_auto, a)
    for a in data["summarized"]:
        safe(do_summ, a)

    # 7) max HR from the account's HR-zone settings -> profile (only if the user hasn't set one)
    def do_zones():
        zones = [z for z in data["hrzones"] if z.get("maxHeartRateUsed")]
        if not zones:
            return
        z = next((x for x in zones if x.get("sport") in ("DEFAULT", "GENERIC", "RUNNING")), zones[0])
        row = conn.execute("SELECT json FROM profile WHERE id=1").fetchone()
        prof = json.loads(row["json"]) if row and row["json"] else {}
        if not prof.get("max_hr"):
            prof["max_hr"] = int(z["maxHeartRateUsed"])
            conn.execute("INSERT OR REPLACE INTO profile(id, json) VALUES (1, ?)", (json.dumps(prof),))
            counts["profile_max_hr"] = prof["max_hr"]

    safe(do_zones)

    # 8) workouts from the FIT files (real sport names, Garmin training load, HR-zone time)
    try:
        counts.update(fit_import.import_fit_activities(conn, src, progress=prog))
    except (zipfile.BadZipFile, OSError) as e:
        counts["fit_error"] = f"{type(e).__name__}: {e}"

    if days:   # next "Refresh data" resumes from the end of the export (3-day overlap is added by the sync itself)
        last = max(days)
        cur = conn.execute("SELECT value FROM sync_state WHERE key='last_synced'").fetchone()
        if not cur or cur["value"] < last:
            conn.execute("INSERT OR REPLACE INTO sync_state VALUES ('last_synced', ?)", (last,))
            counts["sync_resumes_from"] = last

    counts["daily_rows"] = len(days)
    counts["date_range"] = [min(days), max(days)] if days else None
    counts["bad_records"] = bad["n"]
    counts["demo_data_removed"] = demo_removed
    conn.commit()
    counts["report"] = build_report(conn, counts)
    prog("done", 1, 1)
    return counts


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("inspect", "import"):
        print(__doc__)
        sys.exit(1)
    path = Path(sys.argv[2]).expanduser()
    if sys.argv[1] == "inspect":
        inspect(path)
    else:
        with db.session() as c:
            try:
                res = import_export(c, path, progress=lambda s, d, t: print(f"  {s} {d}/{t}" if t else f"  {s}…", flush=True))
            except ExportNotRecognized as e:
                print(f"\n{e}")
                sys.exit(1)
            rep = res.pop("report")
            print(json.dumps(res, indent=2)); print("\n" + json.dumps(rep["warnings"], indent=2))
