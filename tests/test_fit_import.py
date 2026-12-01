"""FIT workout conversion: pure functions (no FIT binaries needed) + dedupe against JSON auto-detected rows."""
from datetime import datetime, timedelta, timezone

from app import db
from app.ingest import fit_import as F

UTC = timezone.utc
OFFSET = timedelta(hours=5, minutes=30)


def sess(**kw):
    base = {"start_time": datetime(2026, 11, 17, 13, 57, 36, tzinfo=UTC), "total_timer_time": 645.158, "total_distance": 1500.0,
            "sport": "running", "sub_sport": "treadmill", "avg_heart_rate": 162, "max_heart_rate": 191, "total_calories": 170,
            "total_training_effect": 2.6, "total_anaerobic_training_effect": 2.2, "training_load_peak": 91.98, "sport_profile_name": "Treadmill"}
    base.update(kw)
    return base


def test_activity_type_naming():
    assert F.activity_type("training", "strength_training") == ("strength_training", None)
    assert F.activity_type("training", "130") == ("training", None)          # numeric sub-sport is not a name
    assert F.activity_type("rock_climbing", "bouldering") == ("rock_climbing", "bouldering")
    assert F.activity_type("running", "treadmill") == ("running", "treadmill")
    assert F.activity_type("walking", "generic") == ("walking", None)
    assert F.activity_type(None, None) == ("unknown", None)


def test_session_row_conversion():
    aid, row = F.session_to_row(sess(), OFFSET, [62.0, 48.0, 159.0, 67.0, 309.0], "abc", 0)
    assert aid == "fit-abc-0"
    assert row["start"] == "2026-11-17T19:27:36"                 # UTC + 5:30 -> local clock
    assert (row["type"], row["name"]) == ("running", "Treadmill")
    assert row["load"] == 91.98 and row["te_aerobic"] == 2.6 and row["te_anaerobic"] == 2.2
    assert row["avg_hr"] == 162 and row["source"] == "garmin_fit"
    assert row["hr_zones_s"] == "[62.0, 48.0, 159.0, 67.0, 309.0]"


def test_artifacts_and_bad_values_are_dropped():
    assert F.session_to_row(sess(total_timer_time=3.4), OFFSET, None, "x", 0) is None       # 3-second "session"
    assert F.session_to_row(sess(start_time=None), OFFSET, None, "x", 0) is None
    _, row = F.session_to_row(sess(avg_heart_rate=0, max_heart_rate=300, training_load_peak=0.0, total_distance=0.0), None, None, "x", 1)
    assert row["avg_hr"] is None and row["max_hr"] is None      # implausible HR -> NULL, not stored as a real value
    assert row["load"] is None and row["distance_m"] is None and row["hr_zones_s"] is None


def test_json_autodetected_replaced_only_when_a_fit_workout_matches(tmp_path):
    c = db.connect(tmp_path / "f.db")
    db.upsert_activity(c, "fit-a-0", {"start": "2026-11-26T01:04:17", "type": "training", "source": "garmin_fit"})
    db.upsert_activity(c, "auto-1", {"start": "2026-11-26T01:04:30", "type": "type_151", "source": "garmin_export_autodetect"})   # same workout
    db.upsert_activity(c, "auto-2", {"start": "2026-11-20T09:00:00", "type": "type_9", "source": "garmin_export_autodetect"})     # no FIT twin
    assert F._drop_replaced_by_fit(c) == 1
    ids = {r[0] for r in c.execute("SELECT id FROM activities")}
    assert ids == {"fit-a-0", "auto-2"}
