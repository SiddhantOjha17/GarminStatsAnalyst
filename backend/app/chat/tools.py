"""Read-only tools exposed to the chat model. All numbers come from the same analytics code the UI uses.
There is deliberately no raw-SQL tool. The single write tool (journal) is for explicit user requests."""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date

import numpy as np
import pandas as pd

from ..analytics import baselines, data, insights as ins_mod, patterns
from ..analytics.baselines import METRICS
from ..coach import rules

MAX_ROWS = 120
JOURNAL_FIELDS = {"weight_kg": float, "body_fat": float, "soreness": int, "mood": int, "illness": int,
                  "alcohol": int, "caffeine": int, "rpe": int, "notes": str}

TOOL_DEFS = [
    {"name": "get_daily_metrics",
     "description": "Daily values of one or more metrics over a date range, optionally aggregated. Use for questions about "
                    "averages, trends, or specific days. Max 120 rows returned; use agg='weekly' or 'monthly' for long ranges. "
                    "Metric names: " + ", ".join(sorted([*METRICS, "load", "active_min", "hard_min", "bedtime_h", "weight_kg", "soreness", "mood"])) + ".",
     "input_schema": {"type": "object", "properties": {
         "metrics": {"type": "array", "items": {"type": "string"}},
         "start": {"type": "string", "description": "YYYY-MM-DD (default: 28 days before end)"},
         "end": {"type": "string", "description": "YYYY-MM-DD (default: latest data day)"},
         "agg": {"type": "string", "enum": ["none", "weekly", "monthly"]}},
         "required": ["metrics"]}},
    {"name": "get_baseline",
     "description": "Personal baselines: latest value, 60-day robust baseline, z-score and 7-day z for each metric, plus HRV band status.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_activities",
     "description": "Logged workouts in a date range, optionally filtered by type substring (e.g. 'run', 'strength').",
     "input_schema": {"type": "object", "properties": {
         "start": {"type": "string"}, "end": {"type": "string"}, "type_contains": {"type": "string"},
         "limit": {"type": "integer"}}}},
    {"name": "get_insights",
     "description": "Computed insights (patterns, trends, alerts) with evidence and confidence. Filter by kind: baseline, hrv, load, "
                    "lag_correlation, weekday, change_point, illness, trend, quality.",
     "input_schema": {"type": "object", "properties": {"kind": {"type": "string"}}}},
    {"name": "run_correlation",
     "description": "Test whether a driver metric is associated with an outcome metric `lag` days later (0-7), with trend and weekday "
                    "effects removed. Returns Spearman rho, 95% CI, p-value, n, effect per SD. Single test: not corrected for "
                    "multiple comparisons, so treat it as exploratory.",
     "input_schema": {"type": "object", "properties": {
         "driver": {"type": "string"}, "outcome": {"type": "string"}, "lag": {"type": "integer"}},
         "required": ["driver", "outcome"]}},
    {"name": "compare_periods",
     "description": "Compare mean values of metrics between two date ranges (A vs B) with a Mann-Whitney test.",
     "input_schema": {"type": "object", "properties": {
         "metrics": {"type": "array", "items": {"type": "string"}},
         "a_start": {"type": "string"}, "a_end": {"type": "string"},
         "b_start": {"type": "string"}, "b_end": {"type": "string"}},
         "required": ["metrics", "a_start", "a_end", "b_start", "b_end"]}},
    {"name": "get_profile", "description": "The user's goals, race, availability, injuries and preferences.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_recommendations",
     "description": "Today's readiness (green/amber/red with contributing factors), rule-based recommendations and training phase.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "add_journal_entry",
     "description": "Write/merge a journal entry for a date. ONLY call when the user explicitly asks to log something. "
                    "soreness/mood 1-5, illness/alcohol 0/1 (alcohol may be drinks count), caffeine = cups, rpe 1-10.",
     "input_schema": {"type": "object", "properties": {
         "date": {"type": "string"}, **{k: {"type": "number" if t is not str else "string"} for k, t in JOURNAL_FIELDS.items()}},
         "required": ["date"]}},
]


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if (math.isnan(o) or math.isinf(o)) else round(float(o), 4)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (pd.Timestamp, date)):
        return o.strftime("%Y-%m-%d")
    if o is pd.NaT:
        return None
    return o


def _parse(d: str | None, default: pd.Timestamp) -> pd.Timestamp:
    if not d:
        return default
    return pd.Timestamp(d)


class ToolError(Exception):
    pass


def run_tool(conn: sqlite3.Connection, name: str, args: dict) -> dict:
    if not isinstance(args, dict):
        raise ToolError("tool input must be an object")
    fn = {"get_daily_metrics": _daily, "get_baseline": _baseline, "get_activities": _activities,
          "get_insights": _insights, "run_correlation": _corr, "compare_periods": _compare,
          "get_profile": lambda c, a: data.load_profile(c) or {"note": "No profile saved yet."},
          "get_recommendations": lambda c, a: rules.recommendations(c),
          "add_journal_entry": _journal}.get(name)
    if fn is None:
        raise ToolError(f"unknown tool {name}")
    try:
        return _clean(fn(conn, args))
    except (KeyError, ValueError) as e:
        raise ToolError(str(e)) from e


def _frame(conn):
    df = data.load_frame(conn)
    if df.empty:
        raise ToolError("No data has been imported yet.")
    return df


def _check_metrics(df, ms):
    bad = [m for m in ms if m not in df.columns]
    if bad:
        raise ToolError(f"unknown/unavailable metrics: {bad}. Available: {sorted(c for c in df.columns if df[c].notna().any())}")


def _daily(conn, a):
    df = _frame(conn)
    ms = a.get("metrics") or []
    _check_metrics(df, ms)
    end = _parse(a.get("end"), df.index.max())
    start = _parse(a.get("start"), end - pd.Timedelta(days=27))
    sub = df.loc[start:end, ms]
    agg = a.get("agg") or "none"
    if agg in ("weekly", "monthly"):
        sub = sub.resample("W-SUN" if agg == "weekly" else "MS").agg(["mean", "count"])
        sub.columns = [f"{m}_{s}" for m, s in sub.columns]
    n_days = len(sub)
    if len(sub) > MAX_ROWS:
        sub = sub.tail(MAX_ROWS)
    rows = [{"date": i.strftime("%Y-%m-%d"), **r} for i, r in sub.round(3).to_dict("index").items()]
    summary = {m: {"mean": df.loc[start:end, m].mean(), "min": df.loc[start:end, m].min(),
                   "max": df.loc[start:end, m].max(), "n_days_with_data": int(df.loc[start:end, m].notna().sum())}
               for m in ms}
    return {"range": [start, end], "agg": agg, "rows_returned": len(rows), "rows_available": n_days,
            "summary": summary, "rows": rows}


def _baseline(conn, a):
    df = _frame(conn)
    from ..analytics import hrv
    return {"baselines": baselines.baseline_summary(df), "hrv_status": hrv.hrv_status(df)}


def _activities(conn, a):
    acts = data.load_activities(conn)
    if acts.empty:
        return {"activities": []}
    end = _parse(a.get("end"), acts["date"].max())
    start = _parse(a.get("start"), end - pd.Timedelta(days=27))
    s = acts[(acts["date"] >= start) & (acts["date"] <= end)]
    if a.get("type_contains"):
        s = s[s["type"].fillna("").str.contains(a["type_contains"], case=False)]
    s = s.tail(min(int(a.get("limit") or 40), 100))
    cols = ["start", "type", "name", "duration_s", "distance_m", "avg_hr", "max_hr", "load", "te_aerobic", "calories"]
    return {"count": len(s), "activities": s[cols].to_dict("records")}


def _insights(conn, a):
    out = ins_mod.generate(conn)
    items = out["insights"]
    if a.get("kind"):
        items = [i for i in items if i["kind"] == a["kind"]]
    return {"meta": out["meta"], "insights": items[:25]}


def _corr(conn, a):
    df = _frame(conn)
    d, o = a.get("driver"), a.get("outcome")
    _check_metrics(df, [d, o])
    lag = int(a.get("lag") or 0)
    if not 0 <= lag <= 7:
        raise ToolError("lag must be 0-7")
    r = patterns.lag_test(df, d, o, lag)
    if r is None:
        return {"result": "insufficient data", "min_pairs_required": patterns.MIN_PAIRS}
    return {"driver": d, "outcome": o, "lag_days": lag, "n": r.n, "n_eff": r.n_eff, "spearman_rho": r.rho,
            "ci95": r.ci, "p": r.p, "effect_per_sd_driver": r.slope * r.driver_sd,
            "note": "Association only (trend/weekday removed); single exploratory test, not FDR-corrected."}


def _compare(conn, a):
    from scipy import stats
    df = _frame(conn)
    ms = a.get("metrics") or []
    _check_metrics(df, ms)
    out = {}
    for m in ms:
        x = df.loc[a["a_start"]:a["a_end"], m].dropna()
        y = df.loc[a["b_start"]:a["b_end"], m].dropna()
        if len(x) < 3 or len(y) < 3:
            out[m] = {"result": "insufficient data", "n_a": len(x), "n_b": len(y)}
            continue
        p = stats.mannwhitneyu(x, y).pvalue
        out[m] = {"mean_a": x.mean(), "mean_b": y.mean(), "diff_b_minus_a": y.mean() - x.mean(),
                  "n_a": len(x), "n_b": len(y), "p": p}
    return out


def _journal(conn, a):
    d = a.get("date")
    date.fromisoformat(d)  # validates
    vals = {}
    for k, t in JOURNAL_FIELDS.items():
        if a.get(k) is not None:
            vals[k] = t(a[k])
    conn.execute("INSERT OR IGNORE INTO journal(date) VALUES (?)", (d,))
    if vals:
        conn.execute(f"UPDATE journal SET {', '.join(k + '=?' for k in vals)} WHERE date=?", [*vals.values(), d])
    conn.commit()
    return {"saved": True, "date": d, "fields": vals}
