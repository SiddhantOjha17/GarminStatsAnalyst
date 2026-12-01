"""HRV trend analysis: 7-day mean of ln(HRV) against a 60-day baseline band (SD-based).

Single nights are noisy (alcohol, late meals, sensor); the 7-day trend vs. personal band is
the evidence-based way to read HRV.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import constants as C


def hrv_status(df: pd.DataFrame, band_sd: float = C.HRV_BAND_SD) -> dict | None:
    if "hrv_overnight_avg" not in df or df["hrv_overnight_avg"].notna().sum() < C.HRV_MIN_BASELINE_NIGHTS:
        return None
    ln = np.log(df["hrv_overnight_avg"].where(df["hrv_overnight_avg"] > 0))
    recent = ln.tail(C.HRV_RECENT_NIGHTS)
    if recent.notna().sum() < C.HRV_MIN_RECENT_NIGHTS:
        return {"status": "insufficient", "reason": "fewer than 4 HRV readings in the last 7 days"}
    base = ln.iloc[:-C.HRV_RECENT_NIGHTS].tail(C.HRV_BASELINE_NIGHTS).dropna()
    if len(base) < C.HRV_MIN_BASELINE_NIGHTS:
        return {"status": "insufficient", "reason": "fewer than 21 baseline nights"}
    mu, sd = base.mean(), base.std(ddof=1)
    lo, hi = mu - band_sd * sd, mu + band_sd * sd
    cur = recent.mean()
    status = "below" if cur < lo else "above" if cur > hi else "within"
    return {
        "status": status,
        "current_ms": round(float(np.exp(cur)), 1),
        "baseline_ms": round(float(np.exp(mu)), 1),
        "band_ms": [round(float(np.exp(lo)), 1), round(float(np.exp(hi)), 1)],
        "z": round(float((cur - mu) / sd), 2) if sd > 0 else None,
        "nights_used": int(recent.notna().sum()),
        "cv7_pct": round(float(df["hrv_overnight_avg"].tail(7).std(ddof=1) / df["hrv_overnight_avg"].tail(7).mean() * 100), 1),
    }
