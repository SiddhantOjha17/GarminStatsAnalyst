"""Deterministic readiness + recommendations. Every output lists the factors and data behind it.
The LLM only *explains* these; it never decides them."""
from __future__ import annotations

import sqlite3
from datetime import date

import numpy as np
import pandas as pd

from ..analytics import constants as C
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
            pts = -3 if (h["z"] is not None and h["z"] <= C.READY_HRV_Z_SEVERE) else -2
            add("HRV", pts, f"7-day HRV {h['current_ms']} ms is below your band {h['band_ms'][0]}–{h['band_ms'][1]} ms")
        else:
            add("HRV", 0, f"7-day HRV {h['current_ms']} ms is {h['status']} your band")

    if "rhr" in df:
        z = baselines.robust_z(df["rhr"]).tail(3).mean()
        if np.isfinite(z):
            pts = -2 if z >= C.READY_RHR_Z_BAD else -1 if z >= C.READY_RHR_Z_MILD else 0
            add("Resting HR", pts, f"3-day average is {z:+.1f} robust SD vs your baseline")

    if "sleep_h" in df and df["sleep_h"].tail(1).notna().all():
        last = float(df["sleep_h"].iloc[-1])
        pts = -2 if last < C.READY_SLEEP_SEVERE_H else -1 if last < C.READY_SLEEP_SHORT_H else 0
        add("Last night's sleep", pts, f"{last:.1f} h")
    target = float(profile.get("sleep_target_h") or C.DEFAULT_SLEEP_TARGET_H)
    if "sleep_h" in df and df["sleep_h"].tail(3).notna().sum() >= 2:
        debt = float((target - df["sleep_h"].tail(3)).clip(lower=0).sum())
        add("3-night sleep debt", -1 if debt >= C.SLEEP_DEBT_FLAG_H else 0, f"{debt:.1f} h short of a {target:.1f} h target")

    ls = load.load_status(df)
    if ls:
        a = ls["acwr"]
        pts = -2 if a >= C.ACWR_SPIKE else -1 if a >= C.ACWR_HIGH else 0
        add("Training load", pts, f"acute:chronic {a}")

    ill = anomalies.illness_status(df)
    if ill["status"] == "alert":
        add("Illness/overreach signature", -4, f"{ill['peak_signals_last3d']} strain signals elevated together")
    elif ill["status"] == "watch":
        add("Illness/overreach signature", -2, "2 strain signals elevated together")

    for col, name in (("soreness", "Soreness"), ("illness", "Illness (journal)")):
        if col in df and pd.notna(df[col].iloc[-1]):
            v = float(df[col].iloc[-1])
            if col == "soreness" and v >= C.READY_SORENESS:
                add(name, -1, f"logged {v:.0f}/5")
            if col == "illness" and v >= 1:
                add(name, -4, "you logged feeling ill")
    if "training_readiness" in df and pd.notna(df["training_readiness"].iloc[-1]) and df["training_readiness"].iloc[-1] < C.READY_GARMIN_LOW:
        add("Garmin Training Readiness", -1, f"{df['training_readiness'].iloc[-1]:.0f}/100")

    score = sum(f["points"] for f in factors)
    state = "green" if score >= C.READY_GREEN_MIN else "amber" if score >= C.READY_AMBER_MIN else "red"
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
    phase = "taper" if days <= C.PHASE_TAPER_DAYS else "peak" if days <= C.PHASE_PEAK_DAYS else "build" if days <= C.PHASE_BUILD_DAYS else "base"
    return {"days_to_race": days, "phase": phase, "race": profile.get("race_name"), "weeks": round(days / 7, 1)}


INJURY_GREEN = ("Recovery markers look fine. Train as planned, but keep every session pain-free and avoid movements that aggravate "
                "your noted injury. Don't add intensity or volume while it's sore.")


def week_template(days: int, phase: str | None, injured: bool) -> str:
    """A generic weekly structure from the days the user can train. Deterministic; not a personalised plan."""
    d = max(1, min(7, int(days)))
    hard = 0 if injured or phase in ("base", "post-race") else 1 if (d <= 4 or phase == "taper") else 2
    easy, rest = d - hard, 7 - d
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    hard_txt = (f"{plural(hard, 'hard/quality session')} (never on back-to-back days; put the hardest after a rest or easy day)"
                if hard else "no hard sessions (keep everything conversational)")
    tail = f" and {plural(rest, 'rest day')}" if rest else ". With 7 days, make at least one a very easy recovery day"
    return f"With {plural(d, 'training day')} a week: {hard_txt}, {plural(easy, 'easy session')}{tail}."


def recommendations(conn: sqlite3.Connection) -> dict:
    df = data.load_frame(conn)
    profile = data.load_profile(conn)
    if df.empty or len(df) < 14:
        return {"readiness": {"state": "unknown", "factors": []}, "recommendations": [], "phase": None}
    r = readiness(df, profile)
    phase = goal_phase(profile)
    recs: list[Recommendation] = []
    injury = (profile.get("injuries") or "").strip()
    injured = bool(injury)
    days_avail = profile.get("weekly_days_available")

    if r["state"] in SESSION:
        text = INJURY_GREEN if (injured and r["state"] == "green") else SESSION[r["state"]]
        recs.append(Recommendation(1, {"green": "Green light today" if not injured else "Green light, with care", "amber": "Dial it back today",
                                       "red": "Prioritise recovery today"}[r["state"]],
                                   text, "today", [f["factor"] for f in r["factors"] if f["points"] < 0]))
    if injured:
        recs.append(Recommendation(1, "Protect your injury", f"You noted: “{injury[:140]}”. This app can't judge which movements are safe for it. "
                                   "Stop anything that causes or worsens pain, avoid adding intensity or volume while it's sore, and see a "
                                   "physio or doctor if it persists or gets worse.", "safety", ["injuries"]))
    ill = anomalies.illness_status(df)
    if ill["status"] in ("watch", "alert"):
        recs.append(Recommendation(1, "Possible illness / overreach", "Several recovery markers are off together. Avoid hard "
                                   "sessions until RHR and HRV normalise for 2 days. See a clinician if you have symptoms.",
                                   "safety", ["illness"]))
    ls = load.load_status(df)
    if ls and ls["acwr"] >= C.ACWR_HIGH:
        recs.append(Recommendation(2, "Cap this week's load", f"Acute:chronic is {ls['acwr']}. Hold weekly load to ≤ last week "
                                   "and make sure at least 2 days are truly easy.", "load", ["acwr"]))
    if ls and ls.get("ramp_pct_last_full_week") and ls["ramp_pct_last_full_week"] > C.RAMP_FLAG_PCT:
        recs.append(Recommendation(2, "Slow the ramp", f"Last full week was +{ls['ramp_pct_last_full_week']:.0f}% vs your 4-week "
                                   "average. Aim for ≤10% increases, with a lighter week every 3–4.", "load", ["ramp"]))
    dist = load.intensity_distribution(df)
    if dist and dist["moderate_pct"] + dist["hard_pct"] > C.MODHARD_FLAG_PCT:
        recs.append(Recommendation(3, "Polarise your intensity", f"{dist['moderate_pct'] + dist['hard_pct']:.0f}% of the last 28 days "
                                   "was moderate or hard. Make easy days genuinely easy (conversational) to protect quality days.",
                                   "load", ["intensity_distribution"]))
    if "sleep_h" in df and df["sleep_h"].tail(14).notna().sum() >= 7:
        avg = float(df["sleep_h"].tail(14).mean())
        target = float(profile.get("sleep_target_h") or C.DEFAULT_SLEEP_TARGET_H)
        if avg < target - 0.5:
            recs.append(Recommendation(2, "Close the sleep gap", f"14-day average {avg:.1f} h vs {target:.1f} h target. Sleep is "
                                       "your biggest lever for HRV/recovery; try a fixed wake time and a 30-min earlier bedtime.",
                                       "sleep", ["sleep_h"]))
    if phase:
        txt = {"taper": "Reduce volume 30–50% but keep a little intensity; prioritise sleep and fuelling.",
               "peak": ("Keep race-specific work only as far as the injury allows pain-free; protect recovery between sessions." if injured
                        else "Race-specific work is the priority. Protect recovery between key sessions."),
               "build": ("Progress volume and intensity only while the injury stays pain-free; hold steady or step back if it flares." if injured
                         else "Progress volume gradually and add one quality session per week if recovery stays green."),
               "base": "Build aerobic base with mostly easy volume and consistency.",
               "post-race": "Recover: easy movement for 1–2 weeks before building again."}[phase["phase"]]
        recs.append(Recommendation(3, f"Phase: {phase['phase']} ({phase['days_to_race']} days to {phase.get('race') or 'race'})",
                                   txt, "goal", ["race_date"]))
    if isinstance(days_avail, (int, float)) and 1 <= days_avail <= 7:
        recs.append(Recommendation(3, f"Shape your week around {int(days_avail)} training days",
                                   week_template(int(days_avail), phase["phase"] if phase else None, injured), "week", ["weekly_days_available"]))
    if not phase and not profile.get("goals"):
        recs.append(Recommendation(4, "Set your goals", "Add a goal (and a race date if you have one) on the Profile page so "
                                   "recommendations can be tailored to your training phase.", "goal", []))
    if "weight_kg" in df and df["weight_kg"].notna().sum() >= 6:
        w = df["weight_kg"].dropna().ewm(span=7).mean()
        wk = (w.iloc[-1] - w.iloc[max(0, len(w) - 8)]) if len(w) >= 8 else None
        if wk is not None and abs(wk) > C.WEIGHT_WEEK_KG:
            recs.append(Recommendation(3, "Weight changing quickly", f"Smoothed weight moved {wk:+.1f} kg over ~a week. For sustainable "
                                       "change aim for ≤0.5–1% of body weight per week.", "goal", ["weight_kg"]))
    recs.sort(key=lambda x: x.priority)
    return {"readiness": r, "recommendations": [x.to_dict() for x in recs], "phase": phase}
