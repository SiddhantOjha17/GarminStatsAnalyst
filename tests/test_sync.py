"""Refresh-button backend flow with a fake Garmin client (no network)."""
import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import routes
from app.config import settings
from app.ingest import garmin_sync


class FakeGarmin:
    def __init__(self, fail=False):
        self.fail = fail

    def _r(self, v):
        if self.fail:
            raise RuntimeError("401 Unauthorized")
        return v

    def get_stats(self, d): return self._r({"totalSteps": 9000, "restingHeartRate": 52, "averageStressLevel": 30})
    def get_sleep_data(self, d): return self._r({"dailySleepDTO": {"sleepTimeSeconds": 27000, "deepSleepSeconds": 5000}, "avgOvernightHrv": 61})
    def get_hrv_data(self, d): return self._r({"hrvSummary": {"lastNightAvg": 61, "status": "BALANCED"}})
    def get_training_readiness(self, d): return self._r([{"score": 72}])
    def get_max_metrics(self, d): return self._r([{"generic": {"vo2MaxPreciseValue": 49.2}}])
    def get_activities_by_date(self, a, b):
        return self._r([{"activityId": 123, "startTimeLocal": f"{b} 07:00:00", "activityType": {"typeKey": "running"},
                         "duration": 2400.0, "distance": 7000.0, "averageHR": 150, "maxHR": 170}])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "s.db")
    monkeypatch.setattr(garmin_sync, "_pause", lambda: None)
    routes.SYNC.update(state="idle", message="", started=None, result=None)
    from app.main import app
    return TestClient(app)


def wait(client, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = client.get("/api/status").json()["sync"]
        if s["state"] != "running":
            return s
        time.sleep(0.05)
    raise AssertionError("sync did not finish")


def test_refresh_success_and_idempotent(client, monkeypatch):
    monkeypatch.setattr(garmin_sync, "get_client", lambda: FakeGarmin())
    r = client.post("/api/sync?days=3")
    assert r.status_code == 200
    # state flips to running synchronously: the UI can never poll a stale idle/done
    assert client.get("/api/status").json()["sync"]["state"] in ("running", "done")
    s = wait(client)
    assert s["state"] == "done" and s["result"]["errors"] == 0 and s["result"]["days"] == 4
    st = client.get("/api/status").json()
    assert st["days"] == 4 and st["last_synced"] == date.today().isoformat()
    with db.session() as c:
        row = c.execute("SELECT * FROM daily ORDER BY date DESC LIMIT 1").fetchone()
        assert row["steps"] == 9000 and row["rhr"] == 52 and row["hrv_overnight_avg"] == 61 and row["vo2max"] == 49.2
        assert c.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 1
    # second click: same data, no duplicates
    client.post("/api/sync?days=3"); wait(client)
    with db.session() as c:
        assert c.execute("SELECT COUNT(*) FROM daily").fetchone()[0] == 4
        assert c.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 1


def test_failed_sync_does_not_advance_marker(client, monkeypatch):
    monkeypatch.setattr(garmin_sync, "get_client", lambda: FakeGarmin(fail=True))
    client.post("/api/sync?days=2")
    s = wait(client)
    assert s["state"] == "error" and "nothing was marked as synced" in s["message"]
    assert client.get("/api/status").json()["last_synced"] is None  # next refresh will retry the same days


def test_not_logged_in_reports_auth_required(client, monkeypatch):
    monkeypatch.setattr(garmin_sync, "TOKEN_DIR", garmin_sync.Path("/nonexistent/dir"))
    client.post("/api/sync")
    s = wait(client)
    assert s["state"] == "auth_required" and "login" in s["message"]


def test_double_click_returns_409(client, monkeypatch):
    monkeypatch.setattr(garmin_sync, "get_client", lambda: FakeGarmin())
    routes.SYNC.update(state="running")
    try:
        assert client.post("/api/sync").status_code == 409
    finally:
        routes.SYNC.update(state="idle")           # global state must not leak into other tests


def test_logged_in_requires_a_real_token_file(tmp_path, monkeypatch):
    monkeypatch.setattr(garmin_sync, "TOKEN_DIR", tmp_path / "tok")
    (tmp_path / "tok").mkdir()                      # folder exists (created before login) but no tokens yet
    assert garmin_sync.has_tokens() is False
    (tmp_path / "tok" / "garmin_tokens.json").write_text("{}")
    assert garmin_sync.has_tokens() is True


def test_export_import_sets_sync_resume_point(tmp_path):
    from test_export_import import build
    from app.ingest.export_import import import_export
    c = db.connect(tmp_path / "r.db")
    import_export(c, build(tmp_path))
    assert c.execute("SELECT value FROM sync_state WHERE key='last_synced'").fetchone()[0] == "2026-11-06"
    c.execute("INSERT OR REPLACE INTO sync_state VALUES ('last_synced', '2026-12-01')")   # a later sync must never be rewound
    import_export(c, tmp_path / "export")
    assert c.execute("SELECT value FROM sync_state WHERE key='last_synced'").fetchone()[0] == "2026-12-01"
