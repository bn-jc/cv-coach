"""Lena, the CV coach (repo: cv-coach): WhatsApp Cloud API webhook, website chat (web.py), /chat for local testing."""
import hashlib
import hmac
import logging
import os
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Production (docker-compose.yml sets REQUIRE_SECRETS=1) must not fall back to
# the development defaults: a missing salt or session secret would silently
# use throwaway values. Checked here, before db/web read them.
REQUIRED_SECRETS = ("ANTHROPIC_API_KEY", "WEB_SESSION_SECRET", "USER_KEY_SALT")


def missing_secrets(env=os.environ):
    if env.get("REQUIRE_SECRETS") != "1":
        return []
    return [name for name in REQUIRED_SECRETS if not env.get(name, "").strip()]


if missing_secrets():
    raise SystemExit("Lena cannot start: set " + ", ".join(missing_secrets())
                     + " in the environment variables (Coolify: Environment Variables tab).")

import httpx  # noqa: E402
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import PlainTextResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import brand  # noqa: E402
import db  # noqa: E402
import flow  # noqa: E402
import llm  # noqa: E402
import payments  # noqa: E402
import web  # noqa: E402
import word  # noqa: E402

log = logging.getLogger("cv_coach")
logging.basicConfig(level=logging.INFO)
for noisy in ("weasyprint", "fontTools", "httpx"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

GRAPH = "https://graph.facebook.com/v21.0"
WA_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
WA_PHONE_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
ENABLE_CHAT = os.getenv("ENABLE_CHAT", "0") == "1"
STATS_TOKEN = os.getenv("STATS_TOKEN", "")
CHAT_OUT = Path("out")  # /chat only; gitignored
WA_MAX_CHARS = 4000  # WhatsApp text limit is 4096
# Interactive messages (Cloud API limits): body 1024 chars; up to 3 reply
# buttons with 20-char titles, or a list of up to 10 rows with 24-char titles.
WA_BODY_MAX = 1024
WA_BUTTON_MAX, WA_BUTTON_TITLE = 3, 20
WA_LIST_MAX, WA_ROW_TITLE = 10, 24
WA_LIST_BUTTON = "Ver opções"
WA_TAP = "Toque numa opção, ou escreva a resposta."
# Messages per WhatsApp number (each can cost an AI call). In memory, like the
# website's limits: they reset when the app restarts.
WA_RATE_PER_MIN = int(os.getenv("WA_RATE_PER_MIN", "20"))
WA_RATE_PER_DAY = int(os.getenv("WA_RATE_PER_DAY", "200"))
WA_SLOW_DOWN = "Recebi muitas mensagens seguidas. Espere um minuto e tente de novo."
WA_DAY_LIMIT = "Chegou ao limite de mensagens de hoje. Volte amanhã."

app = FastAPI(title=brand.NAME)
app.include_router(web.router)
app.mount("/static", StaticFiles(directory=web.STATIC), name="static")

SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                                "form-action 'self'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


def process(user_id, message, channel="whatsapp"):
    """Load state, run the flow, save or delete state.

    Returns (replies, deleted): the replies to send, and whether the user's
    data was just deleted.
    """
    maintain()
    key = db.user_key(user_id)
    conn = db.connect()
    try:
        db.log_event(conn, key, "message", channel=channel)
        state = _check_payment(conn, db.load_state(conn, key))
        with llm.track_usage() as usage:
            try:
                state, replies = flow.handle(state, message)
            except Exception:
                db.log_event(conn, None, "server_error", channel=channel)
                raise
            finally:
                db.log_usage(conn, usage, channel=channel)  # billed even if the step failed
        for r in replies:
            if r["type"] == "event":
                db.log_event(conn, key, r["name"], channel=channel)
            elif r["type"] == "payment":
                db.submit_payment(conn, r["ref"], key, r["amount"], r["code"], channel=channel,
                                  plan=r.get("plan", "package"))
        if state is None:
            db.delete_user(conn, key)
        else:
            db.save_state(conn, key, state)
        if channel == "web" and state is not None:   # the website's "O seu CV até agora"
            shown = flow.preview(state)
            if shown:
                replies = replies + [shown]
        if channel == "web":     # the Opções panel offers "Descarregar o meu CV" only when there is one
            replies = replies + [{"type": "status", **flow.status(state)}]
        return [r for r in replies if r["type"] not in ("event", "payment")], state is None
    finally:
        conn.close()


def status(user_id):
    """What the website's Menu panel needs, read-only: flow.status() of the saved state."""
    conn = db.connect()
    try:
        return flow.status(db.load_state(conn, db.user_key(user_id)))
    finally:
        conn.close()


def _check_payment(conn, state):
    """Unlock what the student paid for (package or Smart) once the owner confirmed it."""
    if state.get("pay_ref") and state.get("pay_status") == "pending":
        status = db.payment_status(conn, state["pay_ref"])
        if status in ("confirmed", "test"):
            smart = state.get("pay_plan") == "smart"
            state.update(paid=True, pay_status="confirmed", paid_notice="smart" if smart else True)
            if smart:
                state["smart"] = True
        elif status == "rejected":
            state["pay_status"] = "rejected"
    return state


# ---------- housekeeping ----------

RETENTION_DAYS = int(os.getenv("DATA_RETENTION_DAYS", "60"))  # 0 = keep forever
BACKUP_KEEP = int(os.getenv("BACKUP_KEEP", "7"))              # 0 = no backups
MAINTENANCE_EVERY = 3600
_maintenance_lock = threading.Lock()
_last_maintenance = 0.0


def backup_dir():
    return os.getenv("BACKUP_DIR") or os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "backups")


def maintain(force=False):
    """Delete inactive users and take the daily backup, at most once an hour.
    Runs from regular traffic and from /health (the container health check)."""
    global _last_maintenance
    now = time.time()
    if not force and now - _last_maintenance < MAINTENANCE_EVERY:
        return
    if not _maintenance_lock.acquire(blocking=False):
        return
    try:
        _last_maintenance = now
        conn = db.connect()
        try:
            purged = db.purge_inactive(conn, RETENTION_DAYS)
            if purged:
                log.info("deleted %d inactive users (older than %d days)", purged, RETENTION_DAYS)
            path = db.backup(conn, backup_dir(), keep=BACKUP_KEEP)
            if path:
                log.info("backup written: %s", path)
        finally:
            conn.close()
    except Exception:
        log.exception("maintenance failed")
    finally:
        _maintenance_lock.release()


# ---------- WhatsApp ----------

def _split(body, limit=WA_MAX_CHARS):
    parts = []
    while len(body) > limit:
        cut = body.rfind("\n", 0, limit)
        cut = cut if cut > 0 else limit
        parts.append(body[:cut])
        body = body[cut:].lstrip("\n")
    return parts + [body]


def _graph_post(path, **kwargs):
    """POST to the Graph API. Returns the JSON body, or None on any failure."""
    if not (WA_TOKEN and WA_PHONE_ID):
        log.error("WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID not set; cannot send")
        return None
    try:
        r = httpx.post(f"{GRAPH}/{WA_PHONE_ID}/{path}", timeout=30,
                       headers={"Authorization": f"Bearer {WA_TOKEN}"}, **kwargs)
    except httpx.HTTPError as e:
        log.error("WhatsApp %s failed: %s", path, e)
        return None
    if r.status_code >= 400:
        log.error("WhatsApp %s failed: %s %s", path, r.status_code, r.text[:300])
        return None
    return r.json()


def wa_send_text(to, body):
    for part in _split(body):
        _graph_post("messages", json={"messaging_product": "whatsapp", "to": to,
                                      "type": "text", "text": {"body": part}})


def wa_send_document(to, data, filename):
    mime = word.mime_for(filename)
    media = _graph_post("media",
                        data={"messaging_product": "whatsapp", "type": mime},
                        files={"file": (filename, data, mime)})
    if not media or "id" not in media:
        again = "*word*" if filename.endswith(".docx") else "*pdf*"
        wa_send_text(to, f"Não consegui enviar o ficheiro. Tente de novo com {again}.")
        return
    _graph_post("messages", json={"messaging_product": "whatsapp", "to": to, "type": "document",
                                  "document": {"id": media["id"], "filename": filename}})


def _fit(title, limit):
    return title if len(title) <= limit else title[:limit - 1].rstrip() + "…"


def wa_interactive(body, buttons):
    """The 'interactive' part of a message: reply buttons for up to three
    choices, a list for more. Each choice's id is what tapping it sends."""
    if len(buttons) <= WA_BUTTON_MAX:
        return {"type": "button", "body": {"text": body}, "action": {"buttons": [
            {"type": "reply", "reply": {"id": b["send"][:256],
                                        "title": _fit(b.get("wa") or b["label"], WA_BUTTON_TITLE)}}
            for b in buttons]}}
    rows = [{"id": b["send"][:200], "title": _fit(b.get("wa") or b["label"], WA_ROW_TITLE)}
            for b in buttons[:WA_LIST_MAX]]
    return {"type": "list", "body": {"text": body},
            "action": {"button": WA_LIST_BUTTON, "sections": [{"rows": rows}]}}


def wa_send_buttons(to, body, buttons):
    """Text with tap buttons. A body too long for an interactive message goes
    as plain text first, then the buttons under a short line."""
    long = len(body) > WA_BODY_MAX
    if long:
        wa_send_text(to, body)
    sent = _graph_post("messages", json={"messaging_product": "whatsapp", "to": to,
                                         "type": "interactive",
                                         "interactive": wa_interactive(WA_TAP if long else body, buttons)})
    if sent is None and not long:
        wa_send_text(to, body)   # the text still arrives; the student can type the answer


def send_replies(to, replies):
    for rep in replies:
        if rep["type"] == "text":
            if rep.get("buttons"):
                wa_send_buttons(to, rep["body"], rep["buttons"])
            else:
                wa_send_text(to, rep["body"])
        elif rep["type"] == "document":
            wa_send_document(to, rep["bytes"], rep["filename"])


def wa_message_text(m):
    """What the student said: typed text, or the id of the button or list row
    they tapped (the command that choice sends). None for other kinds."""
    kind = m.get("type")
    if kind == "text":
        return m.get("text", {}).get("body")
    if kind == "interactive":
        i = m.get("interactive", {})
        return (i.get("button_reply") or i.get("list_reply") or {}).get("id")
    if kind == "button":   # quick reply on a template message
        b = m.get("button", {})
        return b.get("payload") or b.get("text")
    return None


def wa_allowed(sender):
    """Per-number limit. Over it, the student is told once per minute (or
    once a day for the daily limit) and the message is dropped."""
    key = "wa:" + db.user_key(sender)
    if not web.limiter.allow(key + ":min", WA_RATE_PER_MIN, 60):
        notice, window = WA_SLOW_DOWN, 60
    elif not web.limiter.allow(key + ":day", WA_RATE_PER_DAY, 86400):
        notice, window = WA_DAY_LIMIT, 86400
    else:
        return True, None
    tell = web.limiter.allow(key + ":told:" + str(window), 1, window)
    return False, notice if tell else None


def handle_wa_message(sender, message):
    try:
        send_replies(sender, process(sender, message)[0])
    except Exception:
        log.exception("failed to handle message")  # counted as server_error in process()
        wa_send_text(sender, flow.ERROR_MSG)


@app.get("/webhook")
def verify(request: Request):
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and VERIFY_TOKEN and \
            hmac.compare_digest(p.get("hub.verify_token", ""), VERIFY_TOKEN):
        return PlainTextResponse(p.get("hub.challenge", ""))
    raise HTTPException(403, "verification failed")


def wa_enabled():
    """WhatsApp is on only when Lena can both check Meta's signature and reply."""
    return bool(WA_TOKEN and WA_PHONE_ID and APP_SECRET)


def _signature_ok(raw, header):
    if not APP_SECRET:
        return False
    expected = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks):
    # Website-only deploys (and a WhatsApp setup without the app secret) don't
    # accept webhook calls at all: unsigned messages could spend AI credits.
    if not wa_enabled():
        raise HTTPException(404)
    raw = await request.body()
    if not _signature_ok(raw, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(403, "bad signature")
    payload = await request.json()
    conn = db.connect()
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                for m in change.get("value", {}).get("messages", []):
                    if not db.first_time_seen(conn, m.get("id", "")):
                        continue
                    sender = m.get("from")
                    if not sender:
                        continue
                    ok, notice = wa_allowed(sender)
                    if not ok:
                        if notice:
                            background.add_task(wa_send_text, sender, notice)
                        continue
                    said = wa_message_text(m)
                    if said:
                        background.add_task(handle_wa_message, sender, said)
                    else:
                        background.add_task(wa_send_text, sender,
                                            "Por agora só leio mensagens de texto.")
    finally:
        conn.close()
    # Answer Meta quickly; the work runs after the response.
    return {"status": "ok"}


# ---------- Local testing ----------

class ChatIn(BaseModel):
    user: str = "test-user"
    text: str


@app.post("/chat")
def chat(body: ChatIn):
    if not ENABLE_CHAT:
        raise HTTPException(404)
    replies, docs = [], []
    for r in process(body.user, body.text, channel="test")[0]:
        if r["type"] == "text":
            replies.append(r["body"])
        else:  # save documents locally so they can be opened while testing
            CHAT_OUT.mkdir(exist_ok=True)
            path = CHAT_OUT / r["filename"]
            path.write_bytes(r["bytes"])
            docs.append(str(path))
    return {"replies": replies, "documents": docs}


def _owner_only(request):
    """/stats and payment confirmation: 'Authorization: Bearer <STATS_TOKEN>'."""
    if not STATS_TOKEN:
        raise HTTPException(404)
    auth = request.headers.get("Authorization", "")
    given = auth[7:] if auth.startswith("Bearer ") else ""
    if not hmac.compare_digest(given, STATS_TOKEN):
        raise HTTPException(401, "invalid token")


@app.get("/stats")
def stats(request: Request):
    """Usage numbers. Send the token as 'Authorization: Bearer <STATS_TOKEN>'."""
    _owner_only(request)
    conn = db.connect()
    try:
        return db.stats(conn)
    finally:
        conn.close()


@app.get("/api/payments")
def list_payments(request: Request, status: str = "pending"):
    """Payments for the owner to check against their M-Pesa / e-Mola SMS."""
    _owner_only(request)
    conn = db.connect()
    try:
        return {"enabled": payments.enabled(), "price_mt": payments.PRICE_MT,
                "smart_price_mt": payments.SMART_PRICE_MT,
                "payments": db.list_payments(conn, status if status in db.PAYMENT_STATUSES else None)}
    finally:
        conn.close()


class PaymentAction(BaseModel):
    action: str   # "confirm", "reject", or "test" (unlocks without counting as revenue)


@app.post("/api/payments/{ref}")
def decide_payment(ref: str, body: PaymentAction, request: Request):
    _owner_only(request)
    status = {"confirm": "confirmed", "reject": "rejected", "test": "test"}.get(body.action)
    if not status:
        raise HTTPException(400, "action must be confirm, reject or test")
    conn = db.connect()
    try:
        if not db.set_payment_status(conn, ref, status):
            raise HTTPException(404, "unknown reference")
        return {"ref": ref, "status": status}
    finally:
        conn.close()


@app.get("/health")
def health():
    maintain()
    return {"ok": True}
