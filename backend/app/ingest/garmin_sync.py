"""Live pull via the unofficial `garminconnect` library (logs in as you; may break when Garmin changes things).

CLI:
  uv run python -m app.ingest.garmin_sync login        # one-time interactive login (handles MFA), stores tokens
  uv run python -m app.ingest.garmin_sync sync [days]  # incremental sync (default: since last sync, else 90 days)
"""
from __future__ import annotations

import getpass
import json
import random
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from .. import db
from . import normalize as N

TOKEN_DIR = Path.home() / ".garminconnect"
OVERLAP_DAYS = 3  # re-pull recent days: Garmin finalises sleep/HRV after the fact


TOKEN_FILE = "garmin_tokens.json"


class AuthRequired(Exception):
    pass


def has_tokens() -> bool:
    """True only if a token file really exists (the folder alone proves nothing: it is created before login)."""
    return (TOKEN_DIR / TOKEN_FILE).is_file()


def interactive_login() -> None:
    from garminconnect import Garmin

    email = input("Garmin email: ").strip()
    pw = getpass.getpass("Garmin password (not stored): ")
    g = Garmin(email=email, password=pw, prompt_mfa=lambda: input("MFA code: ").strip())
    TOKEN_DIR.mkdir(mode=0o700, exist_ok=True)
    g.login(str(TOKEN_DIR))
    # the library swallows token-save errors, so verify instead of assuming
    if has_tokens():
        print(f"Logged in. Tokens saved in {TOKEN_DIR} (treat like a password). You can now use Refresh data in the app.")
    else:
        print("Login succeeded but the token file was NOT saved, so the app can't reuse it. "
              f"Check permissions on {TOKEN_DIR} and try again.")
        sys.exit(1)


def get_client():
    from garminconnect import Garmin

    if not has_tokens():
        raise AuthRequired("Not logged in. Run: uv run python -m app.ingest.garmin_sync login")
    g = Garmin()
    try:
        g.login(str(TOKEN_DIR))
    except Exception as e:  # library raises several auth/connection error types
        raise AuthRequired(f"Stored Garmin login failed ({type(e).__name__}). Run the login command again.") from e
    return g


def _pause():
    time.sleep(random.uniform(0.35, 0.9))


def _try(errors: list, name: str, day: str, fn, *a):
    try:
        res = fn(*a)
        _pause()
        return res
    except Exception as e:  # one broken endpoint must not kill the sync
        errors.append(f"{name} {day}: {type(e).__name__}: {str(e)[:120]}")
        return None


def sync(conn: sqlite3.Connection, days: int | None = None, progress=print) -> dict:
    g = get_client()
    db.clear_demo(conn)          # never blend a real sync into synthetic demo data
    last = conn.execute("SELECT value FROM sync_state WHERE key='last_synced'").fetchone()
    today = date.today()
    if days:
        start = today - timedelta(days=days)
    elif last:
        start = date.fromisoformat(last["value"]) - timedelta(days=OVERLAP_DAYS)
    else:
        start = today - timedelta(days=90)
    errors: list[str] = []
    n_days = 0
    d = start
    while d <= today:
        ds = d.isoformat()
        for name, fn in (("stats", g.get_stats), ("sleep", g.get_sleep_data), ("hrv", g.get_hrv_data),
                         ("readiness", g.get_training_readiness), ("max_metrics", g.get_max_metrics)):
            payload = _try(errors, name, ds, fn, ds)
            if payload is None:
                continue
            conn.execute("INSERT OR REPLACE INTO raw_payloads VALUES ('garmin_connect', ?, ?, ?)",
                         (name, ds, json.dumps(payload)))
            conv = {"stats": N.stats_to_daily, "sleep": N.sleep_to_daily, "hrv": N.hrv_to_daily,
                    "readiness": N.readiness_to_daily, "max_metrics": N.max_metrics_to_daily}[name]
            vals = conv(payload)
            db.upsert_daily(conn, ds, vals)
        conn.commit()
        n_days += 1
        progress(f"Syncing {ds} ({n_days}/{(today - start).days + 1})")
        d += timedelta(days=1)
    acts = _try(errors, "activities", f"{start}..{today}", g.get_activities_by_date, start.isoformat(), today.isoformat()) or []
    for a in acts:
        aid, vals = N.activity_from_connect(a)
        db.upsert_activity(conn, aid, vals)
    # 5 per-day endpoints + activities. If at least half the calls failed (expired auth, Garmin change,
    # rate limit) don't advance the marker, otherwise the next refresh would skip the days we never got.
    failed = len(errors) >= max(1, (n_days * 5 + 1) // 2)
    if not failed:
        conn.execute("INSERT OR REPLACE INTO sync_state VALUES ('last_synced', ?)", (today.isoformat(),))
    conn.execute("INSERT OR REPLACE INTO sync_state VALUES ('last_sync_errors', ?)", (json.dumps(errors[-20:]),))
    conn.commit()
    return {"days": n_days, "activities": len(acts), "errors": len(errors), "sample_errors": errors[:5],
            "failed": failed}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "login":
        interactive_login()
    elif cmd == "sync":
        with db.session() as c:
            print(sync(c, int(sys.argv[2]) if len(sys.argv) > 2 else None))
    else:
        print(__doc__)
