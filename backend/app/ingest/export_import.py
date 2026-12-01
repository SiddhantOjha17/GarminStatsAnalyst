"""Import a Garmin account data export (zip or the extracted folder).

Only the health/fitness folder (DI_CONNECT / DI-Connect-*) is ever opened; the rest of the export (orders,
consent history, profile, social...) is never read. Files are opened lazily and only if their name matches a
known health file.

  uv run python -m app.ingest.export_import inspect path/to/export[.zip|/]
  uv run python -m app.ingest.export_import import  path/to/export[.zip|/]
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
        for name in sorted(z.namelist()):
            if name.lower().endswith(".json") and HEALTH_ROOT.search(name):
                yield name, (lambda n=name: json.loads(z.read(n).decode("utf-8")))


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


def import_export(conn, src: Path) -> dict:
    src = Path(src)
    data: dict[str, list[dict]] = defaultdict(list)
    files = 0
    for name, opener in _iter_files(src):
        kind = _route(name)
        if not kind:
            continue
        try:
            data[kind].extend(_rows(opener()))
            files += 1
        except (ValueError, UnicodeDecodeError, KeyError):
            continue

    counts: dict = {"files": files, "daily_rows": 0, "activities": 0}
    days: set[str] = set()

    def put(day, vals):
        if day and vals:
            db.upsert_daily(conn, day, vals)
            days.add(day)

    # 1) daily summaries first: they also give the local-time offset used to localise sleep timestamps
    offsets: dict[str, int] = {}
    for r in data["uds"]:
        d = _day(r)
        if d and (o := N.tz_offset_seconds(r)) is not None:
            offsets[d] = o
        put(d, N.uds_export_to_daily(r))
        if d and N.is_partial_day(r):          # export taken mid-day: don't store half-day totals as if complete
            db.clear_daily(conn, d, N.CUMULATIVE_DAILY)
            counts["partial_days"] = counts.get("partial_days", []) + [d]
    fallback = next(iter(sorted(offsets.items(), reverse=True)), (None, 0))[1] if offsets else 0

    # 2) sleep (rows without a calendarDate are just flags like {"retro": false})
    for r in data["sleep"]:
        d = _day(r)
        if d:
            put(d, N.sleep_export_to_daily(r, offsets.get(d, fallback)))
    # 3) nightly HRV / skin temp / respiration / SpO2
    for r in data["health"]:
        put(_day(r), N.health_status_to_daily(r))
    # 4) Training readiness: take the post-wake reading as "today's" score, latest acute load of the day
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in data["readiness"]:
        if _day(r):
            by_day[_day(r)].append(r)
    for d, rs in by_day.items():
        rs.sort(key=lambda x: x.get("timestamp") or "")
        wake = next((x for x in rs if x.get("inputContext") == "AFTER_WAKEUP_RESET"), rs[0])
        put(d, {"training_readiness": N.num(wake.get("score")), "acute_load": N.num(rs[-1].get("acuteLoad"))})
    # 5) VO2 max (running preferred) and training status
    for r in sorted(data["maxmet"], key=lambda x: x.get("calendarDate") or ""):
        if r.get("sport") == "RUNNING":
            put(_day(r), {"vo2max": N.num(r.get("vo2MaxValue"))})
    for r in sorted(data["training_status"], key=lambda x: x.get("timestamp") or ""):
        put(_day(r), {"training_status": r.get("trainingStatus")})
    # 6) activities
    for a in data["autodetect"]:
        res = N.activity_from_autodetect(a)
        if res and res[1].get("start"):
            db.upsert_activity(conn, *res)
            counts["activities"] += 1
    for a in data["summarized"]:
        aid, vals = N.activity_from_connect(a)
        if aid != "None" and vals.get("start"):
            vals["source"] = "garmin_export"
            db.upsert_activity(conn, aid, vals)
            counts["activities"] += 1

    # 7) max HR from the account's HR-zone settings -> profile (only if the user hasn't set one); needed to
    #    estimate load / intensity for activities that carry no Garmin load value
    zones = [z for z in data["hrzones"] if z.get("maxHeartRateUsed")]
    if zones:
        z = next((x for x in zones if x.get("sport") in ("DEFAULT", "GENERIC", "RUNNING")), zones[0])
        row = conn.execute("SELECT json FROM profile WHERE id=1").fetchone()
        prof = json.loads(row["json"]) if row and row["json"] else {}
        if not prof.get("max_hr"):
            prof["max_hr"] = int(z["maxHeartRateUsed"])
            conn.execute("INSERT OR REPLACE INTO profile(id, json) VALUES (1, ?)", (json.dumps(prof),))
            counts["profile_max_hr"] = prof["max_hr"]

    counts["daily_rows"] = len(days)
    counts["date_range"] = [min(days), max(days)] if days else None
    counts["notes"] = ["Workout FIT files in the export are not parsed yet; activities come from accepted auto-detected "
                       "activities only."] if data["autodetect"] and not data["summarized"] else []
    conn.commit()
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
            print(json.dumps(import_export(c, path), indent=2))
