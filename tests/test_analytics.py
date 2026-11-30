import numpy as np
import pandas as pd
import pytest

from app import db, synthetic
from app.analytics import anomalies, baselines, data, hrv, insights, load, patterns
from app.coach import rules


def frame(planted=True, seed=7, days=240):
    df = synthetic.make_daily(days=days, seed=seed, planted=planted)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")
    df["sleep_h"] = df["sleep_total_s"] / 3600
    return df


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    synthetic.load_demo(c)
    yield c
    c.close()


def test_planted_lag_effect_recovered():
    df = frame()
    res, n_tests = patterns.lagged_relationships(df, ["sleep_h"], ["hrv_overnight_avg"])
    assert n_tests > 0
    r = next(x for x in res if x.driver == "sleep_h" and x.outcome == "hrv_overnight_avg")
    assert r.lag == 1 and r.rho > 0.4 and r.q < 0.001
    # planted slope is 6 ms per hour of sleep (before noise attenuation of the rank estimate)
    assert 3.0 < r.slope < 9.0


def test_null_data_yields_no_findings_fdr():
    """No planted effects, many seeds: false positives must stay rare thanks to FDR control."""
    false_pos = 0
    for seed in range(12):
        df = frame(planted=False, seed=100 + seed)
        df["load"] = np.random.default_rng(seed).normal(50, 10, len(df))
        res, _ = patterns.lagged_relationships(
            df, ["sleep_h", "steps", "stress_avg", "load"], ["hrv_overnight_avg", "rhr", "sleep_score", "body_battery_high"])
        false_pos += len([r for r in res if (r.driver, r.outcome) not in {("sleep_h", "sleep_score")}])
    # nominal FDR 5% over 12 runs; a handful of real structural links (bb<-hrv noise coupling) are not driver pairs
    assert false_pos <= 3


def test_trend_alone_does_not_create_correlation():
    idx = pd.date_range("2026-01-01", periods=200, freq="D")
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"a": np.linspace(0, 10, 200) + rng.normal(0, .5, 200),
                       "b": np.linspace(5, 9, 200) + rng.normal(0, .5, 200)}, index=idx)
    r = patterns.lag_test(df, "a", "b", 0)
    assert r is not None and abs(r.rho) < 0.25  # raw Spearman would be ~0.9


def test_change_point_detected_and_noise_ignored():
    df = frame()
    cps = patterns.change_points(df["rhr"])
    assert any(abs(pd.Timestamp(c["date"]) - df.index[int(len(df) * .55)]).days <= 6 for c in cps)
    flat = frame(planted=False)
    assert patterns.change_points(flat["rhr"]) == []


def test_weekday_effect_detected_for_sleep():
    df = frame()
    eff = patterns.weekday_effects(df, ["sleep_h", "steps"])
    sleep = next(e for e in eff if e["metric"] == "sleep_h")
    days = {d["day"] for d in sleep["significant_days"]}
    assert {"Sat", "Sun"} <= days
    assert all(e["metric"] != "steps" for e in eff)


def test_illness_signature_flags_planted_episode_not_baseline():
    df = frame()
    assert anomalies.illness_status(df.iloc[:-10])["status"] == "normal"
    assert anomalies.illness_status(df)["status"] in ("watch", "alert")


def test_robust_z_excludes_current_day():
    s = pd.Series([50.0] * 30 + [80.0], index=pd.date_range("2026-01-01", periods=31))
    z = baselines.robust_z(s)
    assert z.iloc[-1] > 5  # not damped by including itself


def test_acwr_matches_hand_computation():
    x = pd.Series([10.0] * 60)
    r = load.acwr(x)
    assert r["acwr"].iloc[-1] == pytest.approx(1.0, abs=1e-6)
    x2 = pd.Series([10.0] * 53 + [30.0] * 7)
    a = load.acwr(x2).iloc[-1]
    # recompute independently
    acute = x2.ewm(alpha=0.25, adjust=False).mean().iloc[-1]
    chronic = x2.ewm(alpha=2 / 29, adjust=False).mean().iloc[-1]
    assert a["acwr"] == pytest.approx(acute / chronic)
    assert a["acwr"] > 1.3


def test_hrv_status_below_after_drop():
    df = frame(planted=False)
    df.iloc[-7:, df.columns.get_loc("hrv_overnight_avg")] -= 15
    assert hrv.hrv_status(df)["status"] == "below"


def test_generate_insights_end_to_end(conn):
    out = insights.generate(conn)
    assert out["meta"]["status"] == "ok"
    kinds = {i["kind"] for i in out["insights"]}
    assert {"lag_correlation", "weekday", "change_point"} <= kinds
    for i in out["insights"]:
        assert i["text"] and i["severity"] in {"info", "positive", "watch", "alert"}


def test_insufficient_data_is_reported_not_guessed(tmp_path):
    c = db.connect(tmp_path / "e.db")
    out = insights.generate(c)
    assert out["insights"] == [] and out["meta"]["status"] == "insufficient"
    assert rules.recommendations(c)["readiness"]["state"] == "unknown"


def test_readiness_goes_red_with_illness_signature(conn):
    r = rules.recommendations(conn)["readiness"]
    assert r["state"] in ("amber", "red")  # synthetic data ends with a planted illness episode
    assert any(f["points"] < 0 for f in r["factors"])


def test_trivial_pairs_excluded_before_fdr():
    df = frame()
    res, n = patterns.lagged_relationships(df, ["sleep_h"], ["sleep_score", "hrv_overnight_avg"],
                                           skip=insights.TRIVIAL)
    assert all(r.outcome != "sleep_score" for r in res)
    grid = patterns.lag_grid(df, ["sleep_h"], ["sleep_score", "hrv_overnight_avg"], skip=insights.TRIVIAL)
    assert all(g["outcome"] != "sleep_score" for g in grid)
