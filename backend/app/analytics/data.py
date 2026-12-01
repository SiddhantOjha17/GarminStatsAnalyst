"""Load SQLite data into one continuous daily DataFrame (index = date, NaN = missing)."""
from __future__ import annotations

import json
import sqlite3
from datetime import date

import numpy as np
import pandas as pd

from . import load as loadmod

TEXT_DAILY = {"hrv_status", "sleep_start", "sleep_end", "training_status"}
TEXT_ACT = {"id", "start", "type", "name", "hr_zones_s", "source", "date"}


def _numeric(df: pd.DataFrame, text_cols: set[str]) -> pd.DataFrame:
    """SQLite returns an all-NULL column as dtype object (a column of None); force every metric to float so
    an empty metric (e.g. no SpO2, no Garmin load) is just NaN instead of crashing the statistics."""
    for c in df.columns:
        if c not in text_cols:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


NUMERIC_JOURNAL = ["weight_kg", "body_fat", "soreness", "mood", "illness", "alcohol", "caffeine", "rpe"]


def load_profile(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT json FROM profile WHERE id=1").fetchone()
    return json.loads(row["json"]) if row and row["json"] else {}


def load_activities(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM activities ORDER BY start", conn)
    if df.empty:
        return df
    df["start"] = pd.to_datetime(df["start"], errors="coerce")
    df["date"] = df["start"].dt.normalize()
    return _numeric(df, TEXT_ACT)


def load_daily_raw(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM daily ORDER BY date", conn)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"])
    return _numeric(df.set_index("date"), TEXT_DAILY)


def load_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    """Daily frame with derived columns: sleep_h, load, journal fields. Empty frame if no data."""
    daily = load_daily_raw(conn)
    if daily.empty:
        return daily
    idx = pd.date_range(daily.index.min(), daily.index.max(), freq="D")
    df = daily.reindex(idx)
    df.index.name = "date"
    # today is still in progress: its running totals would read as a "low" day and skew baselines
    if df.index[-1].date() >= date.today():
        for c in ("steps", "calories_total", "calories_active", "intensity_min_mod", "intensity_min_vig",
                  "body_battery_low", "body_battery_charged", "body_battery_drained"):
            if c in df:
                df.loc[df.index[-1], c] = np.nan
    df["sleep_h"] = df["sleep_total_s"] / 3600.0
    # a "sleep" of < 2h is almost certainly a partial recording, not a real night
    df.loc[df["sleep_h"] < 2.0, "sleep_h"] = np.nan

    df["bedtime_h"] = _bedtime_hours(df["sleep_start"]) if "sleep_start" in df else np.nan

    acts = load_activities(conn)
    profile = load_profile(conn)
    df = loadmod.attach_load(df, acts, profile)

    j = pd.read_sql_query("SELECT * FROM journal", conn)
    for c in NUMERIC_JOURNAL:
        df[c] = np.nan
    if not j.empty:
        j["date"] = pd.to_datetime(j["date"])
        j = j.set_index("date")
        for c in NUMERIC_JOURNAL:
            if c in j:
                df[c] = j[c].reindex(df.index).astype(float)
    return df


def _bedtime_hours(col: pd.Series) -> pd.Series:
    """Hour-of-day of sleep onset on a continuous scale (23:30 -> 23.5, 00:30 -> 24.5)."""
    t = pd.to_datetime(col, errors="coerce")
    try:
        t = t.dt.tz_localize(None)
    except (TypeError, AttributeError):
        pass
    h = t.dt.hour + t.dt.minute / 60.0
    return h.where(h >= 12, h + 24)
