"""Assemble all analytics into Insight objects, each with evidence, n, uncertainty and caveats."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

from . import anomalies, baselines, data, hrv, load, patterns
from . import constants as C
from .baselines import METRICS
from .types import Insight

DRIVERS = ["sleep_h", "bedtime_h", "stress_avg", "steps", "load", "hard_min", "active_min",
           "alcohol", "caffeine", "soreness", "mood"]
OUTCOMES = ["hrv_overnight_avg", "rhr", "sleep_score", "sleep_h", "body_battery_high", "stress_avg"]
# Pairs that are definitional rather than informative (sleep score is computed from sleep duration, etc.);
# excluded *before* testing so they neither show up nor inflate the multiple-comparison correction.
TRIVIAL = frozenset({("sleep_h", "sleep_score"), ("sleep_h", "sleep_h"), ("bedtime_h", "sleep_h"), ("bedtime_h", "sleep_score")})
LAG_WORDS = {0: "same day/night", 1: "the day before", 2: "2 days before", 3: "3 days before"}

HRV_CAVEAT = "Wrist-derived HRV is a trend signal; single nights are noisy."
N1_CAVEAT = "Observational data from one person: associations, not proof of cause."


def label(m: str) -> str:
    return METRICS.get(m, (m.replace("_", " "),))[0] if m in METRICS else {
        "bedtime_h": "Bedtime", "load": "Training load", "hard_min": "Hard-intensity minutes",
        "active_min": "Active minutes", "alcohol": "Alcohol (journal)", "caffeine": "Caffeine (journal)",
        "soreness": "Soreness (journal)", "mood": "Mood (journal)",
    }.get(m, m.replace("_", " "))


def unit(m: str) -> str:
    u = METRICS[m][1] if m in METRICS else {"bedtime_h": "h", "load": "", "hard_min": "min", "active_min": "min"}.get(m, "")
    return _spaced(u)


def _spaced(u: str) -> str:
    return f" {u}" if u and u[0].isalpha() else u


def _window(df: pd.DataFrame) -> str:
    return f"{df.index.min():%Y-%m-%d} → {df.index.max():%Y-%m-%d}"


def data_quality(df: pd.DataFrame) -> list[Insight]:
    out = []
    last14 = df.tail(14)
    for col, nm in (("hrv_overnight_avg", "HRV"), ("sleep_h", "sleep")):
        if col in df:
            miss = int(last14[col].isna().sum())
            if miss >= 4:
                out.append(Insight("quality", col, f"{miss} of the last 14 days have no {nm} data",
                                   f"Missing {nm} data weakens baselines and any pattern that depends on it. "
                                   "Wearing the band to sleep consistently improves every insight.",
                                   severity="watch", confidence="n/a", n=14 - miss, window=_window(last14)))
    present = [c for c in ("hrv_overnight_avg", "rhr", "sleep_score", "stress_avg", "spo2_avg", "skin_temp_dev",
                           "body_battery_high", "vo2max", "training_readiness") if c in df and df[c].notna().any()]
    missing = [c for c in ("hrv_overnight_avg", "rhr", "sleep_score", "skin_temp_dev", "body_battery_high")
               if c not in present]
    if missing:
        out.append(Insight("quality", "coverage", "Some metrics are not in your data",
                           "Not available: " + ", ".join(label(m) for m in missing) + ". Related insights are skipped.",
                           severity="info", confidence="n/a"))
    return out


def baseline_insights(df: pd.DataFrame) -> list[Insight]:
    out = []
    summ = baselines.baseline_summary(df)
    for m, s in summ.items():
        if s["direction"] is None or s["stale_days"] > 3 or s["z7"] is None:
            continue
        z7 = s["z7"]
        bad = (s["direction"] == "up_bad" and z7 >= C.Z_SUSTAINED) or (s["direction"] == "down_bad" and z7 <= -C.Z_SUSTAINED)
        good = (s["direction"] == "up_bad" and z7 <= -C.Z_SUSTAINED) or (s["direction"] == "down_bad" and z7 >= C.Z_SUSTAINED)
        if m == "vo2max" or not (bad or good):
            continue
        direction = "above" if z7 > 0 else "below"
        out.append(Insight(
            "baseline", m, f"{s['label']} has been {direction} your normal for the past week",
            f"7-day average {s['mean7']:.{s['decimals']}f}{_spaced(s['unit'])} vs your usual {s['baseline']:.{s['decimals']}f}{_spaced(s['unit'])} "
            f"({z7:+.1f} robust SD). " + ("This is the unfavourable direction." if bad else "This is the favourable direction."),
            severity="watch" if bad else "positive", confidence="descriptive", n=7, effect=z7,
            window="last 7 days vs 60-day baseline", evidence=s,
            caveats=[HRV_CAVEAT] if m == "hrv_overnight_avg" else []))
    return out


def hrv_insight(df: pd.DataFrame) -> list[Insight]:
    h = hrv.hrv_status(df)
    if not h or h["status"] == "insufficient":
        return []
    sev = {"below": "watch", "above": "positive", "within": "info"}[h["status"]]
    txt = {"below": "7-day HRV is below your personal range, which often accompanies accumulated fatigue, poor sleep, illness or alcohol.",
           "within": "7-day HRV is inside your personal range.",
           "above": "7-day HRV is above your personal range, typically a sign of good recovery."}[h["status"]]
    return [Insight("hrv", "hrv_overnight_avg", f"HRV trend: {h['status']} your baseline band",
                    f"{txt} Current {h['current_ms']} ms vs baseline {h['baseline_ms']} ms "
                    f"(band {h['band_ms'][0]}–{h['band_ms'][1]}).",
                    severity=sev, confidence="descriptive", n=h["nights_used"], effect=h["z"],
                    window="7 nights vs prior 60", evidence=h, caveats=[HRV_CAVEAT])]


def load_insights(df: pd.DataFrame) -> list[Insight]:
    out = []
    ls = load.load_status(df)
    if not ls:
        return out
    a = ls["acwr"]
    if a >= C.ACWR_SPIKE:
        out.append(Insight("load", "acwr", f"Training load spike (acute:chronic = {a})",
                           "Your last week is much heavier than your 4-week norm. Ratios ≥1.5 are associated with higher "
                           "injury/illness risk in athlete cohorts. Consider an easier few days.",
                           severity="alert", confidence="descriptive", effect=a, evidence=ls,
                           caveats=["Load units come from Garmin or are estimated from heart rate; accuracy varies by activity."]))
    elif a >= C.ACWR_HIGH:
        out.append(Insight("load", "acwr", f"Load is ramping quickly (acute:chronic = {a})",
                           "Above the 0.8–1.3 range typically considered sustainable. Fine for a short build, "
                           "but avoid stacking more hard days.", severity="watch", confidence="descriptive",
                           effect=a, evidence=ls))
    elif a < C.ACWR_LOW:
        out.append(Insight("load", "acwr", f"Load is below your recent norm (acute:chronic = {a})",
                           "Training load has dropped versus the last 4 weeks, so fitness may drift down if sustained "
                           "(fine if this is a planned recovery/taper).", severity="info", confidence="descriptive",
                           effect=a, evidence=ls))
    r = ls.get("ramp_pct_last_full_week")
    if r is not None and r > C.RAMP_FLAG_PCT:
        out.append(Insight("load", "ramp", f"Weekly load rose {r:.0f}% vs your 4-week average",
                           "Increases above ~10–15% per week are a common marker of overreaching risk.",
                           severity="watch", confidence="descriptive", effect=r, evidence=ls))
    if ls.get("monotony") and ls["monotony"] > C.MONOTONY_HIGH:
        out.append(Insight("load", "monotony", f"Training monotony is high ({ls['monotony']})",
                           "Little day-to-day variation in load (hard/easy contrast) is linked with higher strain. "
                           "Make easy days easier and hard days harder.", severity="watch",
                           confidence="descriptive", effect=ls["monotony"], evidence=ls))
    dist = load.intensity_distribution(df)
    if dist:
        sev = "watch" if dist["hard_pct"] + dist["moderate_pct"] > C.MODHARD_FLAG_PCT else "info"
        out.append(Insight("load", "intensity_distribution",
                           f"Last 28 days: {dist['easy_pct']:.0f}% easy / {dist['moderate_pct']:.0f}% moderate / {dist['hard_pct']:.0f}% hard",
                           f"Based on {dist['total_min']} min of activity. Endurance athletes generally do best with ~75–80% of time at easy effort. "
                           + ("Your moderate+hard share is higher than that." if sev == "watch" else "Your split is close to polarized."),
                           severity=sev, confidence="descriptive", evidence=dist,
                           caveats=["Intensity is inferred from average HR; wrist HR is unreliable for strength work."]))
    return out


# Links that exist partly by construction of Garmin's own algorithms (not independent discoveries).
COUPLED = {
    ("stress_avg", "body_battery_high"): "Garmin computes Body Battery partly from stress",
    ("sleep_h", "body_battery_high"): "Garmin computes Body Battery recharge from sleep",
    ("bedtime_h", "body_battery_high"): "Garmin computes Body Battery recharge from sleep",
    ("stress_avg", "sleep_score"): "Garmin's sleep score includes stress during sleep",
    ("sleep_h", "stress_avg"): "all-day average stress includes the hours you sleep, when stress is low",
    ("stress_avg", "sleep_h"): "all-day average stress includes the hours you sleep, when stress is low",
    ("bedtime_h", "stress_avg"): "all-day average stress includes sleeping hours",
    ("stress_avg", "hrv_overnight_avg"): "Garmin derives its stress score from heart-rate variability",
}


def _dedupe_mirrors(keep: list) -> list:
    """Same-night A->B and B->A are one finding: keep the stronger direction."""
    best: dict = {}
    for r in keep:
        if r.lag == 0:
            k = frozenset((r.driver, r.outcome))
            if k not in best or (r.q, -abs(r.rho)) < (best[k].q, -abs(best[k].rho)):
                best[k] = r
    return [r for r in keep if r.lag != 0 or best[frozenset((r.driver, r.outcome))] is r]


def lag_insights(df: pd.DataFrame) -> tuple[list[Insight], dict]:
    drivers = [d for d in DRIVERS if d in df and df[d].notna().sum() >= patterns.MIN_PAIRS]
    outcomes = [o for o in OUTCOMES if o in df and df[o].notna().sum() >= patterns.MIN_PAIRS]
    keep, n_tests = patterns.lagged_relationships(df, drivers, outcomes, skip=TRIVIAL)
    keep = _dedupe_mirrors(keep)
    keep.sort(key=lambda r: (r.driver, r.outcome) in COUPLED)      # independent findings first (stable)
    out = []
    for r in keep:
        if (r.driver, r.outcome) in TRIVIAL:
            continue
        sd_effect = r.slope * r.driver_sd
        direction = "higher" if r.rho > 0 else "lower"
        when = LAG_WORDS[r.lag]
        txt = (f"When {label(r.driver)} is higher ({when}), {label(r.outcome)} tends to be {direction}: "
               f"about {sd_effect:+.1f}{unit(r.outcome)} per +1 SD ({r.driver_sd:.1f}{unit(r.driver)}) of {label(r.driver)}.")
        out.append(Insight(
            "lag_correlation", f"{r.driver}->{r.outcome}", f"{label(r.driver)} ↔ {label(r.outcome)} ({when})",
            txt, severity="info", confidence=patterns.confidence_label(r), n=r.n, effect=round(r.rho, 3),
            ci=(round(r.ci[0], 3), round(r.ci[1], 3)), window=_window(df),
            evidence={"driver": r.driver, "outcome": r.outcome, "lag": r.lag, "rho": r.rho, "q": r.q,
                      "p_raw": r.p, "n": r.n, "n_eff": r.n_eff, "slope": r.slope, "driver_sd": r.driver_sd,
                      "effect_per_sd": sd_effect, "tests_run": n_tests,
                      "ci": [r.ci[0], r.ci[1]], "effect_unit": unit(r.outcome).strip()},
            caveats=([f"Partly built in: {COUPLED[(r.driver, r.outcome)]}, so this link is partly by design."]
                     if (r.driver, r.outcome) in COUPLED else [])
                    + [N1_CAVEAT, f"Corrected for {n_tests} simultaneous tests, trends and weekday effects removed."],
            key=f"{r.driver}|{r.outcome}"))
    return out, {"tests_run": n_tests, "drivers": drivers, "outcomes": outcomes}


def weekday_insights(df: pd.DataFrame) -> list[Insight]:
    out = []
    metrics = [m for m in ("sleep_h", "hrv_overnight_avg", "rhr", "stress_avg", "steps", "body_battery_high") if m in df]
    for e in patterns.weekday_effects(df, metrics):
        m = e["metric"]
        parts = ", ".join(f"{d['day']} {d['dev']:+.{METRICS[m][3] + 1}f}{_spaced(METRICS[m][1])}" for d in e["significant_days"])
        out.append(Insight("weekday", m, f"{label(m)} has a weekly rhythm",
                           f"Days that differ reliably from your usual: {parts} (relative to your trend).",
                           severity="info", confidence="suggestive" if e["q"] > 0.01 else "strong",
                           effect=None, n=int(sum(d["n"] for d in e["days"])), window=_window(df),
                           evidence=e, caveats=[N1_CAVEAT]))
    return out


def change_point_insights(df: pd.DataFrame) -> list[Insight]:
    out = []
    for m in ("rhr", "hrv_overnight_avg", "sleep_h", "vo2max", "stress_avg"):
        if m not in df or df[m].notna().sum() < C.CHANGE_MIN_OBS:
            continue
        for cp in patterns.change_points(df[m])[-2:]:
            up = cp["after"] > cp["before"]
            bad = (METRICS[m][2] == "up_bad" and up) or (METRICS[m][2] == "down_bad" and not up)
            out.append(Insight(
                "change_point", m, f"{label(m)} shifted on {cp['date']}",
                f"Level changed from ~{cp['before']}{unit(m)} to ~{cp['after']}{unit(m)} ({cp['shift_sd']:+.1f} SD) and has "
                f"stayed there for {cp['days_after']} days. Look at what changed around that date (training block, illness, "
                "schedule, sleep, medication, device/firmware).",
                severity="watch" if bad else "positive" if METRICS[m][2] else "info", confidence="descriptive",
                effect=cp["shift_sd"], n=cp["days_before"] + cp["days_after"], window=_window(df), evidence=cp,
                caveats=["Detected statistically; the cause isn't known from the data alone."], key=cp["date"]))
    return out


def illness_insight(df: pd.DataFrame) -> list[Insight]:
    s = anomalies.illness_status(df)
    if s["status"] in ("insufficient", "normal"):
        return []
    n = s["peak_signals_last3d"]
    sev = "alert" if s["status"] == "alert" else "watch"
    return [Insight("illness", "composite", "Early-warning: multiple recovery signals are off together",
                    f"Within the last 3 days, up to {n} of 5 strain signals (RHR↑, HRV↓, skin temp↑, respiration↑, SpO2↓) were beyond "
                    f"{s['z_threshold']} robust SDs at once ({s['signals_flagged_today']} today). This pattern often precedes or accompanies illness or heavy overreaching. "
                    "Consider easing training and monitor how you feel.",
                    severity=sev, confidence="descriptive", n=5, evidence=s,
                    caveats=["Not a diagnosis. If you have symptoms, fever or chest pain, seek medical advice."])]


def period_trends(df: pd.DataFrame, days: int = C.TREND_DAYS) -> list[Insight]:
    """Last `days` vs the previous `days`: Mann-Whitney U, BH-corrected across metrics."""
    cand, rows = ["rhr", "hrv_overnight_avg", "sleep_h", "sleep_score", "stress_avg", "steps", "vo2max", "body_battery_high"], []
    for m in cand:
        if m not in df:
            continue
        cur, prev = df[m].tail(days).dropna(), df[m].iloc[-2 * days:-days].dropna()
        if len(cur) < 14 or len(prev) < 14:
            continue
        _, p = stats.mannwhitneyu(cur, prev, alternative="two-sided")
        scale = (prev - prev.median()).abs().median() * baselines.MAD_TO_SD or prev.std() or 1
        rows.append((m, float(cur.mean() - prev.mean()), float(cur.mean()), float(prev.mean()),
                     float((cur.mean() - prev.mean()) / scale), float(p), len(cur) + len(prev)))
    if not rows:
        return []
    q = multipletests([r[5] for r in rows], method="fdr_bh")[1]
    out = []
    for (m, diff, cm, pm, es, p, n), qv in zip(rows, q):
        if qv < C.FDR_ALPHA and abs(es) >= C.TREND_MIN_EFFECT:
            up = diff > 0
            d = METRICS[m][2]
            good = d is not None and ((d == "up_bad" and not up) or (d == "down_bad" and up))
            out.append(Insight("trend", m, f"{label(m)} {'up' if up else 'down'} over the last {days} days",
                               f"Average {cm:.{METRICS[m][3]}f}{unit(m)} vs {pm:.{METRICS[m][3]}f}{unit(m)} in the "
                               f"previous {days} days ({diff:+.{METRICS[m][3] + 1}f}; effect {es:+.2f} SD; FDR p={qv:.3g}).",
                               severity="positive" if good else "watch" if d else "info",
                               confidence="suggestive", n=n, effect=round(es, 2), window=f"last {days}d vs prior {days}d",
                               evidence={"current": cm, "previous": pm, "q": qv}, caveats=[N1_CAVEAT]))
    return out


SEV_ORDER = {"alert": 0, "watch": 1, "positive": 2, "info": 3}
CONF_ORDER = {"strong": 0, "suggestive": 1, "descriptive": 2, "low": 3, "n/a": 4}


def generate(conn: sqlite3.Connection) -> dict:
    df = data.load_frame(conn)
    if df.empty or len(df) < 14:
        return {"insights": [], "meta": {"status": "insufficient", "days": 0 if df.empty else len(df),
                                         "message": "Need at least 14 days of data. Import your Garmin export or run a sync."}}
    ins: list[Insight] = []
    ins += illness_insight(df)
    ins += hrv_insight(df)
    ins += baseline_insights(df)
    ins += load_insights(df)
    ins += period_trends(df)
    ins += change_point_insights(df)
    lag, lag_meta = lag_insights(df)
    ins += lag
    ins += weekday_insights(df)
    ins += data_quality(df)
    dismissed = {r[0] for r in conn.execute("SELECT id FROM dismissed_insights")}
    ins = [i for i in ins if i.id not in dismissed]
    ins.sort(key=lambda i: (SEV_ORDER[i.severity], CONF_ORDER.get(i.confidence, 9)))
    return {"insights": [i.to_dict() for i in ins],
            "meta": {"status": "ok", "days": len(df), "window": _window(df), **lag_meta}}
