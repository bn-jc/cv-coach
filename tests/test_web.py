"""Website chat: sessions, isolation, PDF links, rate limits, deletion, stats."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

import flow
import pdf
import web

ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio de auditoria na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]


@pytest.fixture
def app_db(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    web._pdfs.clear()
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    return app, db


def client(app):
    # https so the Secure cookie is sent back, like in production
    return TestClient(app.app, base_url="https://testserver")


def say(c, text):
    r = c.post("/api/message", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()["replies"]


def bodies(replies):
    return [r["body"] for r in replies if r["type"] == "text"]


def make_cv(c):
    for m in ["oi", "2", "estudante"] + ANSWERS + ["ok"]:
        say(c, m)
    return say(c, "2")   # layout: Moderno


def test_page_is_served_with_strict_csp(app_db):
    app, _ = app_db
    r = client(app).get("/chat")
    assert r.status_code == 200
    assert "<h1>Lena</h1>" in r.text and "CV Coach" not in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert client(app).get("/static/chat.js").status_code == 200


def test_session_cookie_is_signed_httponly_and_keeps_state(app_db):
    app, _ = app_db
    c = client(app)
    r = c.post("/api/message", json={"text": "oi"})
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{web.COOKIE}=") and "HttpOnly" in cookie and "Secure" in cookie
    assert "samesite=lax" in cookie.lower()
    # same browser continues the conversation
    assert bodies(say(c, "2"))[0] == flow.PROFILE_QUESTION_ALL
    assert bodies(say(c, "estudante"))[0].startswith("1/6")
    assert bodies(say(c, "Ana Machava"))[0].startswith("2/6")


def test_forged_cookie_gets_a_new_session(app_db):
    app, _ = app_db
    c = client(app)
    say(c, "oi")
    say(c, "2")
    sid = web.read_session(type("R", (), {"cookies": dict(c.cookies)})())
    c.cookies.set(web.COOKIE, f"{sid}.{'0' * 32}")  # wrong signature
    r = c.post("/api/message", json={"text": "Ana Machava"})
    assert "set-cookie" in r.headers            # new session issued
    assert not bodies(r.json()["replies"])[0].startswith("2/6")


def test_two_browsers_are_isolated(app_db):
    app, _ = app_db
    a, b = client(app), client(app)
    say(a, "oi")
    say(a, "2")
    say(a, "estudante")
    assert bodies(say(b, "Ana Machava"))[0] == flow.MENU_WEB   # b is not inside a's CV builder
    assert bodies(say(a, "Ana Machava"))[0].startswith("2/6")


def test_pdf_link_only_for_its_session(app_db):
    app, _ = app_db
    a, b = client(app), client(app)
    make_cv(a)                                   # sends the Word file
    docs = [r for r in say(a, "pdf") if r["type"] == "document"]
    assert docs[0]["filename"] == "CV_Ana_Machava.pdf"
    url = docs[0]["url"]
    r = a.get(url)
    assert r.status_code == 200 and r.content == b"%PDF-fake"
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    say(b, "oi")
    assert b.get(url).status_code == 404


def test_pdf_link_expires(app_db, monkeypatch):
    app, _ = app_db
    a = client(app)
    url = [r for r in make_cv(a) if r["type"] == "document"][0]["url"]
    token = url.rsplit("/", 1)[1]
    sid, name, data, _ = web._pdfs[token]
    web._pdfs[token] = (sid, name, data, 0)
    assert a.get(url).status_code == 404


def test_rate_limit(app_db, monkeypatch):
    app, _ = app_db
    monkeypatch.setattr(web, "RATE_SESSION_PER_MIN", 4)
    c = client(app)
    for m in ["oi", "2", "estudante", "Ana Machava"]:
        say(c, m)
    r = c.post("/api/message", json={"text": "84 123"})
    assert r.status_code == 429
    assert "depressa" in r.json()["replies"][0]["body"]


def test_rejects_cross_site_and_oversized_messages(app_db):
    app, _ = app_db
    c = client(app)
    r = c.post("/api/message", json={"text": "oi"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = c.post("/api/message", json={"text": "x" * (web.MAX_MESSAGE_CHARS + 1)})
    assert r.status_code == 422


def test_delete_wipes_data_and_rotates_session(app_db):
    app, db = app_db
    c = client(app)
    url = [r for r in make_cv(c) if r["type"] == "document"][0]["url"]
    say(c, "apagar os meus dados")
    old_cookie = c.cookies.get(web.COOKIE)
    r = c.post("/api/message", json={"text": "sim"})
    assert "apagados" in r.json()["replies"][0]["body"]
    assert r.cookies.get(web.COOKIE) != old_cookie
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    assert web._pdfs == {}
    assert c.get(url).status_code == 404


def test_stats_split_by_channel(app_db):
    app, _ = app_db
    c = client(app)
    make_cv(c)
    app.process("258840000000", "oi")   # a WhatsApp user
    s = c.get("/stats", headers={"Authorization": "Bearer secret"}).json()
    assert s["by_channel"]["web"]["users"] == 1
    assert s["by_channel"]["web"]["cv_completed"] == 1
    assert s["by_channel"]["web"]["docx_sent"] == 1
    assert s["by_channel"]["whatsapp"]["users"] == 1
    assert s["layouts"] == {"moderno": 1}


def test_old_database_gets_channel_column(tmp_path):
    import db
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, user_key TEXT, event TEXT NOT NULL, ts REAL NOT NULL)")
    old.execute("INSERT INTO events(user_key, event, ts) VALUES('k', 'message', 1)")
    old.commit()
    old.close()
    conn = db.connect(str(path))
    db.log_event(conn, "k", "message", channel="web")
    assert db.stats(conn)["by_channel"] == {
        "unknown": {"users": 1, "messages": 1, "cv_completed": 0, "pdf_sent": 0, "docx_sent": 0, "gap_report": 0},
        "web": {"users": 1, "messages": 1, "cv_completed": 0, "pdf_sent": 0, "docx_sent": 0, "gap_report": 0},
    }


def test_the_skill_tick_list_reaches_the_website(app_db, monkeypatch):
    import llm
    from test_vaga_first import AD_READ
    from test_flow import AD
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: AD_READ)
    c = client(app_db[0])
    say(c, "oi")
    say(c, "1")
    reply = say(c, AD)[0]
    assert [(p["label"], p.get("group")) for p in reply["pick"]][:3] == [
        ("Licenciatura em Contabilidade", None), ("Experiência em contabilidade (2 anos)", None),
        ("Excel (avançado)", "Informática")]
    assert [p["tag"] for p in reply["pick"]][:3] == ["essencial", "importante", "essencial"]
    assert reply["pick"][2]["shown"] == "Excel"
    assert reply["body"].startswith("Vaga: *Contabilista Júnior*.\nO mais importante para esta vaga")
    assert [b["label"] for b in reply["buttons"]] == ["Nenhuma"]
    assert "1/2 Qual é o seu nível de *Excel*?" in bodies(say(c, "3"))[0]
    say(c, "avançado")
    again = say(c, "mudar")[0]                      # the website gets the earlier ticks pre-marked
    assert [p["send"] for p in again["pick"] if p.get("on")] == ["3"]


def test_the_website_gets_a_live_preview_whatsapp_does_not(app_db, monkeypatch):
    import app
    c = client(app_db[0])
    for m in ("oi", "2", "estudante"):
        say(c, m)
    replies = say(c, "Ana Machava")
    preview = [r for r in replies if r["type"] == "preview"]
    assert preview == [{"type": "preview", "name": "Ana Machava", "contact": "", "job": "", "sections": []}]
    wa, _ = app.process("25884000000", "oi", channel="whatsapp")
    wa, _ = app.process("25884000000", "2", channel="whatsapp")
    wa, _ = app.process("25884000000", "estudante", channel="whatsapp")
    wa, _ = app.process("25884000000", "Ana Machava", channel="whatsapp")
    assert all(r["type"] != "preview" for r in wa)


# ---------- the Opções panel ----------

def test_the_website_is_told_whether_there_is_a_cv(app_db):
    c = client(app_db[0])
    status = [r for r in say(c, "oi") if r["type"] == "status"]
    assert status == [{"type": "status", "has_cv": False, "busy": False}]   # no "Descarregar o meu CV" yet
    status = [r for r in say(c, "2") if r["type"] == "status"]
    assert status[0]["busy"] is True                                 # Recomeçar would lose something: ask


def test_the_page_asks_for_the_status_on_load(app_db):
    c = client(app_db[0])
    assert c.get("/api/status").json() == {"has_cv": False, "busy": False}   # no session yet
    for m in ["2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM", "nenhuma", "Excel", "nenhum"]:
        say(c, m)
    assert c.get("/api/status").json() == {"has_cv": True, "busy": False}    # a return visit: Descarregar shown
    c2 = client(app_db[0])                                                   # someone else
    assert c2.get("/api/status").json() == {"has_cv": False, "busy": False}


def test_the_panel_commands_work_in_the_middle_of_a_question(app_db):
    c = client(app_db[0])
    for m in ["2", "ja trabalho"]:
        say(c, m)
    replies = say(c, "recomeçar")                                    # not taken as the name
    bodies_ = [r["body"] for r in replies if r["type"] == "text"]
    assert bodies_[0] == "Recomeçámos." and "1" in [b["send"] for b in replies[1]["buttons"]]
    replies = say(c, "descarregar o meu cv")
    assert [r["body"] for r in replies if r["type"] == "text"][0].startswith("Primeiro preciso do seu CV")


def test_static_files_get_a_version_so_a_deploy_shows_at_once(app_db):
    """Cloudflare caches /static for hours: the page links each file with a
    hash of its content, so a changed file gets a new address."""
    import hashlib
    c = client(app_db[0])
    page = c.get("/chat").text
    js = hashlib.sha256((web.STATIC / "chat.js").read_bytes()).hexdigest()[:10]
    css = hashlib.sha256((web.STATIC / "chat.css").read_bytes()).hexdigest()[:10]
    assert f'src="/static/chat.js?v={js}"' in page and f'href="/static/chat.css?v={css}"' in page
    assert c.get(f"/static/chat.js?v={js}").status_code == 200
    assert 'href="/static/landing.css?v=' in c.get("/?inicio").text


def test_more_answers_are_tappable_on_the_website(app_db):
    """Contact (city), skills, languages and the review all offer taps."""
    c = client(app_db[0])
    def last(data):
        return [r for r in data["replies"] if r["type"] == "text"][-1]
    c.post("/api/message", json={"text": "oi"})
    c.post("/api/message", json={"text": "2"})
    c.post("/api/message", json={"text": "estudante"})
    contact = last(c.post("/api/message", json={"text": "Ana Machava"}).json())
    assert "Maputo" in [p["label"] for p in contact["pick"]] and contact["pick_extra"]
    assert contact["pick_join"] == ", "


def test_the_city_is_one_choice(app_db):
    c = client(app_db[0])
    for t in ("oi", "2", "estudante"):
        c.post("/api/message", json={"text": t})
    contact = [r for r in c.post("/api/message", json={"text": "Ana Machava"}).json()["replies"] if r["type"] == "text"][-1]
    assert contact.get("pick_single") is True


def test_the_layout_question_has_no_numbers_on_the_website():
    import flow
    assert "1 " not in flow.LAYOUT_WEB and "*Moderno*:" in flow.LAYOUT_WEB
