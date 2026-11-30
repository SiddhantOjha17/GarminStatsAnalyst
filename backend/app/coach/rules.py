"""Deterministic readiness + recommendations. Every output lists the factors and data behind it.
The LLM only *explains* these; it never decides them."""
from __future__ import annotations

import sqlite3
from datetime import date

import numpy as np
import pandas as pd

from ..analytics import anomalies, baselines, data, hrv, insights as ins_mod, load
from ..analytics.types import Recommendation


def readiness(df: pd.DataFrame, profile: dict | None = None) -> dict:
    """Green / amber / red score from recovery markers. Points are negative-only (what is wrong)."""
    profile = profile or {}
    factors: list[dict] = []

    def add(name: str, pts: int, detail: str):
        factors.append({"factor": name, "points": pts, "detail": detail})

    if df.empty or len(df) < 14:
        return {"state": "unknown", "score": None, "factors": [], "message": "Not enough data yet."}

    h = hrv.hrv_status(df)
    if h and h["status"] != "insufficient":
        if h["status"] == "below":
            pts = -3 if (h["z"] is not None and h["z"] <= -2) else -2
            add("HRV", pts, f"7-day HRV {h['current_ms']} ms is below your band {h['band_ms'][0]}–{h['band_ms'][1]} ms")
        else:
            add("HRV", 0, f"7-day HRV {h['current_ms']} ms is {h['status']} your band")

    if "rhr" in df:
        z = baselines.robust_z(df["rhr"]).tail(3).mean()
        if np.isfinite(z):
            pts = -2 if z >= 1.5 else -1 if z >= 1.0 else 0
            add("Resting HR", pts, f"3-day average is {z:+.1f} robust SD vs your baseline")

    if "sleep_h" in df and df["sleep_h"].tail(1).notna().all():
        last = float(df["sleep_h"].iloc[-1])
        pts = -2 if last < 5 else -1 if last < 6 else 0
        add("Last night's sleep", pts, f"{last:.1f} h")
    target = float(profile.get("sleep_target_h") or 7.5)
    if "sleep_h" in df and df["sleep_h"].tail(3).notna().sum() >= 2:
        debt = float((target - df["sleep_h"].tail(3)).clip(lower=0).sum())
        add("3-night sleep debt", -1 if debt >= 2.5 else 0, f"{debt:.1f} h short of a {target:.1f} h target")

    ls = load.load_status(df)
    if ls:
        a = ls["acwr"]
        pts = -2 if a >= 1.5 else -1 if a >= 1.3 else 0
        add("Training load", pts, f"acute:chronic {a}")

    ill = anomalies.illness_status(df)
    if ill["status"] == "alert":
        add("Illness/overreach signature", -4, f"{ill['peak_signals_last3d']} strain signals elevated together")
    elif ill["status"] == "watch":
        add("Illness/overreach signature", -2, "2 strain signals elevated together")

    for col, name in (("soreness", "Soreness"), ("illness", "Illness (journal)")):
        if col in df and pd.notna(df[col].iloc[-1]):
            v = float(df[col].iloc[-1])
            if col == "soreness" and v >= 4:
                add(name, -1, f"logged {v:.0f}/5")
            if col == "illness" and v >= 1:
                add(name, -4, "you logged feeling ill")
    if "training_readiness" in df and pd.notna(df["training_readiness"].iloc[-1]) and df["training_readiness"].iloc[-1] < 40:
        add("Garmin Training Readiness", -1, f"{df['training_readiness'].iloc[-1]:.0f}/100")

    score = sum(f["points"] for f in factors)
    state = "green" if score >= -1 else "amber" if score >= -3 else "red"
    missing = [f for f in ("HRV", "Resting HR") if f not in {x["factor"] for x in factors}]
    return {"state": state, "score": score, "factors": factors,
            "confidence": "reduced" if missing else "normal",
            "message": ("Missing " + ", ".join(missing) + " data: readiness is less reliable.") if missing else ""}


SESSION = {
    "green": "Recovery looks fine. Do your planned session, including quality/hard work if it's scheduled.",
    "amber": "Some recovery markers are off. Keep it aerobic and easy-to-moderate; trim volume ~20–30% and skip max efforts.",
    "red": "Recovery markers are clearly off. Take a rest day or a short, very easy session (walk, mobility). "
           "If you feel unwell, rest fully.",
}


def goal_phase(profile: dict, today: date | None = None) -> dict | None:
    rd = profile.get("race_date")
    if not rd:
        return None
    today = today or date.today()
    try:
        days = (date.fromisoformat(rd) - today).days
    except ValueError:
        return None
    if days < 0:
        return {"days_to_race": days, "phase": "post-race", "race": profile.get("race_name")}
    phase = "taper" if days <= 14 else "peak" if days <= 35 else "build" if days <= 84 else "base"
    return {"days_to_race": days, "phase": phase, "race": profile.get("race_name"), "weeks": round(days / 7, 1)}


def recommendations(conn: sqlite3.Connection) -> dict:
    df = data.load_frame(conn)
    profile = data.load_profile(conn)
    if df.empty or len(df) < 14:
        return {"readiness": {"state": "unknown", "factors": []}, "recommendations": [], "phase": None}
    r = readiness(df, profile)
    phase = goal_phase(profile)
    recs: list[Recommendation] = []

    if r["state"] in SESSION:
        recs.append(Recommendation(1, {"green": "Green light today", "amber": "Dial it back today", "red": "Prioritise recovery today"}[r["state"]],
                                   SESSION[r["state"]], "today", [f["factor"] for f in r["factors"] if f["points"] < 0]))
    ill = anomalies.illness_status(df)
    if ill["status"] in ("watch", "alert"):
        recs.append(Recommendation(1, "Possible illness / overreach", "Several recovery markers are off together. Avoid hard "
                                   "sessions until RHR and HRV normalise for 2 days. See a clinician if you have symptoms.",
                                   "safety", ["illness"]))
    ls = load.load_status(df)
    if ls and ls["acwr"] >= 1.3:
        recs.append(Recommendation(2, "Cap this week's load", f"Acute:chronic is {ls['acwr']}. Hold weekly load to ≤ last week "
                                   "and make sure at least 2 days are truly easy.", "load", ["acwr"]))
    if ls and ls.get("ramp_pct_last_full_week") and ls["ramp_pct_last_full_week"] > 15:
        recs.append(Recommendation(2, "Slow the ramp", f"Last full week was +{ls['ramp_pct_last_full_week']:.0f}% vs your 4-week "
                                   "average. Aim for ≤10% increases, with a lighter week every 3–4.", "load", ["ramp"]))
    dist = load.intensity_distribution(df)
    if dist and dist["moderate_pct"] + dist["hard_pct"] > 40:
        recs.append(Recommendation(3, "Polarise your intensity", f"{dist['moderate_pct'] + dist['hard_pct']:.0f}% of the last 28 days "
                                   "was moderate or hard. Make easy days genuinely easy (conversational) to protect quality days.",
                                   "load", ["intensity_distribution"]))
    if "sleep_h" in df and df["sleep_h"].tail(14).notna().sum() >= 7:
        avg = float(df["sleep_h"].tail(14).mean())
        target = float(profile.get("sleep_target_h") or 7.5)
        if avg < target - 0.5:
            recs.append(Recommendation(2, "Close the sleep gap", f"14-day average {avg:.1f} h vs {target:.1f} h target. Sleep is "
                                       "your biggest lever for HRV/recovery; try a fixed wake time and a 30-min earlier bedtime.",
                                       "sleep", ["sleep_h"]))
    if phase:
        txt = {"taper": "Reduce volume 30–50% but keep a little intensity; prioritise sleep and fuelling.",
               "peak": "Race-specific work is the priority. Protect recovery between key sessions.",
               "build": "Progress volume gradually and add one quality session per week if recovery stays green.",
               "base": "Build aerobic base with mostly easy volume and consistency.",
               "post-race": "Recover: easy movement for 1–2 weeks before building again."}[phase["phase"]]
        recs.append(Recommendation(3, f"Phase: {phase['phase']} ({phase['days_to_race']} days to {phase.get('race') or 'race'})",
                                   txt, "goal", ["race_date"]))
    elif not profile.get("goals"):
        recs.append(Recommendation(4, "Set your goals", "Add a goal (and a race date if you have one) on the Profile page so "
                                   "recommendations can be tailored to your training phase.", "goal", []))
    if "weight_kg" in df and df["weight_kg"].notna().sum() >= 6:
        w = df["weight_kg"].dropna().ewm(span=7).mean()
        wk = (w.iloc[-1] - w.iloc[max(0, len(w) - 8)]) if len(w) >= 8 else None
        if wk is not None and abs(wk) > 1.0:
            recs.append(Recommendation(3, "Weight changing quickly", f"Smoothed weight moved {wk:+.1f} kg over ~a week. For sustainable "
                                       "change aim for ≤0.5–1% of body weight per week.", "goal", ["weight_kg"]))
    recs.sort(key=lambda x: x.priority)
    return {"readiness": r, "recommendations": [x.to_dict() for x in recs], "phase": phase}
