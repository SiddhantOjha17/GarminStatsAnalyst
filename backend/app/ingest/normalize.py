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
