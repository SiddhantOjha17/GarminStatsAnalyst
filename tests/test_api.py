import pytest
from fastapi.testclient import TestClient

from app import db, synthetic
from app.config import settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "api.db")
    from app.main import app
    return TestClient(app)


def test_empty_db_is_handled(client):
    assert client.get("/api/status").json()["days"] == 0
    assert client.get("/api/summary").status_code == 404
    assert client.get("/api/insights").json()["meta"]["status"] == "insufficient"


def test_demo_then_all_views(client):
    assert client.post("/api/demo").status_code == 200
    assert client.post("/api/demo").status_code == 409  # never overwrite real data
    s = client.get("/api/summary").json()
    assert s["readiness"]["state"] in ("green", "amber", "red")
    assert client.get("/api/series?metrics=hrv_overnight_avg,rhr").json()["rhr"]["values"]
    t = client.get("/api/training").json()
    assert t["weekly"] and t["acwr"]
    p = client.get("/api/patterns").json()
    assert p["grid"] and any(g["significant"] for g in p["grid"])
    assert client.get("/api/insights").json()["insights"]


def test_profile_and_journal_roundtrip(client):
    client.post("/api/demo")
    assert client.put("/api/profile", json={"goals": ["running"], "race_date": "2027-03-01", "race_name": "Half"}).status_code == 200
    assert client.put("/api/profile", json={"race_date": "nope"}).status_code == 422
    assert client.put("/api/journal", json={"date": "2026-11-20", "weight_kg": 71.2, "soreness": 2}).status_code == 200
    assert client.get("/api/journal").json()[0]["weight_kg"] == 71.2
    rec = client.get("/api/recommendations").json()
    assert rec["phase"]["phase"] in ("taper", "peak", "build", "base")


def test_chat_tools_match_db(tmp_path):
    from app.chat.tools import ToolError, run_tool
    c = db.connect(tmp_path / "c.db")
    synthetic.load_demo(c)
    out = run_tool(c, "get_daily_metrics", {"metrics": ["rhr"], "start": "2026-11-01", "end": "2026-11-10"})
    direct = c.execute("SELECT AVG(rhr) FROM daily WHERE date BETWEEN '2026-11-01' AND '2026-11-10'").fetchone()[0]
    assert out["summary"]["rhr"]["mean"] == pytest.approx(direct, abs=1e-3)
    with pytest.raises(ToolError):
        run_tool(c, "get_daily_metrics", {"metrics": ["not_a_metric"]})
    with pytest.raises(ToolError):
        run_tool(c, "drop_tables", {})
    r = run_tool(c, "run_correlation", {"driver": "sleep_h", "outcome": "hrv_overnight_avg", "lag": 1})
    assert r["spearman_rho"] > 0.4


def test_chat_without_key_reports_error(client, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    client.post("/api/demo")
    r = client.post("/api/chat", json={"message": "hi"})
    assert "ANTHROPIC_API_KEY" in r.text and "event: error" in r.text


def test_injury_and_training_days_change_the_rule_based_advice(client):
    client.post("/api/demo")
    base = client.get("/api/recommendations").json()
    titles = {r["title"] for r in base["recommendations"]}
    assert not any("injury" in t.lower() for t in titles) and not any("training days" in t for t in titles)

    client.put("/api/profile", json={"goals": ["running"], "race_date": "2027-03-01", "weekly_days_available": 4, "injuries": "left knee, patellar tendon"})
    rec = client.get("/api/recommendations").json()
    byt = {r["title"]: r for r in rec["recommendations"]}
    assert "Protect your injury" in byt and "left knee" in byt["Protect your injury"]["detail"] and byt["Protect your injury"]["category"] == "safety"
    week = next(r for r in rec["recommendations"] if r["category"] == "week")
    assert "4 training days" in week["detail"] and "no hard sessions" in week["detail"]       # injured: no hard sessions suggested
    # nothing in the advice still pushes hard efforts while injured
    text = " ".join(r["detail"] for r in rec["recommendations"]).lower()
    assert "quality/hard work" not in text and "add one quality session" not in text

    client.put("/api/profile", json={"goals": ["running"], "weekly_days_available": 5})
    healthy = next(r for r in client.get("/api/recommendations").json()["recommendations"] if r["category"] == "week")
    assert "2 hard/quality sessions" in healthy["detail"] and "2 rest days" in healthy["detail"]


def test_week_template_edge_cases():
    from app.coach.rules import week_template
    assert "1 hard/quality session" in week_template(3, "build", False)
    assert "no hard sessions" in week_template(6, "base", False)
    assert "very easy recovery day" in week_template(7, "build", False)
    assert "no hard sessions" in week_template(5, "peak", True)
    assert "1 training day a week" in week_template(1, None, False)
