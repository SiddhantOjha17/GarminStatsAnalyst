"""Claude tool-use loop (manual, streaming). The model explains computed results; it never computes them."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Iterator

import anthropic

from ..analytics import baselines, data, hrv
from ..config import settings
from ..coach import rules
from .. import glossary
from . import usage as U
from .tools import TOOL_DEFS, ToolError, _clean, run_tool

MAX_TURNS = 8

SYSTEM_STABLE = """You are a careful, evidence-based training and recovery coach inside a private, local dashboard that analyses the user's Garmin data from a wrist device (a band or watch: heart rate, HRV, sleep, stress, Body Battery, SpO2, skin temperature and steps, depending on what the device supports).

How to work:
- Every number you state must come from a tool result in this conversation or the snapshot below. If you need data, call a tool. Never invent, estimate from memory, or do arithmetic on raw rows when a tool can compute it.
- Quote the evidence: the value, the date range and n. Say how confident you are. Insights tagged "descriptive" are observations vs. the user's own baseline; "suggestive"/"strong" are statistical associations that survived multiple-comparison correction.
- This is one person's observational data. Associations are not proof of cause; say so briefly when it matters. Don't over-claim from short histories or missing data. If data is missing or thin, say what's missing and what logging would help (the journal).
- Recommendations: be concrete (what to do, how long, why), tied to the user's goals and phase. Prefer the dashboard's rule-based recommendations (get_recommendations) as the backbone and explain/adapt them rather than contradicting them without a reason.
- Safety: you are not a doctor. For symptoms like chest pain, fainting, persistent very high/low resting HR, or suspected illness/injury, advise seeing a clinician. Wrist optical HR is unreliable for strength training and intervals; Garmin's load/readiness numbers are estimates.
- Only call add_journal_entry when the user explicitly asks to log something.
- Be concise and plain-spoken: lead with the answer, then the evidence. Use short lists or small tables only when they help."""


def system_stable() -> str:
    """Stable (cacheable) system text: coaching rules + the app's own definitions, so the AI explains terms the way the UI does."""
    return SYSTEM_STABLE + "\n\n" + glossary.prompt_block()


def snapshot(conn: sqlite3.Connection) -> str:
    """Volatile per-request context (kept out of the cached system prefix)."""
    parts = [f"Today: {datetime.now():%A %Y-%m-%d}."]
    profile = data.load_profile(conn)
    parts.append("User profile: " + (json.dumps(profile) if profile else "not set yet (goals unknown)."))
    df = data.load_frame(conn)
    if df.empty:
        parts.append("No Garmin data has been imported yet.")
        return "\n".join(parts)
    parts.append(f"Data available: {df.index.min():%Y-%m-%d} to {df.index.max():%Y-%m-%d} ({len(df)} days).")
    try:
        r = rules.readiness(df, profile)
        parts.append(f"Readiness today: {r['state']} (score {r['score']}). Factors: " +
                     "; ".join(f"{f['factor']} {f['points']:+d} ({f['detail']})" for f in r["factors"] if f["points"]) or "none")
        b = baselines.baseline_summary(df)
        keys = ("rhr", "hrv_overnight_avg", "sleep_h", "stress_avg", "body_battery_high")
        parts.append("Latest vs baseline: " + "; ".join(
            f"{b[k]['label']} {b[k]['value']} (baseline {b[k]['baseline']}, 7d z {b[k]['z7']})" for k in keys if k in b))
    except Exception as e:  # snapshot must never break chat
        parts.append(f"(snapshot partially unavailable: {type(e).__name__})")
    return "\n".join(parts)


def _client() -> anthropic.Anthropic:
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set in .env")
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def chat_stream(conn: sqlite3.Connection, history: list[dict], user_message: str) -> Iterator[str]:
    """Yields SSE strings: text deltas, tool activity, final 'done' (with full assistant text)."""
    try:
        client = _client()
    except RuntimeError as e:
        yield sse("error", {"message": str(e)})
        return

    system = [
        {"type": "text", "text": system_stable(), "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": snapshot(conn)},   # volatile: after the cache breakpoint
    ]
    messages = [*history, {"role": "user", "content": user_message}]
    final_text: list[str] = []
    total = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost_usd": 0.0}

    for _ in range(MAX_TURNS):
        try:
            U.check_budget(conn)
        except U.BudgetExceeded as e:
            yield sse("error", {"message": str(e)})
            return
        try:
            with client.beta.messages.stream(
                model=settings.chat_model,
                max_tokens=16000,
                system=system,
                tools=TOOL_DEFS,
                messages=messages,
                output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                for event in stream:
                    if event.type == "text":
                        final_text.append(event.text)
                        yield sse("text", {"delta": event.text})
                msg = stream.get_final_message()
        except anthropic.AuthenticationError:
            yield sse("error", {"message": "Anthropic rejected the API key (check ANTHROPIC_API_KEY in .env)."})
            return
        except anthropic.RateLimitError:
            yield sse("error", {"message": "Rate limited by the Anthropic API. Try again in a minute."})
            return
        except anthropic.APIStatusError as e:
            yield sse("error", {"message": f"Anthropic API error {e.status_code}: {e.message}"})
            return
        except anthropic.APIConnectionError:
            yield sse("error", {"message": "Couldn't reach the Anthropic API. Check your connection."})
            return

        u = U.record(conn, "chat", settings.chat_model, msg.usage)     # every API call is billed, tool turns included
        for k in total:
            total[k] += u[k]
        if msg.stop_reason == "refusal":
            yield sse("error", {"message": "The model declined to answer this request."})
            return
        if msg.stop_reason == "max_tokens":
            yield sse("text", {"delta": "\n\n*(response was cut off)*"})
        if msg.stop_reason != "tool_use":
            yield sse("done", {"text": "".join(final_text), "usage": {**total, "cost_usd": round(total["cost_usd"], 5),
                                                                   "spent_today": round(U.spent_today(conn), 4),
                                                                   "budget": settings.llm_daily_budget_usd}})
            return

        # Execute every tool_use block; return all results in ONE user message.
        messages.append({"role": "assistant", "content": msg.content})  # unchanged (keeps thinking blocks)
        results = []
        for block in msg.content:
            if block.type != "tool_use":
                continue
            yield sse("tool", {"name": block.name, "input": block.input})
            try:
                out = run_tool(conn, block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(_clean(out), default=str)})
            except ToolError as e:
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True, "content": str(e)})
            except Exception as e:  # never let a tool crash the stream
                results.append({"type": "tool_result", "tool_use_id": block.id, "is_error": True,
                                "content": f"tool failed: {type(e).__name__}"})
        messages.append({"role": "user", "content": results})
        if final_text:
            final_text.append("\n\n")  # separate text before/after tool calls

    yield sse("error", {"message": "Stopped after too many tool calls."})
