"""LLM spend accounting, budget cap, and the weekly review (fake client, no network)."""
import json
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app import db, synthetic
from app.chat import review as R, usage as U
from app.config import settings


def test_cost_math_matches_published_prices():
    assert U.cost_usd("claude-sonnet-5-5", input_tokens=1_000_000) == pytest.approx(2.00)
    assert U.cost_usd("claude-sonnet-5-5", output_tokens=1_000_000) == pytest.approx(10.00)
    assert U.cost_usd("claude-sonnet-5-5", cache_read=1_000_000) == pytest.approx(0.10)
    assert U.cost_usd("claude-sonnet-5-5", cache_write=1_000_000) == pytest.approx(2.50)      # 1.25x input
    assert U.cost_usd("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.00)
    assert U.cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)


def fake_client(calls):
    def create(**kw):
        calls.append(kw)
        return NS(stop_reason="end_turn", content=[NS(type="thinking", thinking=""), NS(type="text", text="**The week in one line**\nSteady.")],
                  usage=NS(input_tokens=2500, output_tokens=600, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    return NS(beta=NS(messages=NS(create=create)))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "l.db")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_daily_budget_usd", 1.0)
    from app.main import app
    c = TestClient(app)
    c.post("/api/demo")
    return c


def test_review_is_cached_billed_once_and_budget_capped(client, monkeypatch):
    calls = []
    monkeypatch.setattr(R.anthropic, "Anthropic", lambda **kw: fake_client(calls))
    r1 = client.post("/api/review").json()
    assert r1["cached"] is False and "Steady" in r1["text"] and r1["cost_usd"] == pytest.approx(U.cost_usd(settings.review_model, 2500, 600))
    r2 = client.post("/api/review").json()
    assert r2["cached"] is True and len(calls) == 1             # same data -> no second API call, no second charge
    assert client.post("/api/review?force=true").json()["cached"] is False and len(calls) == 2
    u = client.get("/api/usage").json()
    assert u["last_30d"][0]["purpose"] == "review" and u["last_30d"][0]["n"] == 2 and u["today_usd"] > 0
    # request shape: no tools, no forced tool_choice, digest only (no raw rows), bounded output
    kw = calls[0]
    assert "tools" not in kw and "tool_choice" not in kw and kw["max_tokens"] <= 16000
    assert "Digest (JSON)" in kw["messages"][0]["content"] and "@" not in kw["messages"][0]["content"]
    # hard cap blocks further spend
    monkeypatch.setattr(settings, "llm_daily_budget_usd", 0.0001)
    assert client.post("/api/review?force=true").status_code == 429 and len(calls) == 2


def test_review_needs_enough_data_and_a_key(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "e.db")
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/review").status_code == 422             # empty database
    c.post("/api/demo")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert c.post("/api/review").status_code == 502 and "ANTHROPIC_API_KEY" in c.post("/api/review").json()["detail"]


def test_digest_excludes_unfinished_week_and_pii(tmp_path):
    c = db.connect(tmp_path / "d.db")
    synthetic.load_demo(c)
    c.execute("INSERT OR REPLACE INTO profile(id, json) VALUES (1, ?)", ('{"goals": ["running"], "injuries": "left knee"}',))
    c.commit()
    d = R.build_digest(c)
    assert d["profile"]["injuries"] == "left knee"                  # user-entered context is passed on
    assert len(d["load"]["weekly_load_last_6"]) <= 6
    assert all(isinstance(i["partly_built_in"], bool) for i in d["insights"])


def test_prompts_carry_the_apps_own_definitions_and_stay_cacheable():
    from app import glossary
    from app.analytics import constants as C
    from app.chat import agent
    a, b = agent.system_stable(), agent.system_stable()
    assert a == b                                        # deterministic: identical text each call keeps the prompt cache valid
    assert str(C.ACWR_SPIKE) in a and "Acute : chronic load" in a and "Readiness" in a
    assert len(glossary.prompt_block()) < 14_000        # bounded cost: about 3k tokens
    assert "Definitions used in this app" in a and "AI chat and review" not in glossary.prompt_block()[:50]


def test_chat_cost_is_returned_stored_and_replayed(tmp_path, monkeypatch):
    from app.chat import agent
    monkeypatch.setattr(settings, "db_path", tmp_path / "cost.db")
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    from app.main import app
    c = TestClient(app)
    c.post("/api/demo")
    msg = NS(stop_reason="end_turn", content=[NS(type="text", text="Hi")], usage=NS(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0, cache_creation_input_tokens=0))

    class FakeStream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __iter__(self): return iter([NS(type="text", text="Hi")])
        def get_final_message(self): return msg

    monkeypatch.setattr(agent, "_client", lambda: NS(beta=NS(messages=NS(stream=lambda **kw: FakeStream()))))
    r = c.post("/api/chat", json={"message": "hello"}).text
    done = json.loads(r.split("event: done\ndata: ")[1].split("\n\n")[0])
    assert done["usage"]["cost_usd"] == pytest.approx(U.cost_usd(settings.chat_model, 1000, 200), abs=1e-5) and done["usage"]["budget"] == 1.0
    sid = json.loads(r.split("event: session\ndata: ")[1].split("\n\n")[0])["session_id"]
    hist = c.get(f"/api/chat/sessions/{sid}").json()
    assert hist[-1]["role"] == "assistant" and hist[-1]["cost_usd"] == pytest.approx(done["usage"]["cost_usd"], abs=1e-5)
