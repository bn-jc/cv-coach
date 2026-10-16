"""SQLite storage. Users are stored under a pseudonymous key, never the phone number."""
import hashlib
import hmac
import json
import os
import sqlite3
import time

DB_PATH = os.getenv("DB_PATH", "state.db")
_SALT = os.getenv("USER_KEY_SALT", "dev-salt-change-me").encode()


def user_key(phone_or_id):
    """HMAC of the WhatsApp id, so the database never holds phone numbers."""
    return hmac.new(_SALT, str(phone_or_id).encode(), hashlib.sha256).hexdigest()[:32]


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        user_key TEXT PRIMARY KEY,
        state TEXT NOT NULL,
        updated_at REAL NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY,
        user_key TEXT,
        event TEXT NOT NULL,
        ts REAL NOT NULL)""")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    if "channel" not in cols:  # databases created before the web chat
        conn.execute("ALTER TABLE events ADD COLUMN channel TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS events_ts ON events(ts)")
    conn.execute("""CREATE TABLE IF NOT EXISTS seen_messages (
        msg_id TEXT PRIMARY KEY,
        ts REAL NOT NULL)""")
    return conn


def load_state(conn, key):
    row = conn.execute("SELECT state FROM users WHERE user_key=?", (key,)).fetchone()
    return json.loads(row["state"]) if row else {}


def save_state(conn, key, state):
    conn.execute(
        "INSERT INTO users(user_key, state, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(user_key) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
        (key, json.dumps(state, ensure_ascii=False), time.time()))
    conn.commit()


def delete_user(conn, key):
    """Delete the user's record. Their usage events stay only as anonymous
    counts: the link to the user is removed."""
    conn.execute("DELETE FROM users WHERE user_key=?", (key,))
    conn.execute("UPDATE events SET user_key=NULL WHERE user_key=?", (key,))
    conn.commit()


def log_event(conn, key, event, ts=None, channel=None):
    """channel: 'whatsapp', 'web' or 'test' (the /chat endpoint)."""
    conn.execute("INSERT INTO events(user_key, event, ts, channel) VALUES(?,?,?,?)",
                 (key, event, ts or time.time(), channel))
    conn.commit()


# Dates are counted in Maputo time (UTC+2, no daylight saving).
_DAY = "date(ts, 'unixepoch', '+2 hours')"


def stats(conn, days=30):
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    now = time.time()
    totals = {r["event"]: r["n"] for r in conn.execute(
        "SELECT event, COUNT(*) AS n FROM events GROUP BY event")}
    daily = [dict(r) for r in conn.execute(f"""
        SELECT {_DAY} AS date,
               COUNT(DISTINCT user_key) AS active_users,
               SUM(event='cv_completed') AS cv_completed,
               SUM(event='pdf_sent') AS pdf_sent,
               SUM(event='gap_report') AS gap_report
        FROM events WHERE ts >= ? GROUP BY date ORDER BY date""", (now - days * 86400,))]
    by_channel = {}
    for r in conn.execute("""
            SELECT COALESCE(channel, 'unknown') AS ch, COUNT(DISTINCT user_key) AS users,
                   SUM(event='message') AS messages,
                   SUM(event='cv_completed') AS cv_completed,
                   SUM(event='pdf_sent') AS pdf_sent,
                   SUM(event='gap_report') AS gap_report
            FROM events GROUP BY ch"""):
        by_channel[r["ch"]] = {k: r[k] for k in r.keys() if k != "ch"}
    return {
        "users_total": one("SELECT COUNT(DISTINCT user_key) FROM events"),
        "users_active_7d": one("SELECT COUNT(DISTINCT user_key) FROM events WHERE ts >= ?",
                               now - 7 * 86400),
        # Returning = active on at least two different days.
        "returning_users": one(f"""SELECT COUNT(*) FROM (SELECT user_key FROM events
            WHERE user_key IS NOT NULL GROUP BY user_key
            HAVING COUNT(DISTINCT {_DAY}) >= 2)"""),
        "users_with_cv": one("SELECT COUNT(DISTINCT user_key) FROM events WHERE event='cv_completed'"),
        "totals": totals,
        "first_event": one("SELECT datetime(MIN(ts), 'unixepoch', '+2 hours') FROM events"),
        "last_event": one("SELECT datetime(MAX(ts), 'unixepoch', '+2 hours') FROM events"),
        "daily": daily,
        "by_channel": by_channel,
        # Which CV layout people pick (event names look like 'layout_moderno').
        "layouts": {k[len("layout_"):]: v for k, v in totals.items() if k.startswith("layout_")},
    }


def first_time_seen(conn, msg_id):
    """True the first time a WhatsApp message id arrives (Meta retries webhooks)."""
    cur = conn.execute("INSERT OR IGNORE INTO seen_messages(msg_id, ts) VALUES(?,?)",
                       (msg_id, time.time()))
    conn.execute("DELETE FROM seen_messages WHERE ts < ?", (time.time() - 86400,))
    conn.commit()
    return cur.rowcount == 1
