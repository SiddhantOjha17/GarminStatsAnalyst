"""Import a Garmin account data export (zip or extracted folder).

Export layouts vary by account/region/date, so this parser is tolerant: it walks every JSON file and routes
it by filename pattern. Use `inspect` first to see what your export contains:

  uv run python -m app.ingest.export_import inspect path/to/export.zip
  uv run python -m app.ingest.export_import import  path/to/export.zip
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path

from .. import db
from . import normalize as N


def _iter_json(src: Path):
    if src.is_dir():
        for p in sorted(src.rglob("*.json")):
            try:
                yield str(p.relative_to(src)), json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
        return
    with zipfile.ZipFile(src) as z:
        for name in sorted(z.namelist()):
            if name.lower().endswith(".json"):
                try:
                    yield name, json.loads(z.read(name).decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
            elif name.lower().endswith(".zip"):  # Garmin nests zips inside the export
                try:
                    with zipfile.ZipFile(io.BytesIO(z.read(name))) as inner:
                        for n2 in sorted(inner.namelist()):
                            if n2.lower().endswith(".json"):
                                try:
                                    yield f"{name}/{n2}", json.loads(inner.read(n2).decode("utf-8"))
                                except (ValueError, UnicodeDecodeError):
                                    continue
                except zipfile.BadZipFile:
                    continue


def inspect(src: Path, sample_files: int = 3) -> None:
    kinds: dict[str, list] = {}
    for name, obj in _iter_json(src):
        key = re.sub(r"\d{4}-\d{2}-\d{2}|\d{6,}", "#", Path(name).name)
        kinds.setdefault(key, []).append((name, obj))
    for key, items in sorted(kinds.items()):
        name, obj = items[0]
        top = list(obj[0].keys())[:25] if isinstance(obj, list) and obj and isinstance(obj[0], dict) else \
              list(obj.keys())[:25] if isinstance(obj, dict) else type(obj).__name__
        print(f"{key}  ({len(items)} files)  e.g. {name}\n    keys: {top}")


def _date_of(rec: dict) -> str | None:
    for k in ("calendarDate", "date", "summaryDate"):
        v = rec.get(k)
        if isinstance(v, dict):
            v = v.get("date")
        if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):
            return v[:10]
    return None


def _records(obj):
    if isinstance(obj, list):
        for x in obj:
            if isinstance(x, dict):
                yield from ([y for y in x["summarizedActivitiesExport"] if isinstance(y, dict)]
                            if "summarizedActivitiesExport" in x else [x])
    elif isinstance(obj, dict):
        yield obj


def _activity_from_export(a: dict):
    """Export activities: duration is in milliseconds and distance in centimetres in many exports; we
    sanity-check against typical ranges instead of trusting units blindly."""
    aid, vals = N.activity_from_connect(a)
    start = a.get("startTimeLocal")
    if isinstance(start, (int, float)):
        vals["start"] = N.ms_to_iso(start)
    dur = N.num(a.get("duration"))
    if dur is not None and dur > 60 * 60 * 48:  # > 48h in seconds => it's milliseconds
        vals["duration_s"] = dur / 1000.0
    dist = N.num(a.get("distance"))
    if dist is not None and dist > 1_000_000:  # > 1000 km in metres => centimetres
        vals["distance_m"] = dist / 100.0
    vals["source"] = "garmin_export"
    return aid, vals


def import_export(conn, src: Path) -> dict:
    counts = {"daily_rows": 0, "activities": 0, "files": 0, "skipped": 0}
    for name, obj in _iter_json(src):
        low = name.lower()
        counts["files"] += 1
        if "summarizedactivities" in low:
            for a in _records(obj):
                aid, vals = _activity_from_export(a)
                if aid and aid != "None" and vals.get("start"):
                    db.upsert_activity(conn, aid, vals)
                    counts["activities"] += 1
        elif "sleepdata" in low:
            for r in _records(obj):
                d = _date_of(r) or _date_of(r.get("dailySleepDTO") or {})
                if d:
                    db.upsert_daily(conn, d, N.sleep_to_daily(r))
                    counts["daily_rows"] += 1
        elif "udsfile" in low or "usersummary" in low:
            for r in _records(obj):
                d = _date_of(r)
                if d:
                    db.upsert_daily(conn, d, N.stats_to_daily(r))
                    counts["daily_rows"] += 1
        elif "hrv" in low:
            for r in _records(obj):
                d = _date_of(r)
                if d:
                    db.upsert_daily(conn, d, N.hrv_to_daily(r) or {"hrv_overnight_avg": N.num(r.get("lastNightAvg"))})
                    counts["daily_rows"] += 1
        else:
            counts["skipped"] += 1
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
            print(import_export(c, path))
