"""Garmin payloads -> normalized rows. Defensive: Garmin's JSON shapes drift, so every field is optional."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any


def dig(d: Any, *path, default=None):
    for p in path:
        if isinstance(d, dict):
            d = d.get(p)
        elif isinstance(d, list) and isinstance(p, int) and -len(d) <= p < len(d):
            d = d[p]
        else:
            return default
        if d is None:
            return default
    return d


def num(x) -> float | None:
    try:
        if x is None or isinstance(x, bool):
            return None
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def ms_to_iso(ms) -> str | None:
    v = num(ms)
    if v is None or v <= 0:
        return None
    try:
        return datetime.fromtimestamp(v / 1000.0).strftime("%Y-%m-%dT%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return None


def stats_to_daily(s: dict | None) -> dict:
    if not s:
        return {}
    return {
        "steps": num(first(s.get("totalSteps"))),
        "calories_total": num(s.get("totalKilocalories")),
        "calories_active": num(s.get("activeKilocalories")),
        "rhr": num(first(s.get("restingHeartRate"), s.get("currentDayRestingHeartRate"))),
        "stress_avg": _pos(s.get("averageStressLevel")),
        "body_battery_high": num(s.get("bodyBatteryHighestValue")),
        "body_battery_low": num(s.get("bodyBatteryLowestValue")),
        "body_battery_charged": num(s.get("bodyBatteryChargedValue")),
        "body_battery_drained": num(s.get("bodyBatteryDrainedValue")),
        "spo2_avg": num(s.get("averageSpo2")),
        "spo2_min": num(s.get("lowestSpo2")),
        "resp_avg": num(first(s.get("avgWakingRespirationValue"))),
        "intensity_min_mod": num(s.get("moderateIntensityMinutes")),
        "intensity_min_vig": num(s.get("vigorousIntensityMinutes")),
    }


def _pos(x):
    v = num(x)
    return v if v is not None and v >= 0 else None  # Garmin uses -1/-2 for "no data"


def sleep_to_daily(s: dict | None) -> dict:
    if not s:
        return {}
    d = s.get("dailySleepDTO") or s
    total = num(first(d.get("sleepTimeSeconds"), _sum([d.get("deepSleepSeconds"), d.get("lightSleepSeconds"), d.get("remSleepSeconds")])))
    return {
        "sleep_total_s": total,
        "deep_s": num(d.get("deepSleepSeconds")), "light_s": num(d.get("lightSleepSeconds")),
        "rem_s": num(d.get("remSleepSeconds")), "awake_s": num(d.get("awakeSleepSeconds")),
        "sleep_start": ms_to_iso(first(d.get("sleepStartTimestampLocal"), d.get("sleepStartTimestampGMT"))),
        "sleep_end": ms_to_iso(first(d.get("sleepEndTimestampLocal"), d.get("sleepEndTimestampGMT"))),
        "sleep_score": num(first(dig(d, "sleepScores", "overall", "value"), dig(d, "sleepScores", "overallScore", "value"))),
        "spo2_avg": num(d.get("averageSpO2Value")), "spo2_min": num(d.get("lowestSpO2Value")),
        "resp_avg": num(d.get("averageRespirationValue")),
        "hrv_overnight_avg": num(first(s.get("avgOvernightHrv"), d.get("avgOvernightHrv"))),
        "rhr": num(s.get("restingHeartRate")),
        "skin_temp_dev": num(first(d.get("avgSkinTempDeviationC"), s.get("avgSkinTempDeviationC"), d.get("skinTempDeviation"))),
    }


def _sum(xs):
    vals = [num(x) for x in xs]
    return sum(v for v in vals if v is not None) if any(v is not None for v in vals) else None


def hrv_to_daily(h: dict | None) -> dict:
    if not h:
        return {}
    summ = h.get("hrvSummary") or {}
    return {"hrv_overnight_avg": num(summ.get("lastNightAvg")), "hrv_status": summ.get("status")}


def readiness_to_daily(r) -> dict:
    item = r[0] if isinstance(r, list) and r else r if isinstance(r, dict) else None
    return {"training_readiness": num(item.get("score"))} if item else {}


def max_metrics_to_daily(m) -> dict:
    item = m[0] if isinstance(m, list) and m else m if isinstance(m, dict) else None
    v = num(dig(item, "generic", "vo2MaxPreciseValue")) or num(dig(item, "generic", "vo2MaxValue")) if item else None
    return {"vo2max": v} if v else {}


def activity_from_connect(a: dict) -> tuple[str, dict]:
    zones = [num(a.get(f"hrTimeInZone_{i}")) for i in range(1, 6)]
    start = a.get("startTimeLocal") or a.get("startTimeGMT")
    if isinstance(start, str):
        start = start.replace(" ", "T")
    return str(a.get("activityId")), {
        "start": start, "type": dig(a, "activityType", "typeKey") or a.get("activityType"),
        "name": a.get("activityName"), "duration_s": num(a.get("duration")), "distance_m": num(a.get("distance")),
        "avg_hr": num(a.get("averageHR")), "max_hr": num(a.get("maxHR")),
        "hr_zones_s": json.dumps(zones) if all(z is not None for z in zones) else None,
        "te_aerobic": num(a.get("aerobicTrainingEffect")), "te_anaerobic": num(a.get("anaerobicTrainingEffect")),
        "load": num(a.get("activityTrainingLoad")), "calories": num(a.get("calories")), "source": "garmin_connect",
    }


# ---------------------------------------------------------------------------------------------
# Garmin *account data export* shapes (differ from the Connect API shapes above)
# ---------------------------------------------------------------------------------------------
# The account export only gives numeric activity-type ids and I could not verify Garmin's id->name table, so we
# keep the raw id ("type_9") rather than present a guessed name as fact. (Live sync gives real typeKey names.)


def _parse_dt(s) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", ""))
    except ValueError:
        return None


def tz_offset_seconds(uds: dict) -> int | None:
    """Local-minus-GMT offset for a day, from the UDS record's wellness window."""
    g, l = _parse_dt(uds.get("wellnessStartTimeGmt")), _parse_dt(uds.get("wellnessStartTimeLocal"))
    return int((l - g).total_seconds()) if g and l else None


def gmt_to_local_iso(s, offset_s: int | None) -> str | None:
    t = _parse_dt(s)
    if t is None:
        return None
    from datetime import timedelta
    return (t + timedelta(seconds=offset_s or 0)).strftime("%Y-%m-%dT%H:%M:%S")


# totals that only make sense for a *complete* day
CUMULATIVE_DAILY = ("steps", "calories_total", "calories_active", "intensity_min_mod", "intensity_min_vig",
                    "body_battery_low", "body_battery_charged", "body_battery_drained")


def is_partial_day(r: dict) -> bool:
    d = num(r.get("durationInMilliseconds"))
    return d is not None and d < 86_400_000


def uds_export_to_daily(r: dict) -> dict:
    """Daily summary from an export record. Newer exports nest Body Battery / stress; older ones use flat keys like the
    Connect API, so start from the flat reading and let the nested one override where present."""
    out = {k: v for k, v in stats_to_daily(r).items() if v is not None}
    out.update({k: v for k, v in _uds_nested(r).items() if v is not None})
    return out


def _uds_nested(r: dict) -> dict:
    bb = {x.get("bodyBatteryStatType"): x.get("statsValue") for x in (dig(r, "bodyBattery", "bodyBatteryStatList") or [])}
    stress = next((a for a in (dig(r, "allDayStress", "aggregatorList") or []) if a.get("type") == "TOTAL"), {})
    return {
        "steps": num(r.get("totalSteps")), "calories_total": num(r.get("totalKilocalories")),
        "calories_active": num(r.get("activeKilocalories")),
        "rhr": num(first(r.get("restingHeartRate"), r.get("currentDayRestingHeartRate"))),
        "stress_avg": _pos(stress.get("averageStressLevel")),
        "body_battery_high": num(bb.get("HIGHEST")), "body_battery_low": num(bb.get("LOWEST")),
        "body_battery_charged": num(dig(r, "bodyBattery", "chargedValue")),
        "body_battery_drained": num(dig(r, "bodyBattery", "drainedValue")),
        "intensity_min_mod": num(r.get("moderateIntensityMinutes")),
        "intensity_min_vig": num(r.get("vigorousIntensityMinutes")),
    }


def sleep_export_to_daily(r: dict, offset_s: int | None) -> dict:
    """Export sleep record -> daily fields. Flat/API-shaped keys (e.g. avgOvernightHrv) are a fallback; the daily summary
    stays the authority for resting HR."""
    out = {k: v for k, v in sleep_to_daily(r).items() if v is not None}
    out.pop("rhr", None)
    out.update({k: v for k, v in _sleep_export(r, offset_s).items() if v is not None})
    return out


def _sleep_export(r: dict, offset_s: int | None) -> dict:
    deep, light, rem = (num(r.get(k)) for k in ("deepSleepSeconds", "lightSleepSeconds", "remSleepSeconds"))
    return {
        "sleep_total_s": _sum([deep, light, rem]), "deep_s": deep, "light_s": light, "rem_s": rem,
        "awake_s": num(r.get("awakeSleepSeconds")),
        "sleep_start": gmt_to_local_iso(r.get("sleepStartTimestampGMT"), offset_s),
        "sleep_end": gmt_to_local_iso(r.get("sleepEndTimestampGMT"), offset_s),
        "sleep_score": num(dig(r, "sleepScores", "overallScore")),
        "resp_avg": num(r.get("averageRespiration")),
    }


def health_status_to_daily(r: dict) -> dict:
    """healthStatusData: nightly HRV / skin-temp deviation / respiration / SpO2 with Garmin's own baselines."""
    out: dict = {}
    for m in r.get("metrics") or []:
        t, v = m.get("type"), num(m.get("value"))
        if v is None:
            continue
        if t == "HRV":
            out["hrv_overnight_avg"], out["hrv_status"] = v, m.get("status")
        elif t == "SKIN_TEMP_C":
            out["skin_temp_dev"] = v
        elif t == "RESPIRATION":
            out["resp_avg"] = v
        elif t == "SPO2" and v > 0:
            out["spo2_avg"] = v
    return out


def activity_from_autodetect(a: dict) -> tuple[str, dict] | None:
    if a.get("status") not in ("MANUALLY_ACCEPTED", "AUTO_ACCEPTED") or not a.get("acceptedActivityTypeId"):
        return None
    tid = a["acceptedActivityTypeId"]
    uid = dig(a, "pendingActivityUUID", "uuid") or a.get("pendingActivityExternalId")
    if not uid:
        return None
    return f"auto-{uid}", {
        "start": a.get("startTimeLocal", "").replace(" ", "T")[:19] or None,
        "type": f"type_{tid}", "name": None,
        "duration_s": num(a.get("duration")), "distance_m": num(a.get("distance")),
        "avg_hr": num(a.get("averageHR")), "calories": num(a.get("calories")), "source": "garmin_export_autodetect",
    }


def detect_summary_units(rows: list[dict]) -> dict:
    """Decide once per file whether durations are milliseconds and distances centimetres, by physical plausibility:
    a typical activity is minutes (so seconds-as-ms would read as hours), and nobody averages > 25 m/s (90 km/h)."""
    import statistics

    durs = [d for d in (num(r.get("duration")) for r in rows) if d]
    ms = bool(durs) and statistics.median(durs) > 100_000
    speeds = []
    for r in rows:
        d, dist = num(r.get("duration")), num(r.get("distance"))
        if d and dist:
            speeds.append(dist / ((d / 1000.0) if ms else d))
    cm = len(speeds) >= 3 and statistics.median(speeds) > 25
    return {"duration_ms": ms, "distance_cm": cm}


def summarized_activity_from_export(a: dict, units: dict | None = None) -> tuple[str, dict]:
    """summarizedActivities.json rows: keys differ from the Connect API (avgHr/maxHr, epoch-ms start, activityType as a
    string) and durations/distances are not in seconds/metres in every export. Units are inferred, not trusted:
    `units` (from detect_summary_units over the whole file) wins; a lone record falls back to per-record plausibility."""
    b = dict(a)
    b.setdefault("averageHR", a.get("avgHr"))
    b.setdefault("maxHR", a.get("maxHr"))
    st = a.get("startTimeLocal")
    if isinstance(st, (int, float)):
        b["startTimeLocal"] = ms_to_iso(st)
    aid, vals = activity_from_connect(b)
    dur, dist = vals.get("duration_s"), vals.get("distance_m")
    ms = units["duration_ms"] if units is not None else (dur is not None and dur > 60 * 60 * 48)
    if ms and dur is not None:
        vals["duration_s"] = dur = dur / 1000.0
    if dist is not None:
        cm = units["distance_cm"] if units is not None and units.get("distance_cm") is not None else None
        if units is None or not cm:
            cm = bool(dur) and dist / dur > 25 if dur else dist > 1_000_000
        if cm:
            vals["distance_m"] = dist / 100.0
    if isinstance(vals.get("type"), dict):
        vals["type"] = vals["type"].get("typeKey")
    vals["source"] = "garmin_export"
    return aid, vals
