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


def test_load_ratios_suppressed_when_training_is_sparse():
    """One ride after weeks of nothing must not produce an ACWR / '+600% ramp' alert."""
    from app.analytics import load as L
    idx = pd.date_range("2026-10-01", periods=60, freq="D")
    df = pd.DataFrame({"load": 0.0, "n_activities": 0.0, "active_min": 0.0, "hard_min": 0.0,
                       "easy_min": 0.0, "mod_min": 0.0, "run_km": 0.0}, index=idx)
    df.loc[idx[-4], ["load", "n_activities", "active_min"]] = [90.0, 1.0, 97.0]
    assert L.load_status(df) is None
    assert L.weekly_summary(df)["load_ramp_pct"].isna().all()


def test_all_null_columns_do_not_crash_the_pipeline(tmp_path):
    """Real exports leave whole columns empty (no Garmin load, no SpO2). SQLite yields object dtype for them."""
    from app.api.routes import patterns_view  # noqa: F401  (import check only)
    c = db.connect(tmp_path / "n.db")
    for i, d in enumerate(pd.date_range("2026-10-01", periods=50)):
        db.upsert_daily(c, d.strftime("%Y-%m-%d"), {"rhr": 55 + (i % 5), "hrv_overnight_avg": 50 + (i % 7),
                                                    "sleep_total_s": 24000 + 100 * (i % 9), "steps": 6000 + 50 * i})
        if i % 4 == 0:  # activities with NO load value and no max_hr
            db.upsert_activity(c, f"a{i}", {"start": d.strftime("%Y-%m-%dT08:00:00"), "type": "walking",
                                            "duration_s": 2400.0, "avg_hr": 118.0})
    c.commit()
    df = data.load_frame(c)
    assert df["spo2_avg"].dtype == float and df["load"].dtype == float
    out = insights.generate(c)                       # must not raise
    assert out["meta"]["status"] == "ok"
    assert rules.recommendations(c)["readiness"]["state"] in ("green", "amber", "red")
    assert patterns.lag_grid(df, ["load", "steps"], ["hrv_overnight_avg", "rhr"]) is not None


def test_mirrored_pairs_deduped_and_coupled_links_flagged():
    rng = np.random.default_rng(1)
    idx = pd.date_range("2026-10-01", periods=90)
    sleep = 7 + rng.normal(0, 1, 90)
    df = pd.DataFrame({"sleep_h": sleep, "stress_avg": 35 - 3 * (sleep - 7) + rng.normal(0, 1, 90),
                       "rhr": 55 + rng.normal(0, 1, 90)}, index=idx)
    out, _ = insights.lag_insights(df)
    pair = [i for i in out if {i.evidence["driver"], i.evidence["outcome"]} == {"sleep_h", "stress_avg"} and i.evidence["lag"] == 0]
    assert len(pair) == 1                                   # not one per direction
    assert any("Partly built in" in c for c in pair[0].caveats)


def test_partial_import_day_and_in_progress_today(tmp_path):
    from datetime import date as D
    from app.ingest import normalize as N
    assert N.is_partial_day({"durationInMilliseconds": 69_060_000}) and not N.is_partial_day({"durationInMilliseconds": 86_400_000})
    c = db.connect(tmp_path / "p.db")
    today = D.today()
    for i in range(20):
        d = (pd.Timestamp(today) - pd.Timedelta(days=19 - i)).strftime("%Y-%m-%d")
        db.upsert_daily(c, d, {"steps": 9000, "rhr": 55, "hrv_overnight_avg": 50, "sleep_total_s": 25000})
    last = pd.Timestamp(today).strftime("%Y-%m-%d")
    db.upsert_daily(c, last, {"steps": 1200})            # in-progress today
    df = data.load_frame(c)
    assert pd.isna(df["steps"].iloc[-1]) and df["steps"].iloc[-2] == 9000 and df["rhr"].iloc[-1] == 55
    db.clear_daily(c, last, ["steps"])
    assert c.execute("SELECT steps FROM daily WHERE date=?", (last,)).fetchone()[0] is None


def test_intensity_split_hidden_for_sparse_training():
    from app.analytics import load as L
    idx = pd.date_range("2026-10-01", periods=40, freq="D")
    df = pd.DataFrame({"n_activities": 0.0, "easy_min": 0.0, "mod_min": 0.0, "hard_min": 0.0}, index=idx)
    df.loc[idx[-3:], ["n_activities", "easy_min"]] = [1.0, 90.0]     # 270 easy minutes, but only 3 active days
    assert L.intensity_distribution(df) is None
    df.loc[idx[-10:], ["n_activities", "easy_min"]] = [1.0, 40.0]    # regular training -> shown
    assert L.intensity_distribution(df)["easy_pct"] == 100.0
