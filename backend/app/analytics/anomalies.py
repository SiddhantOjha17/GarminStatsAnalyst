"""Illness / overreach early-warning: several independent physiological signals deviating together."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .baselines import robust_z

# metric -> direction that signals strain (+1 up, -1 down)
SIGNALS = {"rhr": +1, "hrv_overnight_avg": -1, "skin_temp_dev": +1, "resp_avg": +1, "spo2_avg": -1}
from .constants import ILLNESS_Z_FLAG as Z_FLAG


def signature_frame(df: pd.DataFrame) -> pd.DataFrame:
    cols = {}
    for m, sign in SIGNALS.items():
        if m in df and df[m].notna().sum() >= 21:
            cols[m] = robust_z(df[m]) * sign  # positive = deviating in the "strain" direction
    return pd.DataFrame(cols, index=df.index)


def illness_status(df: pd.DataFrame) -> dict:
    sig = signature_frame(df)
    if sig.shape[1] < 3:
        return {"status": "insufficient", "reason": "need at least 3 of RHR/HRV/skin temp/respiration/SpO2"}
    flagged = (sig >= Z_FLAG)
    count = flagged.sum(axis=1)
    core = flagged[[c for c in ("rhr", "hrv_overnight_avg") if c in flagged]].any(axis=1)
    alert = (count >= 3) & core
    watch = (count >= 2) & core
    last = sig.index[-1]
    recent = slice(sig.index[-3], last)
    status = "alert" if alert.loc[recent].any() else "watch" if watch.loc[recent].any() else "normal"
    # episodes: contiguous runs of watch/alert days
    ep, start = [], None
    flag = watch.fillna(False)
    for d, f in flag.items():
        if f and start is None:
            start = d
        if (not f or d == flag.index[-1]) and start is not None:
            end = d if f else d - pd.Timedelta(days=1)
            if (end - start).days + 1 >= 2:
                peak = int(count.loc[start:end].max())
                ep.append({"start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d"),
                           "days": (end - start).days + 1, "peak_signals": peak})
            start = None
    latest = {m: (None if np.isnan(v) else round(float(v), 2)) for m, v in sig.iloc[-1].items()}
    return {"status": status, "signals_flagged_today": int(count.iloc[-1]),
            "peak_signals_last3d": int(count.loc[recent].max()),
            "latest_directed_z": latest, "episodes": ep[-5:], "z_threshold": Z_FLAG}
