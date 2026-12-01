"""Pattern recognition: lagged driver->outcome relationships (FDR-controlled), weekday effects,
change-points. Everything reports n, effect size and uncertainty; nothing is reported as causal."""
from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

from . import constants as C
from .baselines import MAD_TO_SD, METRICS

MIN_PAIRS = C.MIN_PAIRS


# ---------- preprocessing ----------
def residualize(s: pd.Series, window: int = 29, weekday: bool = True) -> pd.Series:
    """Remove slow trend (centered rolling median) and weekday means so that shared trends or
    shared weekly rhythm cannot manufacture a correlation."""
    trend = s.rolling(window, center=True, min_periods=max(7, window // 3)).median()
    r = s - trend
    if weekday:
        r = r - r.groupby(r.index.day_of_week).transform("mean")
    return r


def _ac1(x: np.ndarray) -> float:
    x = x - x.mean()
    d = (x ** 2).sum()
    return float((x[:-1] * x[1:]).sum() / d) if d > 0 else 0.0


# ---------- lagged relationships ----------
@dataclass
class LagResult:
    driver: str
    outcome: str
    lag: int
    n: int
    n_eff: float
    rho: float
    p: float
    q: float = np.nan
    ci: tuple[float, float] = (np.nan, np.nan)
    slope: float = np.nan        # outcome units per +1 driver unit (Theil-Sen, original scale)
    driver_sd: float = np.nan


def lag_test(df: pd.DataFrame, driver: str, outcome: str, lag: int, detrend: bool = True) -> LagResult | None:
    if driver not in df or outcome not in df:
        return None
    x_raw, y_raw = df[driver], df[outcome]
    x = residualize(x_raw) if detrend else x_raw
    y = residualize(y_raw) if detrend else y_raw
    pair = pd.concat([x.shift(lag), y], axis=1, keys=["x", "y"]).dropna()
    if len(pair) < MIN_PAIRS or pair["x"].nunique() < 4 or pair["y"].nunique() < 4:
        return None
    xv, yv = pair["x"].to_numpy(), pair["y"].to_numpy()
    rho, _ = stats.spearmanr(xv, yv)
    if not np.isfinite(rho):
        return None
    # effective sample size corrects for autocorrelation in both series (Bretherton et al. 1999)
    r1x, r1y = _ac1(xv), _ac1(yv)
    n = len(pair)
    n_eff = float(np.clip(n * (1 - r1x * r1y) / (1 + r1x * r1y), 4, n))
    t = rho * np.sqrt((n_eff - 2) / max(1e-12, 1 - rho ** 2))
    p = float(2 * stats.t.sf(abs(t), n_eff - 2))
    # Fisher-z CI using n_eff
    z = np.arctanh(np.clip(rho, -0.999, 0.999))
    se = 1 / np.sqrt(max(n_eff - 3, 1.0))
    ci = (float(np.tanh(z - 1.96 * se)), float(np.tanh(z + 1.96 * se)))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        slope = float(stats.theilslopes(yv, xv)[0])
    return LagResult(driver, outcome, lag, n, round(n_eff, 1), float(rho), p, ci=ci, slope=slope,
                     driver_sd=float(np.nanstd(x_raw.dropna())))


def lagged_relationships(df: pd.DataFrame, drivers: list[str], outcomes: list[str],
                         lags=C.LAGS, alpha: float = C.FDR_ALPHA, skip=frozenset()) -> tuple[list[LagResult], int]:
    """Test every driver x outcome x lag, control the FDR (Benjamini-Hochberg) over *all* tests,
    return (significant results sorted by strength, number of tests run)."""
    res: list[LagResult] = []
    for d in drivers:
        for o in outcomes:
            if d == o or (d, o) in skip:
                continue
            for lag in lags:
                r = lag_test(df, d, o, lag)
                if r:
                    res.append(r)
    if not res:
        return [], 0
    q = multipletests([r.p for r in res], alpha=alpha, method="fdr_bh")[1]
    for r, qv in zip(res, q):
        r.q = float(qv)
    sig = [r for r in res if r.q < alpha and abs(r.rho) >= C.MIN_ABS_RHO]
    sig.sort(key=lambda r: (r.q, -abs(r.rho)))
    # for one driver/outcome pair keep the strongest lag only (adjacent lags are near-duplicates)
    seen, keep = set(), []
    for r in sig:
        k = (r.driver, r.outcome)
        if k not in seen:
            seen.add(k)
            keep.append(r)
    return keep, len(res)


def confidence_label(r: LagResult) -> str:
    if r.q < C.STRONG_Q and abs(r.rho) >= C.STRONG_RHO and r.n_eff >= C.STRONG_NEFF:
        return "strong"
    return "suggestive"


# ---------- weekday effects ----------
def weekday_effects(df: pd.DataFrame, metrics: list[str], alpha: float = C.FDR_ALPHA) -> list[dict]:
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    out, pvals = [], []
    for m in metrics:
        if m not in df or df[m].notna().sum() < C.WEEKDAY_MIN_OBS:
            continue
        r = residualize(df[m], weekday=False).dropna()
        groups = [r[r.index.day_of_week == d].to_numpy() for d in range(7)]
        if any(len(g) < C.WEEKDAY_MIN_PER_DAY for g in groups):
            continue
        h, p = stats.kruskal(*groups)
        days = []
        for d, g in enumerate(groups):
            mean = float(g.mean())
            sem = float(g.std(ddof=1) / np.sqrt(len(g)))
            days.append({"day": names[d], "dev": round(mean, 3), "lo": round(mean - 2.69 * sem, 3),
                         "hi": round(mean + 2.69 * sem, 3), "n": len(g)})  # Bonferroni over 7 days
        out.append({"metric": m, "p": float(p), "days": days})
        pvals.append(p)
    if not out:
        return []
    q = multipletests(pvals, alpha=alpha, method="fdr_bh")[1]
    for o, qv in zip(out, q):
        o["q"] = float(qv)
        o["significant_days"] = [d for d in o["days"] if d["lo"] > 0 or d["hi"] < 0]
    return [o for o in out if o["q"] < alpha and o["significant_days"]]


# ---------- change points ----------
def change_points(s: pd.Series, min_size: int = C.CHANGE_MIN_DAYS, min_shift_sd: float = C.CHANGE_MIN_SHIFT_SD,
                  pen_mult: float = 3.0) -> list[dict]:
    """Sustained level shifts (PELT on the standardized series). Requires >= min_size days on each
    side and a shift of >= min_shift_sd robust SDs, so day-to-day noise and short blips are ignored."""
    import ruptures as rpt

    x = s.interpolate(limit=3).dropna()
    if len(x) < 3 * min_size:
        return []
    med = x.median()
    scale = (x - med).abs().median() * MAD_TO_SD
    if not scale or not np.isfinite(scale):
        return []
    z = ((x - med) / scale).to_numpy().reshape(-1, 1)
    algo = rpt.Pelt(model="l2", min_size=min_size, jump=1).fit(z)
    bkps = algo.predict(pen=pen_mult * np.log(len(z)))[:-1]
    out, prev = [], 0
    edges = [0, *bkps, len(z)]
    for i, b in enumerate(bkps):
        before = np.median(z[edges[i]:b])
        after = np.median(z[b:edges[i + 2]])
        shift = float(after - before)
        if abs(shift) >= min_shift_sd:
            raw_before = float(x.iloc[edges[i]:b].median())
            raw_after = float(x.iloc[b:edges[i + 2]].median())
            out.append({"date": x.index[b].strftime("%Y-%m-%d"), "before": round(raw_before, 2),
                        "after": round(raw_after, 2), "shift_sd": round(shift, 2),
                        "days_before": b - edges[i], "days_after": edges[i + 2] - b})
    return out


def lag_grid(df: pd.DataFrame, drivers: list[str], outcomes: list[str], lags=(0, 1, 2, 3), skip=frozenset()) -> list[dict]:
    """Every tested driver x outcome x lag with FDR q-values (for the heatmap: shows what was *not* found too)."""
    res = []
    for d in drivers:
        for o in outcomes:
            if d == o or (d, o) in skip:
                continue
            for lag in lags:
                r = lag_test(df, d, o, lag)
                if r:
                    res.append(r)
    if not res:
        return []
    q = multipletests([r.p for r in res], method="fdr_bh")[1]
    return [{"driver": r.driver, "outcome": r.outcome, "lag": r.lag, "rho": round(r.rho, 3), "q": float(qv),
             "n": r.n, "significant": bool(qv < C.FDR_ALPHA and abs(r.rho) >= C.MIN_ABS_RHO)} for r, qv in zip(res, q)]
