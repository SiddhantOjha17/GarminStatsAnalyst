"""LLM spend accounting + a hard daily budget. Every Anthropic call in the app goes through `record()`."""
from __future__ import annotations

import sqlite3
from datetime import datetime

from ..config import settings

# $ per million tokens: (input, output, cache read). Source: Claude API pricing as cached in the claude-api skill
# on 2026-11-03. Cache writes (5-min TTL) are billed at 1.25x input. Update here if prices change.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),     # prompts up to 100K tokens
}
DEFAULT_PRICE = PRICES["claude-sonnet-5-5"]


class BudgetExceeded(Exception):
    pass


def cost_usd(model: str, input_tokens: int = 0, output_tokens: int = 0, cache_read: int = 0, cache_write: int = 0) -> float:
    pin, pout, pread = PRICES.get(model, DEFAULT_PRICE)
    # note: the API reports cache reads/writes separately from `input_tokens` (which is only the uncached part)
    return (input_tokens * pin + output_tokens * pout + cache_read * pread + cache_write * pin * 1.25) / 1e6


def _u(usage, name: str) -> int:
    return int(getattr(usage, name, 0) or 0)


def record(conn: sqlite3.Connection, purpose: str, model: str, usage) -> dict:
    """Store one API call's usage; returns its token counts and cost."""
    t = {"input": _u(usage, "input_tokens"), "output": _u(usage, "output_tokens"),
         "cache_read": _u(usage, "cache_read_input_tokens"), "cache_write": _u(usage, "cache_creation_input_tokens")}
    c = cost_usd(model, t["input"], t["output"], t["cache_read"], t["cache_write"])
    now = datetime.now()
    conn.execute("INSERT INTO llm_usage(ts, day, purpose, model, input_tokens, output_tokens, cache_read, cache_write, cost_usd)"
                 " VALUES (?,?,?,?,?,?,?,?,?)", (now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d"), purpose, model,
                                                  t["input"], t["output"], t["cache_read"], t["cache_write"], c))
    conn.commit()
    return {**t, "cost_usd": c}


def spent_today(conn: sqlite3.Connection) -> float:
    r = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE day=?", (datetime.now().strftime("%Y-%m-%d"),)).fetchone()
    return float(r[0])


def check_budget(conn: sqlite3.Connection) -> None:
    spent, cap = spent_today(conn), settings.llm_daily_budget_usd
    if spent >= cap:
        raise BudgetExceeded(f"Daily AI budget reached (${spent:.2f} of ${cap:.2f}). Raise LLM_DAILY_BUDGET_USD in .env if you want more today.")


def summary(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT purpose, COUNT(*) n, SUM(cost_usd) cost, SUM(input_tokens+cache_read+cache_write) tin, SUM(output_tokens) tout "
                        "FROM llm_usage WHERE day >= date('now','-30 day') GROUP BY purpose").fetchall()
    tot = conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM llm_usage").fetchone()[0]
    return {"today_usd": round(spent_today(conn), 4), "budget_usd": settings.llm_daily_budget_usd,
            "last_30d": [dict(r) for r in rows], "all_time_usd": round(float(tot), 4),
            "models": {"chat": settings.chat_model, "review": settings.review_model}}
