"""The path a new user takes: upload their own export zip and get a working app. Realistic mini exports built in memory."""
import io
import json
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, synthetic
from app.api import routes
from app.config import settings
from fitbuilder import make_fit
from test_export_import import HEALTH, READY, SLEEP, UDS

UTC = timezone.utc


def export_zip(path: Path, fits=None, root="", extra=None, uds=UDS, sleep=SLEEP, health=HEALTH) -> Path:
    fits = fits if fits is not None else [("a_1.fit", make_fit(datetime(2026, 11, 5, 3, 0, tzinfo=UTC), sport="running", sub_sport="treadmill"))]
    h = f"{root}DI_CONNECT"
    with zipfile.ZipFile(path, "w") as z:
        if uds is not None:
            z.writestr(f"{h}/DI-Connect-Aggregator/UDSFile_2026-11-01_2026-11-30.json", json.dumps(uds))
        if sleep is not None:
            z.writestr(f"{h}/DI-Connect-Wellness/2026-11-01_2026-11-30_1_sleepData.json", json.dumps(sleep))
        if health is not None:
            z.writestr(f"{h}/DI-Connect-Wellness/2026-11-01_2026-11-30_1_healthStatusData.json", json.dumps(health))
        z.writestr(f"{h}/DI-Connect-Metrics/TrainingReadinessDTO_1.json", json.dumps(READY))
        z.writestr(f"{root}IT_ORDERS/orders.json", json.dumps([{"secret": "not health data"}]))      # must never be read
        for k, v in (extra or {}).items():
            z.writestr(f"{h}/{k}", v if isinstance(v, bytes) else json.dumps(v))
        if fits:
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, "w") as iz:
                for name, blob in fits:
                    iz.writestr(name, blob)
            z.writestr(f"{h}/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1.zip", inner.getvalue())
    return path


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "e2e.db")
    monkeypatch.setattr(routes, "ROOT", tmp_path)
    routes.IMPORT.update(state="idle", message="", stage="", done=0, total=0, result=None)
    routes.SYNC.update(state="idle", message="", started=None, result=None)
    from app.main import app as fastapi_app
    return TestClient(fastapi_app), tmp_path


def upload(client, *paths):
    files = [("files", (p.name, p.read_bytes(), "application/zip")) for p in paths]
    r = client.post("/api/import", files=files)
    assert r.status_code == 200, r.text
    t0 = time.time()
    while time.time() - t0 < 30:
        s = client.get("/api/status").json()["import"]
        if s["state"] != "running":
            return s
        time.sleep(0.05)
    raise AssertionError("import never finished")


def test_new_user_uploads_zip_and_it_just_works(app):
    client, tmp = app
    z = export_zip(tmp / "mine.zip", fits=[
        ("1.fit", make_fit(datetime(2026, 11, 5, 3, 0, tzinfo=UTC), sport="running", sub_sport="treadmill", load=61.5)),
        ("2.fit", make_fit(datetime(2026, 11, 5, 3, 0, 30, tzinfo=UTC), sport="running", sub_sport="generic", load=None, avg_hr=None)),   # same workout, worse recording (second device)
        ("3.fit", make_fit(datetime(2026, 11, 6, 3, 0, tzinfo=UTC), file_type="monitoring_b")),                                       # daily monitoring file: skipped
        ("4.fit", make_fit(datetime(2026, 11, 6, 5, 0, tzinfo=UTC), duration_s=3.4)),                                                  # 3-second artifact: skipped
        ("5.fit", make_fit(datetime(2026, 11, 6, 8, 0, tzinfo=UTC), sport="training", sub_sport="strength_training", load=22.0)),
    ])
    s = upload(client, z)
    assert s["state"] == "done", s
    res = s["result"]
    assert res["daily_rows"] == 2 and res["fit_sessions"] == 2 and res["fit_duplicates_removed"] == 1
    st = client.get("/api/status").json()
    assert st["days"] == 2 and st["import"]["state"] == "done"
    with db.session() as c:
        acts = c.execute("SELECT * FROM activities ORDER BY start").fetchall()
        assert [a["type"] for a in acts] == ["running", "strength_training"]
        run = dict(acts[0])
        assert run["load"] == pytest.approx(61.5, abs=0.01) and run["avg_hr"] == 150 and run["name"] == "treadmill"
        assert run["start"] == "2026-11-05T08:30:00"                       # UTC 03:00 + 5:30 local offset from the file
        assert json_zones(run) == [60.0, 300.0, 900.0, 500.0, 40.0]
    assert not list((tmp / "data" / "uploads").glob("*")), "uploaded export copy must be deleted after import"
    rep = res["report"]
    assert rep["days"] == 2 and rep["workouts"] == 2
    assert any("too few for baselines" in w for w in rep["warnings"])      # tells the user why pages look empty
    assert "SpO2" in rep["missing"]
    # the app serves every view without crashing on a fresh, tiny, real-shaped dataset
    for ep in ("insights", "training", "patterns", "recommendations", "summary"):
        assert client.get(f"/api/{ep}").status_code in (200, 404), ep


def json_zones(row):
    return json.loads(row["hr_zones_s"])


def test_not_a_garmin_export_gives_a_clear_message_and_changes_nothing(app):
    client, tmp = app
    with db.session() as c:
        db.upsert_daily(c, "2026-01-01", {"steps": 5})
    bad = tmp / "photos.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("holiday/img1.jpg", b"not json")
    s = upload(client, bad)
    assert s["state"] == "error" and "doesn't look like a Garmin data export" in s["message"]
    notzip = tmp / "x.zip"
    notzip.write_bytes(b"this is not a zip at all")
    s = upload(client, notzip)
    assert s["state"] == "error" and "valid zip" in s["message"]
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM daily").fetchone()[0] == 1        # existing data untouched


def test_garmin_splits_big_exports_into_several_zips(app):
    client, tmp = app
    a = export_zip(tmp / "part1.zip", fits=[("1.fit", make_fit(datetime(2026, 11, 5, 3, 0, tzinfo=UTC)))])
    b = export_zip(tmp / "part2.zip", fits=[("2.fit", make_fit(datetime(2026, 11, 7, 3, 0, tzinfo=UTC), sport="training", sub_sport="strength_training"))],
                   uds=None, sleep=None, health=None)
    s = upload(client, a, b)
    assert s["state"] == "done" and s["result"]["files_imported"] == 2
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 2


def test_importing_real_data_wipes_demo_data_first(app):
    client, tmp = app
    client.post("/api/demo")
    assert client.get("/api/status").json()["days"] == 240
    s = upload(client, export_zip(tmp / "real.zip"))
    assert s["state"] == "done" and s["result"]["demo_data_removed"] is True
    st = client.get("/api/status").json()
    assert st["days"] == 2 and st["demo"] is False                     # no synthetic history blended in
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM activities WHERE source='synthetic'").fetchone()[0] == 0


def test_layout_variations_other_users_will_have(app):
    client, tmp = app
    # extra wrapper folder, sleep split into two chunks, no healthStatusData (HRV only inside the sleep file), no FIT files
    sleep1 = [{"calendarDate": "2026-11-05", "deepSleepSeconds": 4000, "lightSleepSeconds": 14000, "remSleepSeconds": 5000,
               "avgOvernightHrv": 57.0, "sleepScores": {"overallScore": 80}}]
    sleep2 = [{"calendarDate": "2026-11-06", "deepSleepSeconds": 3000, "lightSleepSeconds": 15000, "remSleepSeconds": 4000}]
    z = export_zip(tmp / "v.zip", root="my-export-2026/", fits=[], health=None, sleep=sleep1,
                   extra={"DI-Connect-Wellness/2026-12-01_2026-12-31_1_sleepData.json": sleep2})
    s = upload(client, z)
    assert s["state"] == "done", s
    with db.session() as c:
        d = {r["date"]: dict(r) for r in c.execute("SELECT * FROM daily")}
    assert d["2026-11-05"]["hrv_overnight_avg"] == 57.0 and d["2026-11-05"]["sleep_score"] == 80      # HRV fallback from the sleep file
    assert d["2026-11-06"]["sleep_total_s"] == 22000                                                  # second sleep chunk was read too
    rep = s["result"]["report"]
    assert "Skin temperature" in rep["missing"] and rep["workouts"] == 0
    assert any("No workouts" in w for w in rep["warnings"])


def test_old_style_flat_daily_summary_and_one_bad_record(app):
    client, tmp = app
    health = [{"calendarDate": "2026-11-05", "metrics": [{"type": "HRV", "value": 40.0, "status": {"unexpected": "shape"}}]},   # breaks the DB write
              {"calendarDate": "2026-11-06", "metrics": [{"type": "HRV", "value": 52.0, "status": "BALANCED"}]}]
    uds = [{"calendarDate": "2026-11-05", "totalSteps": 7000, "restingHeartRate": 55, "averageStressLevel": 33,           # flat keys (older exports)
            "bodyBatteryHighestValue": 80, "bodyBatteryLowestValue": 12, "wellnessStartTimeGmt": "2026-11-04T18:30:00.0",
            "wellnessStartTimeLocal": "2026-11-05T00:00:00.0"},
           {"calendarDate": "2026-11-06", "totalSteps": 8000, "allDayStress": "garbage", "bodyBattery": 17},                  # malformed: must not abort
           {"calendarDate": "2026-11-07", "totalSteps": 9000, "restingHeartRate": 54}]
    s = upload(client, export_zip(tmp / "old.zip", uds=uds, fits=[], health=health))
    assert s["state"] == "done", s
    with db.session() as c:
        d = {r["date"]: dict(r) for r in c.execute("SELECT * FROM daily")}
    assert d["2026-11-05"]["body_battery_high"] == 80 and d["2026-11-05"]["stress_avg"] == 33
    assert d["2026-11-07"]["steps"] == 9000                                              # records after the bad one still imported
    assert d["2026-11-06"]["hrv_overnight_avg"] == 52.0                                  # the good health record after the broken one
    assert s["result"]["bad_records"] >= 1 and any("skipped" in w for w in s["result"]["report"]["warnings"])


def test_summarized_activity_units_are_sanity_checked(tmp_path):
    from app.ingest import normalize as N
    _, a = N.summarized_activity_from_export({"activityId": 9, "startTimeLocal": 1_762_300_000_000, "activityType": "running",
                                               "duration": 1_800_000.0, "distance": 500_000.0, "avgHr": 150, "maxHr": 172})
    assert a["duration_s"] == 1800.0 and a["distance_m"] == 5000.0 and a["type"] == "running" and a["avg_hr"] == 150
    _, b = N.summarized_activity_from_export({"activityId": 10, "startTimeLocal": "2026-11-05 07:00:00", "duration": 1800.0, "distance": 5000.0})
    assert b["duration_s"] == 1800.0 and b["distance_m"] == 5000.0        # already in sensible units: untouched


def test_whole_file_unit_detection_handles_short_workouts():
    from app.ingest import normalize as N
    rows = [{"duration": 600_000.0, "distance": 120_000.0}, {"duration": 3_600_000.0, "distance": 1_000_000.0},
            {"duration": 1_800_000.0, "distance": 500_000.0}, {"duration": 90_000.0, "distance": 25_000.0}]   # a 90-second workout too
    u = N.detect_summary_units(rows)
    assert u == {"duration_ms": True, "distance_cm": True}
    _, short = N.summarized_activity_from_export({"activityId": 1, "startTimeLocal": "2026-11-05 07:00:00", "duration": 90_000.0, "distance": 25_000.0}, u)
    assert short["duration_s"] == 90.0 and short["distance_m"] == 250.0
    sane = [{"duration": 1800.0, "distance": 5000.0}, {"duration": 3600.0, "distance": 9000.0}, {"duration": 900.0, "distance": 2500.0}]
    assert N.detect_summary_units(sane) == {"duration_ms": False, "distance_cm": False}
