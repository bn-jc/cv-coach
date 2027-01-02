"""SQLite storage. Users are stored under a pseudonymous key, never the phone number."""
import glob
import hashlib
import hmac
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone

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
    # One row per LLM call. No user key: only totals are needed.
    conn.execute("""CREATE TABLE IF NOT EXISTS llm_usage (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        kind TEXT NOT NULL,
        model TEXT,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL,
        error TEXT,
        ms INTEGER,
        channel TEXT)""")
    # Manual M-Pesa / e-Mola payments (payments.py). The code is the one from the
    # payer's SMS, so the owner can match it on their phone.
    conn.execute("""CREATE TABLE IF NOT EXISTS payments (
        ref TEXT PRIMARY KEY,
        user_key TEXT,
        amount INTEGER NOT NULL,
        code TEXT NOT NULL,
        status TEXT NOT NULL,
        channel TEXT,
        created REAL NOT NULL,
        updated REAL NOT NULL)""")
    pay_cols = {r["name"] for r in conn.execute("PRAGMA table_info(payments)")}
    if "plan" not in pay_cols:  # databases created before Smart mode
        conn.execute("ALTER TABLE payments ADD COLUMN plan TEXT NOT NULL DEFAULT 'package'")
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
    conn.execute("UPDATE payments SET user_key=NULL WHERE user_key=?", (key,))   # keep the books
    conn.commit()


def log_event(conn, key, event, ts=None, channel=None):
    """channel: 'whatsapp', 'web' or 'test' (the /chat endpoint)."""
    conn.execute("INSERT INTO events(user_key, event, ts, channel) VALUES(?,?,?,?)",
                 (key, event, ts or time.time(), channel))
    conn.commit()


def log_usage(conn, records, channel=None, ts=None):
    """Store llm.track_usage() records."""
    now = ts or time.time()
    conn.executemany(
        "INSERT INTO llm_usage(ts, kind, model, input_tokens, output_tokens, cost_usd, error, ms, channel) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        [(now, r["kind"], r.get("model"), r.get("input_tokens", 0), r.get("output_tokens", 0),
          r.get("cost_usd"), r.get("error"), r.get("ms"), channel) for r in records])
    conn.commit()


# ---------- payments ----------

PAYMENT_STATUSES = ("pending", "confirmed", "rejected", "test")


def submit_payment(conn, ref, key, amount, code, channel=None, plan="package"):
    """A student sent a transaction code. A new code for the same reference
    (after a rejection) replaces the old one and is pending again."""
    now = time.time()
    conn.execute(
        "INSERT INTO payments(ref, user_key, amount, code, status, channel, created, updated, plan) "
        "VALUES(?,?,?,?,'pending',?,?,?,?) "
        "ON CONFLICT(ref) DO UPDATE SET code=excluded.code, status='pending', updated=excluded.updated",
        (ref, key, amount, code, channel, now, now, plan))
    conn.commit()


def payment_status(conn, ref):
    row = conn.execute("SELECT status FROM payments WHERE ref=?", (ref,)).fetchone()
    return row["status"] if row else None


def set_payment_status(conn, ref, status):
    """confirmed / rejected by the owner; 'test' unlocks without counting as revenue."""
    if status not in PAYMENT_STATUSES:
        raise ValueError(status)
    cur = conn.execute("UPDATE payments SET status=?, updated=? WHERE ref=?", (status, time.time(), ref))
    conn.commit()
    return cur.rowcount == 1


def list_payments(conn, status=None, limit=200):
    sql = "SELECT ref, amount, code, status, channel, created, updated, plan FROM payments"
    args = ()
    if status:
        sql, args = sql + " WHERE status=?", (status,)
    rows = conn.execute(sql + " ORDER BY created DESC LIMIT ?", args + (limit,))
    return [dict(r) for r in rows]


def _payment_stats(conn):
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM payments GROUP BY status")}
    revenue = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status='confirmed'").fetchone()[0]
    smart = conn.execute(
        "SELECT COUNT(*) FROM payments WHERE status='confirmed' AND plan='smart'").fetchone()[0]
    return {"pending": counts.get("pending", 0), "confirmed": counts.get("confirmed", 0),
            "rejected": counts.get("rejected", 0), "revenue_mt": revenue, "smart_confirmed": smart}


# ---------- housekeeping ----------

def purge_inactive(conn, days, now=None):
    """Delete users with no activity for `days` days, the same way as
    'apagar os meus dados'. Returns how many were deleted."""
    if days <= 0:
        return 0
    cutoff = (now or time.time()) - days * 86400
    keys = [r["user_key"] for r in conn.execute("SELECT user_key FROM users WHERE updated_at < ?", (cutoff,))]
    for key in keys:
        delete_user(conn, key)
        log_event(conn, None, "data_expired")
    return len(keys)


MAPUTO = timezone(timedelta(hours=2))


def backup(conn, directory, keep=7, now=None):
    """Write today's copy of the database (once per Maputo day) and keep the
    newest `keep` copies. Returns the new file's path, or None."""
    if keep <= 0:
        return None
    os.makedirs(directory, exist_ok=True)
    day = datetime.fromtimestamp(now or time.time(), MAPUTO).strftime("%Y-%m-%d")
    path = os.path.join(directory, f"state-{day}.db")
    created = None
    if not os.path.exists(path):
        tmp = path + ".tmp"
        dest = sqlite3.connect(tmp)
        try:
            conn.backup(dest)
        finally:
            dest.close()
        os.replace(tmp, path)  # never leave a half-written backup behind
        created = path
    for old in sorted(glob.glob(os.path.join(directory, "state-*.db")))[:-keep]:
        os.remove(old)
    return created


# Dates are counted in Maputo time (UTC+2, no daylight saving).
_DAY = "date(ts, 'unixepoch', '+2 hours')"


def _llm_stats(conn, days, now, cvs_completed, gap_reports):
    one = lambda sql, *a: conn.execute(sql, a).fetchone()  # noqa: E731
    t = one("""SELECT COUNT(*) AS calls, SUM(error IS NOT NULL) AS errors,
                      COALESCE(SUM(input_tokens), 0) AS input_tokens,
                      COALESCE(SUM(output_tokens), 0) AS output_tokens,
                      COALESCE(SUM(cost_usd), 0) AS cost_usd, AVG(ms) AS avg_ms
               FROM llm_usage""")
    by_kind = {r["kind"]: {"calls": r["calls"], "errors": r["errors"],
                           "avg_input_tokens": round(r["avg_in"] or 0),
                           "avg_output_tokens": round(r["avg_out"] or 0),
                           "avg_seconds": round((r["avg_ms"] or 0) / 1000, 1),
                           "cost_usd": round(r["cost"] or 0, 4)}
               for r in conn.execute("""
                   SELECT kind, COUNT(*) AS calls, SUM(error IS NOT NULL) AS errors,
                          AVG(input_tokens) AS avg_in, AVG(output_tokens) AS avg_out,
                          AVG(ms) AS avg_ms, SUM(cost_usd) AS cost
                   FROM llm_usage GROUP BY kind ORDER BY kind""")}
    by_model = {r["model"]: r["calls"] for r in conn.execute(
        "SELECT COALESCE(model, 'unknown') AS model, COUNT(*) AS calls FROM llm_usage GROUP BY model")}
    daily = [{"date": r["date"], "calls": r["calls"], "errors": r["errors"],
              "tokens": r["tokens"], "cost_usd": round(r["cost"] or 0, 4)}
             for r in conn.execute(f"""
                 SELECT {_DAY} AS date, COUNT(*) AS calls, SUM(error IS NOT NULL) AS errors,
                        SUM(input_tokens + output_tokens) AS tokens, SUM(cost_usd) AS cost
                 FROM llm_usage WHERE ts >= ? GROUP BY date ORDER BY date""", (now - days * 86400,))]
    cost = t["cost_usd"]
    return {
        "calls": t["calls"], "errors": t["errors"] or 0,
        "input_tokens": t["input_tokens"], "output_tokens": t["output_tokens"],
        "estimated_cost_usd": round(cost, 4),
        "avg_seconds_per_call": round((t["avg_ms"] or 0) / 1000, 1),
        # Rough unit costs: all LLM spend divided by CVs (or gap reports) produced.
        "cost_per_cv_usd": round(cost / cvs_completed, 4) if cvs_completed else None,
        "cost_per_gap_report_usd": round(cost / gap_reports, 4) if gap_reports else None,
        "by_kind": by_kind, "by_model": by_model, "daily": daily,
    }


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
               SUM(event='docx_sent') AS docx_sent,
               SUM(event='gap_report') AS gap_report
        FROM events WHERE ts >= ? GROUP BY date ORDER BY date""", (now - days * 86400,))]
    by_channel = {}
    for r in conn.execute("""
            SELECT COALESCE(channel, 'unknown') AS ch, COUNT(DISTINCT user_key) AS users,
                   SUM(event='message') AS messages,
                   SUM(event='cv_completed') AS cv_completed,
                   SUM(event='pdf_sent') AS pdf_sent,
                   SUM(event='docx_sent') AS docx_sent,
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
        # Who builds CVs: 'student' (students and recent graduates) or 'worker'.
        "profiles": {k[len("profile_"):]: v for k, v in totals.items() if k.startswith("profile_")},
        "llm": _llm_stats(conn, days, now, totals.get("cv_completed", 0), totals.get("gap_report", 0)),
        "errors": {"llm": totals.get("llm_error", 0), "server": totals.get("server_error", 0)},
        "data_expired": totals.get("data_expired", 0),
        "payments": _payment_stats(conn),
    }


def first_time_seen(conn, msg_id):
    """True the first time a WhatsApp message id arrives (Meta retries webhooks)."""
    cur = conn.execute("INSERT OR IGNORE INTO seen_messages(msg_id, ts) VALUES(?,?)",
                       (msg_id, time.time()))
    conn.execute("DELETE FROM seen_messages WHERE ts < ?", (time.time() - 86400,))
    conn.commit()
    return cur.rowcount == 1
