import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_payloads(
  source TEXT, endpoint TEXT, date TEXT, json TEXT,
  PRIMARY KEY(source, endpoint, date)
);
CREATE TABLE IF NOT EXISTS daily(
  date TEXT PRIMARY KEY,
  steps REAL, calories_total REAL, calories_active REAL,
  rhr REAL, hrv_overnight_avg REAL, hrv_status TEXT,
  sleep_score REAL, sleep_total_s REAL, deep_s REAL, light_s REAL, rem_s REAL, awake_s REAL,
  sleep_start TEXT, sleep_end TEXT,
  stress_avg REAL, body_battery_high REAL, body_battery_low REAL,
  body_battery_charged REAL, body_battery_drained REAL,
  spo2_avg REAL, spo2_min REAL, resp_avg REAL, skin_temp_dev REAL,
  vo2max REAL, training_readiness REAL, training_status TEXT, acute_load REAL,
  intensity_min_mod REAL, intensity_min_vig REAL
);
CREATE TABLE IF NOT EXISTS activities(
  id TEXT PRIMARY KEY, start TEXT, type TEXT, name TEXT,
  duration_s REAL, distance_m REAL, avg_hr REAL, max_hr REAL,
  hr_zones_s TEXT, te_aerobic REAL, te_anaerobic REAL, load REAL,
  calories REAL, source TEXT
);
CREATE INDEX IF NOT EXISTS idx_act_start ON activities(start);
CREATE TABLE IF NOT EXISTS journal(
  date TEXT PRIMARY KEY, weight_kg REAL, body_fat REAL, soreness INTEGER, mood INTEGER,
  illness INTEGER, alcohol INTEGER, caffeine INTEGER, rpe INTEGER, notes TEXT
);
CREATE TABLE IF NOT EXISTS profile(
  id INTEGER PRIMARY KEY CHECK (id = 1), json TEXT
);
CREATE TABLE IF NOT EXISTS chat_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, title TEXT
);
CREATE TABLE IF NOT EXISTS chat_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, role TEXT, content TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS llm_usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, purpose TEXT, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, cost_usd REAL
);
CREATE TABLE IF NOT EXISTS llm_reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, week TEXT, digest_hash TEXT, model TEXT, text TEXT, cost_usd REAL
);
CREATE TABLE IF NOT EXISTS dismissed_insights(id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sync_state(
  key TEXT PRIMARY KEY, value TEXT
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or settings.db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Tiny additive migrations for databases created by earlier versions."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    if "cost_usd" not in cols:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN cost_usd REAL")


@contextmanager
def session(path: Path | None = None):
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


DAILY_COLS = [
    "steps", "calories_total", "calories_active", "rhr", "hrv_overnight_avg", "hrv_status",
    "sleep_score", "sleep_total_s", "deep_s", "light_s", "rem_s", "awake_s", "sleep_start",
    "sleep_end", "stress_avg", "body_battery_high", "body_battery_low", "body_battery_charged",
    "body_battery_drained", "spo2_avg", "spo2_min", "resp_avg", "skin_temp_dev", "vo2max",
    "training_readiness", "training_status", "acute_load", "intensity_min_mod", "intensity_min_vig",
]


def upsert_daily(conn: sqlite3.Connection, date: str, values: dict) -> None:
    """Upsert only non-None values so a partial source never erases data from another."""
    vals = {k: v for k, v in values.items() if k in DAILY_COLS and v is not None}
    conn.execute("INSERT OR IGNORE INTO daily(date) VALUES (?)", (date,))
    if vals:
        sets = ", ".join(f"{k}=?" for k in vals)
        conn.execute(f"UPDATE daily SET {sets} WHERE date=?", [*vals.values(), date])


ACT_COLS = ["start", "type", "name", "duration_s", "distance_m", "avg_hr", "max_hr", "hr_zones_s",
            "te_aerobic", "te_anaerobic", "load", "calories", "source"]


def upsert_activity(conn: sqlite3.Connection, act_id: str, values: dict) -> None:
    vals = {k: v for k, v in values.items() if k in ACT_COLS and v is not None}
    conn.execute("INSERT OR IGNORE INTO activities(id) VALUES (?)", (str(act_id),))
    if vals:
        sets = ", ".join(f"{k}=?" for k in vals)
        conn.execute(f"UPDATE activities SET {sets} WHERE id=?", [*vals.values(), str(act_id)])


def clear_daily(conn: sqlite3.Connection, date: str, cols) -> None:
    """Explicitly NULL columns (upsert_daily never overwrites with None)."""
    cols = [c for c in cols if c in DAILY_COLS]
    if cols:
        conn.execute(f"UPDATE daily SET {', '.join(c + '=NULL' for c in cols)} WHERE date=?", (date,))


def mark_demo(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT OR REPLACE INTO sync_state VALUES ('demo', '1')")


def clear_demo(conn: sqlite3.Connection) -> bool:
    """If the database holds synthetic demo data, remove it (and everything derived from it) so a real import or sync
    starts clean. Real data would otherwise blend with the fake history. Returns True if anything was removed."""
    flagged = conn.execute("SELECT 1 FROM sync_state WHERE key='demo'").fetchone()
    synthetic = conn.execute("SELECT 1 FROM activities WHERE source='synthetic' LIMIT 1").fetchone()
    if not (flagged or synthetic):
        return False
    for t in ("daily", "activities", "journal", "raw_payloads", "dismissed_insights", "llm_reviews"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM sync_state WHERE key IN ('demo', 'last_synced', 'last_sync_errors')")
    conn.commit()
    return True
