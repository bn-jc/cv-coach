"""Website chat: a standalone page at / plus a small JSON API.

Users are anonymous. Each browser gets a random session id in a signed,
HttpOnly cookie; the server never trusts an id the client makes up. The
conversation itself is the same flow as WhatsApp (app.process).

PDFs are kept in memory for a few minutes behind a random link that only the
same session can open, and are never written to disk.
"""
import hashlib
import hmac
import html
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

import brand
import legal
import payments
import flow
import word

log = logging.getLogger("cv_coach.web")

STATIC = Path(__file__).with_name("static")
COOKIE = "cvc_session"
COOKIE_MAX_AGE = 90 * 86400
# Set COOKIE_SECURE=0 only for local testing over plain http.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "1") == "1"
MAX_MESSAGE_CHARS = 6000  # long enough for a pasted CV or job ad
PDF_TTL = 15 * 60

# Each message can trigger a paid LLM call, so limit how fast anyone can send.
RATE_SESSION_PER_MIN = int(os.getenv("WEB_RATE_SESSION_PER_MIN", "20"))
RATE_SESSION_PER_DAY = int(os.getenv("WEB_RATE_SESSION_PER_DAY", "200"))
RATE_IP_PER_MIN = int(os.getenv("WEB_RATE_IP_PER_MIN", "60"))

_secret = os.getenv("WEB_SESSION_SECRET", "")
if not _secret:
    log.warning("WEB_SESSION_SECRET not set: using a random one, web sessions reset on restart")
    _secret = secrets.token_hex(32)
SECRET = _secret.encode()

RATE_MSG = "Está a enviar mensagens muito depressa. Espere um pouco e tente de novo."

router = APIRouter()


# ---------- sessions ----------

def _sign(sid):
    return hmac.new(SECRET, sid.encode(), hashlib.sha256).hexdigest()[:32]


def make_cookie_value(sid):
    return f"{sid}.{_sign(sid)}"


def read_session(request):
    """The session id from a valid cookie, or None."""
    raw = request.cookies.get(COOKIE, "")
    sid, _, sig = raw.partition(".")
    if sid and sig and hmac.compare_digest(sig, _sign(sid)):
        return sid
    return None


def new_session_id():
    return secrets.token_urlsafe(18)


def _set_cookie(response, sid):
    response.set_cookie(COOKIE, make_cookie_value(sid), max_age=COOKIE_MAX_AGE,
                        httponly=True, secure=COOKIE_SECURE, samesite="lax", path="/")


# ---------- rate limiting (in memory, per process) ----------

class RateLimiter:
    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key, limit, window):
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 50_000:  # drop idle keys so memory stays bounded
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - 86400]:
                    del self._hits[k]
            return True


limiter = RateLimiter()


def _client_ip(request):
    # Behind a reverse proxy, run uvicorn with --proxy-headers so this is the real IP.
    return request.client.host if request.client else "unknown"


# ---------- PDF links ----------

_pdfs = {}  # token -> (session id, filename, bytes, expires); PDF or Word files
_pdfs_lock = threading.Lock()


def store_pdf(sid, filename, data):
    token = secrets.token_urlsafe(24)
    now = time.time()
    with _pdfs_lock:
        for t in [t for t, v in _pdfs.items() if v[3] < now]:
            del _pdfs[t]
        _pdfs[token] = (sid, filename, data, now + PDF_TTL)
    return token


def forget_pdfs(sid):
    with _pdfs_lock:
        for t in [t for t, v in _pdfs.items() if v[0] == sid]:
            del _pdfs[t]


# ---------- routes ----------

class MessageIn(BaseModel):
    text: str = Field(max_length=MAX_MESSAGE_CHARS)


def _same_origin(request):
    """Reject cross-site POSTs. Browsers send Origin on fetch POSTs."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host", "")
    return origin.split("://", 1)[-1] == host


_PAGE = (STATIC / "chat.html").read_text(encoding="utf-8")
_LANDING = (STATIC / "landing.html").read_text(encoding="utf-8")


_ASSET = re.compile(r'((?:href|src)="/static/)([\w.-]+\.(?:css|js))"')


def _content_version(name):
    """A short hash of the file: it changes only when the file does."""
    try:
        return hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]
    except OSError:
        return ""


_VERSIONS = {}


def versioned(page):
    """/static/chat.js -> /static/chat.js?v=<hash>. Cloudflare keeps static
    files for hours; a new version is a new address, so a deploy shows at
    once, and an unchanged file stays cached."""
    def add(m):
        name = m[2]
        if name not in _VERSIONS:
            _VERSIONS[name] = _content_version(name)
        v = _VERSIONS[name]
        return f'{m[1]}{name}?v={v}"' if v else m[0]
    return _ASSET.sub(add, page)


def _fill(page, request):
    """Placeholders shared by the landing page and the chat."""
    # Link previews (WhatsApp, Facebook) need absolute URLs. Behind Coolify's
    # proxy, uvicorn's --proxy-headers makes base_url the public https address.
    base = str(request.base_url).rstrip("/")
    import app  # late import: app imports this module
    days = app.RETENTION_DAYS
    note = f" e apagamo-lo após {days} dias sem uso" if days > 0 else ""
    return (versioned(page).replace("__BASE_URL__", base).replace("__RETENTION_NOTE__", note)
            .replace("__BRAND__", html.escape(brand.NAME))
            .replace("__AGENT__", html.escape(brand.AGENT))
            .replace("__ARTICLE_CAP__", brand.ARTICLE.upper())
            .replace("__ARTICLE__", brand.ARTICLE)
            .replace("__SUBTITLE__", html.escape(brand.SUBTITLE))
            .replace("__HELLO__", html.escape(brand.HELLO))
            .replace("__TAGLINE__", html.escape(brand.TAGLINE.rstrip(".")))
            .replace("__INITIAL__", html.escape(brand.AGENT[:1].upper() or "L")))


_LEGAL = (STATIC / "legal.html").read_text(encoding="utf-8")


def _legal_page(request, title, body):
    page = (_LEGAL.replace("__BODY__", body).replace("__FOOTER__", legal.footer_html())
            .replace("__TITLE__", title).replace("__UPDATED__", legal.UPDATED))
    return HTMLResponse(_fill(page, request))


@router.get("/termos", include_in_schema=False)
def terms(request: Request):
    return _legal_page(request, "Termos e condições", legal.terms_body(brand.AGENT, brand.ARTICLE))


@router.get("/privacidade", include_in_schema=False)
def privacy(request: Request):
    import app
    return _legal_page(request, "Política de privacidade",
                       legal.privacy_body(brand.AGENT, brand.ARTICLE, app.RETENTION_DAYS, app.BACKUP_KEEP))


def _ways_to_pay():
    ways = [w for w, on in (("M-Pesa", payments.MPESA), ("e-Mola", payments.EMOLA)) if on]
    return " ou ".join(ways)


def _prices():
    """The price section, with the real prices; a one-line note when payments are off."""
    if not payments.enabled():
        return ('<section class="band" id="precos" aria-labelledby="precos-t">'
                '<h2 id="precos-t">Quanto custa</h2>'
                '<p class="lead">Durante o piloto, é tudo grátis: o CV em Word e PDF, a comparação com '
                'vagas, a carta e o treino de entrevista.</p></section>')
    rows = [
        ("Grátis", "Criar o CV no chat, ver o CV completo, pedir mudanças e comparar com vagas."),
        (f"Pacote · {payments.PRICE_MT} MT", "O CV em Word e PDF, a carta de apresentação para a vaga e "
                                             "o treino de entrevista."),
        (f"Smart · {payments.SMART_PRICE_MT} MT", "Tudo o que está no pacote, e a IA faz as perguntas do CV "
                                                  "para o seu caso (até 8), sugere as tarefas do seu trabalho "
                                                  "e ajuda a refinar o CV."),
    ]
    items = "".join(f'<div class="price"><dt>{a}</dt><dd>{b}</dd></div>' for a, b in rows)
    return ('<section class="band" id="precos" aria-labelledby="precos-t">'
            '<h2 id="precos-t">Quanto custa</h2>'
            f'<dl class="prices">{items}</dl>'
            f'<p class="small">Pagamento único por {_ways_to_pay()}, sem subscrição. Vê o CV completo '
            'antes de pagar. Reembolso se não conseguirmos entregar: veja os '
            '<a href="/termos">termos</a>.</p></section>')


@router.get("/", include_in_schema=False)
def landing(request: Request):
    """The landing page. Someone who already chatted here (has a session
    cookie) goes straight back to the chat; /?inicio shows the page anyway."""
    if read_session(request) and "inicio" not in request.query_params:
        return RedirectResponse("/chat", status_code=303)
    free_note = ("Sem registo. Vê o CV completo antes de pagar." if payments.enabled()
                 else "Sem registo. Grátis durante o piloto.")
    pay_faq = html.escape(
        f"Por {_ways_to_pay()}, no próprio telemóvel. {brand.ARTICLE.upper()} {brand.AGENT} dá-lhe "
        "uma referência; depois de pagar, envia o código do SMS no chat e nós confirmamos."
        if payments.enabled() else "Durante o piloto não paga nada.")
    pay_faq += f" Dúvidas: {legal.contact_html()}."
    # Vacancy first: the questions come from the ad, so there is no fixed count to promise.
    hero, end, title_q = ("Tem uma vaga em vista? Leve um CV feito para ela.",
                          "Tem o anúncio? Cole-o e comece.", "o seu CV feito para a vaga")
    hero = hero.replace("a Lena", f"{brand.ARTICLE} {brand.AGENT}")
    page = (_fill(_LANDING.replace("__FOOTER__", legal.footer_html())
                  .replace("__HERO__", html.escape(hero)).replace("__END__", html.escape(end))
                  .replace("__TITLE_Q__", html.escape(title_q)), request)
            .replace("__PRICES__", _prices())
            .replace("__FREE_NOTE__", free_note).replace("__PAY_FAQ__", pay_faq))
    return HTMLResponse(page)


@router.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    """Lets Android add Lena to the home screen with its icon; opens the chat."""
    return JSONResponse({
        "name": brand.NAME, "short_name": brand.NAME[:12],
        "description": brand.TAGLINE, "lang": "pt-MZ",
        "start_url": "/chat", "scope": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#0f6b4f",
        "icons": [
            {"src": "/static/icon.svg", "sizes": "any", "type": "image/svg+xml"},
            {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
        ],
    }, media_type="application/manifest+json")


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    # Browsers ask for this path on their own; a PNG in it works everywhere.
    return FileResponse(STATIC / "icon-32.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=604800"})


@router.get("/chat", include_in_schema=False)
def page(request: Request):
    return HTMLResponse(_fill(_PAGE, request))


_PANEL = (STATIC / "painel.html").read_text(encoding="utf-8")


@router.get("/painel", include_in_schema=False)
def panel():
    """Usage dashboard. The page itself holds no data: its script asks for the
    STATS_TOKEN and reads /stats with it."""
    page = (versioned(_PANEL).replace("__BRAND__", html.escape(brand.NAME))
            .replace("__INITIAL__", html.escape(brand.AGENT[:1].upper() or "L")))
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@router.post("/api/message")
def message(body: MessageIn, request: Request, response: Response):
    if not _same_origin(request):
        raise HTTPException(403, "bad origin")
    sid = read_session(request)
    if sid is None:
        sid = new_session_id()
        _set_cookie(response, sid)

    ip = _client_ip(request)
    if not (limiter.allow(f"ip:{ip}", RATE_IP_PER_MIN, 60)
            and limiter.allow(f"s:{sid}", RATE_SESSION_PER_MIN, 60)
            and limiter.allow(f"sd:{sid}", RATE_SESSION_PER_DAY, 86400)):
        limited = JSONResponse({"replies": [{"type": "text", "body": RATE_MSG, "retry": True}]},
                               status_code=429)
        if "set-cookie" in response.headers:  # keep a just-created session
            limited.headers.append("set-cookie", response.headers["set-cookie"])
        return limited

    import app  # late import: app imports this module
    try:
        replies, deleted = app.process(f"web:{sid}", body.text, channel="web")
    except Exception:
        log.exception("web message failed")
        return {"replies": [{"type": "text", "body": flow.ERROR_MSG, "retry": True}]}

    out = []
    for r in replies:
        if r["type"] == "text":
            item = {"type": "text", "body": r.get("web_body") or r["body"]}
            for key in ("fold", "retry"):
                if r.get(key):
                    item[key] = r[key]
            shown = r.get("web_buttons") or r.get("buttons")   # web_buttons: more than WhatsApp's list holds
            if shown:              # label and command only (the "wa" label is for WhatsApp)
                item["buttons"] = [{"label": b["label"], "send": b["send"], **({"primary": True} if b.get("primary") else {})}
                                   for b in shown]
            if r.get("pick_extra"):  # what's typed in the box goes along with Confirmar
                item["pick_extra"] = True
            if r.get("pick_single"):  # one choice only (a city)
                item["pick_single"] = True
            if r.get("pick_join"):   # ", " for words ("Excel, Word"); numbers default to " "
                item["pick_join"] = r["pick_join"]
            if r.get("pick"):      # tick several, then Confirmar (WhatsApp types the numbers)
                item["pick"] = [{k: b[k] for k in ("label", "send", "shown", "group", "on", "tag") if k in b} for b in r["pick"]]
            out.append(item)
        elif r["type"] == "preview":
            out.append({k: r[k] for k in ("type", "name", "contact", "job", "sections")})
        elif r["type"] == "status":
            out.append({"type": "status", "has_cv": r["has_cv"], "busy": r["busy"]})
        elif r["type"] == "document":
            token = store_pdf(sid, r["filename"], r["bytes"])
            out.append({"type": "document", "filename": r["filename"],
                        "url": f"/api/pdf/{token}"})
    if deleted:
        # Start over with a fresh anonymous id; nothing links the old one to the new.
        forget_pdfs(sid)
        _set_cookie(response, new_session_id())
    return {"replies": out}


@router.get("/api/status")
def chat_status(request: Request):
    """On page load: is there a CV to download, is something half done? Reads
    only; a visitor without a session gets the empty answer."""
    sid = read_session(request)
    if not sid:
        return {"has_cv": False, "busy": False}
    import app  # late import: app imports this module
    return app.status(f"web:{sid}")


@router.get("/api/pdf/{token}")
def download_pdf(token: str, request: Request):
    sid = read_session(request)
    with _pdfs_lock:
        item = _pdfs.get(token)
    if not item or item[0] != sid or item[3] < time.time():
        raise HTTPException(404, "Link expirado. Escreva *word* ou *pdf* no chat para um novo.")
    _, filename, data, _ = item
    return Response(data, media_type=word.mime_for(filename),
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "Cache-Control": "no-store"})
