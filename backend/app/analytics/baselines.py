"""Personal baselines and robust z-scores.

Baseline for day t uses only days < t (shift(1)) so an anomaly never contaminates its own
baseline, and uses median/MAD so earlier anomalies barely move it.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import constants as C

MAD_TO_SD = 1.4826

# metric -> (label, unit, direction where "up" is worse? None = neutral, decimals)
METRICS = {
    "rhr": ("Resting HR", "bpm", "up_bad", 1),
    "hrv_overnight_avg": ("Overnight HRV", "ms", "down_bad", 1),
    "sleep_h": ("Sleep duration", "h", "down_bad", 2),
    "sleep_score": ("Sleep score", "", "down_bad", 0),
    "stress_avg": ("Avg stress", "", "up_bad", 0),
    "body_battery_high": ("Body Battery (high)", "", "down_bad", 0),
    "spo2_avg": ("SpO2", "%", "down_bad", 1),
    "resp_avg": ("Respiration", "brpm", "up_bad", 1),
    "skin_temp_dev": ("Skin temp deviation", "°C", "up_bad", 2),
    "steps": ("Steps", "", None, 0),
    "vo2max": ("VO2 max", "", "down_bad", 1),
}


def rolling_baseline(s: pd.Series, window: int = C.BASELINE_DAYS, min_periods: int = C.BASELINE_MIN_DAYS) -> tuple[pd.Series, pd.Series]:
    """Median and robust SD (IQR / 1.349) of the previous `window` days. IQR rather than a rolling MAD because a
    median-of-deviations needs a *second* warm-up period, wasting a lot of a short history."""
    past = s.shift(1)
    roll = past.rolling(window, min_periods=min_periods)
    med = roll.median()
    sd = (roll.quantile(0.75) - roll.quantile(0.25)) / 1.349
    # floor the scale: a near-constant metric must not generate absurd z-scores
    floor = np.maximum(0.02 * med.abs(), 1e-6)
    return med, sd.clip(lower=floor)


def robust_z(s: pd.Series, window: int = C.BASELINE_DAYS, min_periods: int = C.BASELINE_MIN_DAYS) -> pd.Series:
    med, sd = rolling_baseline(s, window, min_periods)
    return (s - med) / sd


def sustained(z: pd.Series, thresh: float, days: int, direction: int = 0) -> pd.Series:
    """True where the last `days` days all exceed thresh (direction +1 up, -1 down, 0 either)."""
    if direction > 0:
        hit = z >= thresh
    elif direction < 0:
        hit = z <= -thresh
    else:
        hit = z.abs() >= thresh
    return hit.rolling(days, min_periods=days).sum() == days


def baseline_summary(df: pd.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for col, (label, unit, direction, dec) in METRICS.items():
        if col not in df or df[col].notna().sum() < 10:
            continue
        s = df[col]
        med, sd = rolling_baseline(s)
        z = (s - med) / sd
        last_idx = s.last_valid_index()
        if last_idx is None:
            continue
        z7 = z.tail(C.RECENT_DAYS).mean()
        out[col] = {
            "label": label, "unit": unit, "direction": direction, "decimals": dec,
            "last_date": last_idx.strftime("%Y-%m-%d"),
            "stale_days": int((df.index[-1] - last_idx).days),
            "value": _f(s.loc[last_idx]),
            "baseline": _f(med.loc[last_idx]),
            "spread": _f(sd.loc[last_idx]),
            "z": _f(z.loc[last_idx]),
            "z7": _f(z7),
            "mean7": _f(s.tail(C.RECENT_DAYS).mean()),
            "n_obs": int(s.notna().sum()),
        }
    return out


def _f(x) -> float | None:
    return None if x is None or (isinstance(x, float) and np.isnan(x)) or pd.isna(x) else round(float(x), 3)
