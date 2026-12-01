"""Training load: daily load, EWMA acute:chronic ratio, ramp rate, monotony/strain, intensity split."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import constants as C

MIN_ACTIVE_DAYS_28 = C.MIN_ACTIVE_DAYS_28      # load ratios need regular training behind them, otherwise they're noise
MIN_BASE_ACTIVE_MIN = C.MIN_BASE_ACTIVE_MIN    # avg active minutes/week in the baseline weeks for a ramp-% to be meaningful
EASY_FRAC, HARD_FRAC = C.EASY_FRAC, C.HARD_FRAC  # fraction of max HR separating easy / moderate / hard


def estimate_max_hr(acts: pd.DataFrame, profile: dict) -> float | None:
    if profile.get("max_hr"):
        return float(profile["max_hr"])
    if acts is None or acts.empty or "max_hr" not in acts:
        return None
    m = acts["max_hr"].dropna()
    return float(m.quantile(0.98)) if len(m) >= 5 else None


def trimp(duration_s: float, avg_hr: float, rest_hr: float, max_hr: float) -> float:
    """Banister TRIMP (generic exponential weighting)."""
    if not all(np.isfinite([duration_s, avg_hr, rest_hr, max_hr])) or max_hr <= rest_hr:
        return np.nan
    hrr = np.clip((avg_hr - rest_hr) / (max_hr - rest_hr), 0, 1)
    return (duration_s / 60.0) * hrr * 0.64 * np.exp(1.92 * hrr)


def attach_load(df: pd.DataFrame, acts: pd.DataFrame, profile: dict) -> pd.DataFrame:
    df = df.copy()
    for c in ["load", "n_activities", "active_min", "hard_min", "easy_min", "mod_min", "run_km"]:
        df[c] = np.nan
    if acts is None or acts.empty:
        return df
    max_hr = estimate_max_hr(acts, profile)
    rest = float(df["rhr"].median()) if "rhr" in df and df["rhr"].notna().any() else None
    a = acts.copy()
    # Prefer Garmin's own load; fall back to HR-based TRIMP.
    trimp_vals = [
        trimp(r.duration_s, r.avg_hr, rest, max_hr) if rest and max_hr else np.nan
        for r in a.itertuples()
    ]
    a["_load"] = a["load"].where(a["load"].notna(), pd.Series(trimp_vals, index=a.index))
    a["_min"] = a["duration_s"] / 60.0
    if max_hr:
        frac = a["avg_hr"] / max_hr
        a["_hard"] = np.where(frac >= HARD_FRAC, a["_min"], 0.0)
        a["_easy"] = np.where(frac < EASY_FRAC, a["_min"], 0.0)
        a["_mod"] = np.where((frac >= EASY_FRAC) & (frac < HARD_FRAC), a["_min"], 0.0)
        # prefer measured HR-zone time when available (zones 4-5 hard, 3 moderate, 1-2 easy)
        for i, z in a["hr_zones_s"].items():
            try:
                zs = json.loads(z) if isinstance(z, str) else None
            except ValueError:
                zs = None
            if zs and len(zs) >= 5 and sum(zs) > 0:
                a.loc[i, "_easy"] = (zs[0] + zs[1]) / 60
                a.loc[i, "_mod"] = zs[2] / 60
                a.loc[i, "_hard"] = (zs[3] + zs[4]) / 60
    else:
        a["_hard"] = a["_easy"] = a["_mod"] = np.nan
    a["_km"] = np.where(a["type"].fillna("").str.contains("run", case=False), a["distance_m"] / 1000.0, 0.0)
    g = a.groupby("date")
    agg = pd.DataFrame({
        "load": g["_load"].sum(min_count=1), "n_activities": g.size(), "active_min": g["_min"].sum(),
        "hard_min": g["_hard"].sum(min_count=1), "easy_min": g["_easy"].sum(min_count=1),
        "mod_min": g["_mod"].sum(min_count=1), "run_km": g["_km"].sum(),
    })
    agg = agg.reindex(df.index)
    # no activity record on a day inside the data range = zero load (not missing)
    first, last = acts["date"].min(), acts["date"].max()
    in_range = (df.index >= first) & (df.index <= last)
    for c in agg.columns:
        df[c] = agg[c]
        df.loc[in_range & df[c].isna(), c] = 0.0
    return df


def acwr(daily_load: pd.Series) -> pd.DataFrame:
    """EWMA acute (7d) : chronic (28d) workload ratio. Only trusted after 28 days of history."""
    x = daily_load.fillna(0.0)
    acute = x.ewm(alpha=2 / (C.ACUTE_DAYS + 1), adjust=False).mean()
    chronic = x.ewm(alpha=2 / (C.CHRONIC_DAYS + 1), adjust=False).mean()
    ratio = (acute / chronic.replace(0, np.nan))
    ratio.iloc[:C.CHRONIC_DAYS] = np.nan
    return pd.DataFrame({"acute": acute, "chronic": chronic, "acwr": ratio})


def weekly_summary(df: pd.DataFrame, weeks: int = 12) -> pd.DataFrame:
    w = df[["load", "active_min", "hard_min", "easy_min", "mod_min", "run_km"]].resample("W-SUN").sum(min_count=1)
    w["load_ramp_pct"] = (w["load"] / w["load"].shift(1).rolling(4, min_periods=3).mean() - 1) * 100
    # a % change off a near-empty base is noise (one ride after nothing = "+600%"): need >= 60 active min/week before
    prev_active = w["active_min"].shift(1).rolling(4, min_periods=3).mean()
    w.loc[~(prev_active >= MIN_BASE_ACTIVE_MIN), "load_ramp_pct"] = np.nan
    return w.tail(weeks)


def monotony_strain(daily_load: pd.Series) -> dict | None:
    last7 = daily_load.tail(7).fillna(0.0)
    if len(last7) < 7 or last7.sum() == 0:
        return None
    sd = last7.std(ddof=1)
    mono = float(last7.mean() / sd) if sd > 0 else None
    return {"monotony": None if mono is None else round(mono, 2),
            "strain": None if mono is None else round(float(last7.sum() * mono), 1),
            "week_load": round(float(last7.sum()), 1)}


def intensity_distribution(df: pd.DataFrame, days: int = C.CHRONIC_DAYS) -> dict | None:
    t = df.tail(days)
    if int((t["n_activities"] > 0).sum()) < MIN_ACTIVE_DAYS_28:
        return None
    easy, mod, hard = (t[c].sum(min_count=1) for c in ("easy_min", "mod_min", "hard_min"))
    tot = np.nansum([easy, mod, hard])
    if not tot or tot < C.INTENSITY_MIN_MINUTES:
        return None
    return {"easy_pct": round(100 * float(np.nan_to_num(easy)) / tot, 1),
            "moderate_pct": round(100 * float(np.nan_to_num(mod)) / tot, 1),
            "hard_pct": round(100 * float(np.nan_to_num(hard)) / tot, 1),
            "total_min": round(float(tot)), "days": days}


def load_status(df: pd.DataFrame) -> dict | None:
    if "load" not in df or df["load"].notna().sum() < 28:
        return None
    if int((df["n_activities"].tail(C.CHRONIC_DAYS) > 0).sum()) < MIN_ACTIVE_DAYS_28:
        return None
    r = acwr(df["load"])
    last = r.iloc[-1]
    if pd.isna(last["acwr"]):
        return None
    wk = weekly_summary(df, 6)
    ramp = wk["load_ramp_pct"].iloc[-2] if len(wk) >= 2 else np.nan  # last *completed* week
    return {
        "acwr": round(float(last["acwr"]), 2), "acute": round(float(last["acute"]), 1),
        "chronic": round(float(last["chronic"]), 1),
        "ramp_pct_last_full_week": None if pd.isna(ramp) else round(float(ramp), 1),
        **(monotony_strain(df["load"]) or {}),
    }
