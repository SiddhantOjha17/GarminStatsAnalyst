"""Synthetic data with *known planted effects*, used for tests and demo mode.

Planted signals (so detectors can be verified against ground truth):
  * Sleeping less than usual lowers next-day HRV  (lag-1 effect on hrv)
  * Weekend (Sat/Sun) sleep is ~45 min shorter
  * RHR steps up by +5 bpm from `rhr_shift_day` (fitness/illness regime change)
  * An illness episode (RHR up, HRV down, skin temp up) near the end
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd


def make_daily(days: int = 240, seed: int = 7, planted: bool = True, end: date | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    end = end or date.today()
    idx = pd.date_range(end=end, periods=days, freq="D")
    n = len(idx)
    dow = idx.day_of_week.values

    sleep_h = 7.4 + rng.normal(0, 0.7, n)
    if planted:
        sleep_h = sleep_h - np.where(dow >= 5, 0.75, 0.0)
    sleep_h = np.clip(sleep_h, 4.0, 10.0)

    hrv = 62 + rng.normal(0, 4, n)
    if planted:
        prev_sleep = np.concatenate([[sleep_h.mean()], sleep_h[:-1]])
        hrv = hrv + 6.0 * (prev_sleep - sleep_h.mean())
    rhr = 52 + rng.normal(0, 1.2, n)
    skin = rng.normal(0, 0.25, n)
    spo2 = 96.5 + rng.normal(0, 0.6, n)
    resp = 14.5 + rng.normal(0, 0.4, n)
    shift_day = int(n * 0.55)
    ill_start = n - 6
    if planted:
        rhr[shift_day:] += 5.0
        rhr[ill_start:ill_start + 4] += np.array([3, 5, 6, 4])
        hrv[ill_start:ill_start + 4] -= np.array([8, 14, 16, 10])
        skin[ill_start:ill_start + 4] += np.array([0.5, 0.9, 1.1, 0.7])
        resp[ill_start:ill_start + 4] += 1.0
        spo2[ill_start:ill_start + 4] -= 1.2

    steps = np.clip(rng.normal(9000, 2500, n), 1500, None)
    stress = np.clip(35 + rng.normal(0, 6, n), 10, 80)
    bb_high = np.clip(85 + 0.1 * (hrv - 62) + rng.normal(0, 5, n), 30, 100)

    df = pd.DataFrame({
        "date": idx.strftime("%Y-%m-%d"),
        "steps": steps.round(),
        "rhr": rhr.round(1),
        "hrv_overnight_avg": hrv.round(1),
        "sleep_total_s": (sleep_h * 3600).round(),
        "sleep_score": np.clip(60 + (sleep_h - 6) * 10 + rng.normal(0, 4, n), 30, 100).round(),
        "stress_avg": stress.round(),
        "body_battery_high": bb_high.round(),
        "body_battery_low": np.clip(bb_high - 60 + rng.normal(0, 5, n), 5, 60).round(),
        "spo2_avg": spo2.round(1),
        "resp_avg": resp.round(1),
        "skin_temp_dev": skin.round(2),
        "vo2max": np.round(48 + np.linspace(0, 1.5, n) + rng.normal(0, 0.15, n), 1),
    })
    return df


def make_activities(days: int = 240, seed: int = 11, end: date | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    end = end or date.today()
    rows = []
    for i in range(days):
        d = end - timedelta(days=days - 1 - i)
        wd = d.weekday()
        if wd in (1, 3, 5):  # run days
            dur = float(rng.normal(2700, 600)) if wd != 5 else float(rng.normal(4800, 900))
            hard = wd == 3
            rows.append({
                "id": f"syn-{i}", "start": f"{d.isoformat()}T07:00:00", "type": "running",
                "duration_s": max(900, dur), "distance_m": max(3000, dur / 330 * 1000),
                "avg_hr": 165 if hard else 148, "max_hr": 182 if hard else 165,
                "load": (dur / 60) * (1.6 if hard else 1.0), "source": "synthetic",
            })
        elif wd == 0:
            rows.append({
                "id": f"syn-{i}", "start": f"{d.isoformat()}T18:00:00", "type": "strength_training",
                "duration_s": 3000.0, "distance_m": None, "avg_hr": 118, "max_hr": 150,
                "load": 35.0, "source": "synthetic",
            })
    return pd.DataFrame(rows)


def load_demo(conn) -> None:
    from . import db as db_mod
    from .db import upsert_activity, upsert_daily

    for r in make_daily().to_dict("records"):
        upsert_daily(conn, r.pop("date"), r)
    for r in make_activities().to_dict("records"):
        upsert_activity(conn, r.pop("id"), {k: (None if pd.isna(v) else v) for k, v in r.items()})
    db_mod.mark_demo(conn)
    conn.commit()
