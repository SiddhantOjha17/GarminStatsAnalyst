"""Importer against a synthetic export that mirrors the *structure* of a real Garmin account export."""
import json
import zipfile
from pathlib import Path

import pytest

from app import db
from app.ingest.export_import import import_export

UDS = [{
    "calendarDate": "2026-11-05", "totalSteps": 8123, "totalKilocalories": 2700.0, "activeKilocalories": 300.0,
    "restingHeartRate": 58, "moderateIntensityMinutes": 20, "vigorousIntensityMinutes": 5,
    "wellnessStartTimeGmt": "2026-11-04T18:30:00.0", "wellnessStartTimeLocal": "2026-11-05T00:00:00.0",
    "allDayStress": {"aggregatorList": [{"type": "TOTAL", "averageStressLevel": 34}, {"type": "AWAKE", "averageStressLevel": 40}]},
    "bodyBattery": {"chargedValue": 49, "drainedValue": 43, "bodyBatteryStatList": [
        {"bodyBatteryStatType": "HIGHEST", "statsValue": 54}, {"bodyBatteryStatType": "LOWEST", "statsValue": 5}]},
}, {"calendarDate": "2026-11-06", "totalSteps": 100, "restingHeartRate": 60, "allDayStress": {"aggregatorList": [{"type": "TOTAL", "averageStressLevel": -1}]},
    "wellnessStartTimeGmt": "2026-11-05T18:30:00.0", "wellnessStartTimeLocal": "2026-11-06T00:00:00.0"}]
SLEEP = [{"retro": False}, {  # flag-only rows must be ignored
    "calendarDate": "2026-11-05", "sleepStartTimestampGMT": "2026-11-04T20:59:17.0", "sleepEndTimestampGMT": "2026-11-05T03:48:17.0",
    "deepSleepSeconds": 4380, "lightSleepSeconds": 14460, "remSleepSeconds": 4920, "awakeSleepSeconds": 780,
    "averageRespiration": 15.58, "sleepScores": {"overallScore": 82}}]
HEALTH = [{"calendarDate": "2026-11-05", "metrics": [
    {"type": "HRV", "value": 39.0, "status": "IN_RANGE"}, {"type": "SKIN_TEMP_C", "value": 0.3},
    {"type": "RESPIRATION", "value": 15.5}, {"type": "SPO2", "baselineUpperLimit": 0.0, "status": "UNKNOWN"}]}]
READY = [
    {"calendarDate": "2026-11-05", "timestamp": "2026-11-05T05:00:00", "inputContext": "AFTER_WAKEUP_RESET", "score": 75, "acuteLoad": 800},
    {"calendarDate": "2026-11-05", "timestamp": "2026-11-05T18:00:00", "inputContext": "AFTER_POST_EXERCISE_RESET", "score": 52, "acuteLoad": 860}]
MAXMET = [{"calendarDate": "2026-11-05", "sport": "RUNNING", "vo2MaxValue": 40.0}, {"calendarDate": "2026-11-06", "sport": "WALKING", "vo2MaxValue": 39.0}]
TSTATUS = [{"calendarDate": "2026-11-05", "timestamp": "2026-11-05T04:00:00", "trainingStatus": "PRODUCTIVE"}]
AUTO = [
    {"status": "MANUALLY_ACCEPTED", "acceptedActivityTypeId": 9, "pendingActivityUUID": {"uuid": "u1"}, "startTimeLocal": "2026-11-05T08:00:00.0",
     "duration": 2400.5, "distance": 3700.0, "averageHR": 118.0, "calories": 200.0},
    {"status": "REJECTED", "acceptedActivityTypeId": None, "pendingActivityUUID": {"uuid": "u2"}, "startTimeLocal": "2026-11-05T09:00:00.0"}]


def build(root: Path) -> Path:
    def w(rel, obj):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj))
    h = "export/DI_CONNECT"
    w(f"{h}/DI-Connect-Aggregator/UDSFile_2026-08-23_2026-12-01.json", UDS)
    w(f"{h}/DI-Connect-Wellness/2026-08-01_2026-12-02_1_sleepData.json", SLEEP)
    w(f"{h}/DI-Connect-Wellness/2026-10-12_2026-11-30_1_healthStatusData.json", HEALTH)
    w(f"{h}/DI-Connect-Metrics/TrainingReadinessDTO_1.json", READY)
    w(f"{h}/DI-Connect-Metrics/MetricsMaxMetData_1.json", MAXMET)
    w(f"{h}/DI-Connect-Metrics/TrainingHistory_1.json", TSTATUS)
    w(f"{h}/DI-Connect-Fitness/me_AutoDetectedActivity.json", AUTO)
    w(f"{h}/DI-Connect-Wellness/1_heartRateZones.json", [{"sport": "DEFAULT", "maxHeartRateUsed": 190, "zone1Floor": 95}])
    w(f"{h}/DI-Connect-User/user_profile.json", {"email": "secret@example.com"})
    # decoy OUTSIDE the health folder with a matching filename: must never be imported
    w("export/IT_ORDERS/x_sleepData.json", [{"calendarDate": "2020-01-01", "deepSleepSeconds": 999}])
    return root / "export"


def check(conn, counts):
    d = dict(conn.execute("SELECT * FROM daily WHERE date='2026-11-05'").fetchone())
    assert (d["steps"], d["rhr"], d["stress_avg"]) == (8123, 58, 34)
    assert (d["body_battery_high"], d["body_battery_low"], d["body_battery_charged"]) == (54, 5, 49)
    assert d["sleep_total_s"] == 4380 + 14460 + 4920 and d["sleep_score"] == 82
    # 20:59 GMT + 5:30 = 02:29 local next day: bedtime must be local, not GMT
    assert d["sleep_start"] == "2026-11-05T02:29:17" and d["sleep_end"] == "2026-11-05T09:18:17"
    assert (d["hrv_overnight_avg"], d["hrv_status"], d["skin_temp_dev"], d["resp_avg"]) == (39.0, "IN_RANGE", 0.3, 15.5)
    assert d["spo2_avg"] is None                      # SpO2 "UNKNOWN" must stay NULL, not 0
    assert (d["training_readiness"], d["acute_load"]) == (75, 860)   # post-wake score, latest load
    assert d["vo2max"] == 40.0 and d["training_status"] == "PRODUCTIVE"
    d2 = dict(conn.execute("SELECT * FROM daily WHERE date='2026-11-06'").fetchone())
    assert d2["stress_avg"] is None and d2["vo2max"] is None   # -1 stress = no data; walking VO2 ignored
    assert conn.execute("SELECT COUNT(*) FROM daily WHERE date='2020-01-01'").fetchone()[0] == 0
    acts = conn.execute("SELECT * FROM activities").fetchall()
    assert len(acts) == 1 and acts[0]["type"] == "type_9" and acts[0]["duration_s"] == 2400.5
    assert counts["daily_rows"] == 2 and counts["date_range"] == ["2026-11-05", "2026-11-06"]
    assert json.loads(conn.execute("SELECT json FROM profile WHERE id=1").fetchone()[0])["max_hr"] == 190


def test_import_folder(tmp_path):
    src = build(tmp_path)
    c = db.connect(tmp_path / "t.db")
    check(c, import_export(c, src))
    again = import_export(c, src)                      # idempotent
    assert c.execute("SELECT COUNT(*) FROM daily").fetchone()[0] == 2 and again["activities"] == 1


def test_import_zip(tmp_path):
    src = build(tmp_path)
    z = tmp_path / "export.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for p in src.rglob("*.json"):
            zf.write(p, p.relative_to(tmp_path))
    c = db.connect(tmp_path / "z.db")
    check(c, import_export(c, z))
