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
    conn.execute("DELETE FROM users WHERE user_key=?", (key,))
    conn.commit()


def first_time_seen(conn, msg_id):
    """True the first time a WhatsApp message id arrives (Meta retries webhooks)."""
    cur = conn.execute("INSERT OR IGNORE INTO seen_messages(msg_id, ts) VALUES(?,?)",
                       (msg_id, time.time()))
    conn.execute("DELETE FROM seen_messages WHERE ts < ?", (time.time() - 86400,))
    conn.commit()
    return cur.rowcount == 1
