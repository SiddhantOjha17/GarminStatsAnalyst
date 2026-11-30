"""Chat loop mechanics with a scripted fake Claude client (no network)."""
import json
from contextlib import contextmanager
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.chat import agent
from app.config import settings


def msg(stop, blocks):
    return NS(stop_reason=stop, content=blocks, usage=NS(input_tokens=10, output_tokens=5,
              cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeClient:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = NS(messages=NS(stream=self._stream))

    @contextmanager
    def _stream(self, **kw):
        self.calls.append(kw)
        events, final = self.script.pop(0)
        yield _S(events, final)


class _S:
    def __init__(self, events, final):
        self.events, self.final = events, final

    def __iter__(self):
        return iter(self.events)

    def get_final_message(self):
        return self.final


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "c.db")
    from app.main import app
    c = TestClient(app)
    c.post("/api/demo")
    return c


def parse(text):
    out = []
    for block in text.strip().split("\n\n"):
        ev = block.split("\n")[0].removeprefix("event: ")
        out.append((ev, json.loads(block.split("data: ", 1)[1])))
    return out


def test_tool_loop_and_persistence(client, monkeypatch):
    tool_blk = NS(type="tool_use", id="tu_1", name="get_baseline", input={})
    bad_blk = NS(type="tool_use", id="tu_2", name="get_daily_metrics", input={"metrics": ["nope"]})
    fake = FakeClient([
        ([NS(type="text", text="Let me check. ")], msg("tool_use", [NS(type="text", text="Let me check. "), tool_blk, bad_blk])),
        ([NS(type="text", text="Your RHR is elevated.")], msg("end_turn", [NS(type="text", text="Your RHR is elevated.")])),
    ])
    monkeypatch.setattr(agent, "_client", lambda: fake)
    r = client.post("/api/chat", json={"message": "How am I doing?"})
    evs = parse(r.text)
    names = [e for e, _ in evs]
    assert names[0] == "session" and names.count("tool") == 2 and names[-1] == "done"
    assert "".join(d["delta"] for e, d in evs if e == "text").startswith("Let me check.")

    # second request got BOTH tool results in ONE user message, bad tool flagged as error, thinking-safe content passthrough
    second = fake.calls[1]["messages"]
    results = second[-1]["content"]
    assert second[-1]["role"] == "user" and len(results) == 2
    assert not results[0].get("is_error") and results[1]["is_error"] is True
    assert json.loads(results[0]["content"])["baselines"]["rhr"]["value"] is not None

    # request shape: cached stable system block, volatile snapshot after it, fallbacks on, no forced tool_choice
    kw = fake.calls[0]
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"} and "cache_control" not in kw["system"][1]
    assert "tool_choice" not in kw and kw["fallbacks"] == "default"
    assert "Today:" in kw["system"][1]["text"]

    sid = evs[0][1]["session_id"]
    hist = client.get(f"/api/chat/sessions/{sid}").json()
    assert [h["role"] for h in hist] == ["user", "assistant"] and "elevated" in hist[1]["content"]


def test_refusal_and_error_paths(client, monkeypatch):
    fake = FakeClient([([], msg("refusal", []))])
    monkeypatch.setattr(agent, "_client", lambda: fake)
    evs = parse(client.post("/api/chat", json={"message": "x"}).text)
    assert evs[-1][0] == "error" and "declined" in evs[-1][1]["message"]
