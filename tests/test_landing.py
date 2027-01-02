"""The landing page at /, with the chat at /chat."""
import re

import pytest
from fastapi.testclient import TestClient

import payments
import web


@pytest.fixture
def site(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    import app
    return TestClient(app.app, base_url="https://lena.example")


def test_landing_is_served_at_the_root_with_the_chat_at_chat(site):
    r = site.get("/")
    assert r.status_code == 200 and 'href="/chat"' in r.text
    assert "Leve um CV feito para ela" in r.text and "A Lena pergunta pelo que a vaga pede" in r.text
    assert 'href="/chat?vaga">Colar uma vaga' in r.text and 'href="/chat?sem-vaga"' in r.text
    assert "__" not in r.text                                    # every placeholder filled
    assert "<script" not in r.text                               # no scripts: light on data
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert site.get("/chat").status_code == 200 and site.get("/static/landing.css").status_code == 200


def test_prices_come_from_the_settings(site, monkeypatch):
    monkeypatch.setattr(payments, "MPESA", "84 111 2222")
    monkeypatch.setattr(payments, "EMOLA", "")
    monkeypatch.setattr(payments, "PRICE_MT", 150)
    monkeypatch.setattr(payments, "SMART_PRICE_MT", 300)
    html = site.get("/").text
    assert "<dt>Pacote · 150 MT</dt>" in html and "<dt>Smart · 300 MT</dt>" in html
    assert "<dt>Grátis</dt>" in html and 'href="/termos"' in html
    assert "Pagamento único por M-Pesa, sem subscrição" in html and "e-Mola" not in html
    assert "Vê o CV completo antes de pagar" in html
    assert "84 111 2222" not in html                             # the number is only given in the chat


def test_without_payments_the_page_says_it_is_free(site, monkeypatch):
    monkeypatch.setattr(payments, "MPESA", "")
    monkeypatch.setattr(payments, "EMOLA", "")
    html = site.get("/").text
    assert "Durante o piloto, é tudo grátis" in html and " MT</dt>" not in html


def test_someone_who_already_chatted_goes_back_to_the_chat(site):
    site.post("/api/message", json={"text": "oi"})               # sets the session cookie
    r = site.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    assert site.get("/?inicio").status_code == 200              # the page is still reachable


def test_a_forged_cookie_does_not_redirect(site):
    site.cookies.set(web.COOKIE, "made-up.value")
    assert site.get("/", follow_redirects=False).status_code == 200


def test_landing_states_the_retention(site):
    assert "apagamo-lo após" in site.get("/").text
    assert re.search(r"<title>Lena: o seu CV feito para a vaga</title>", site.get("/").text)


# ---------- terms, privacy, contact ----------

import flow  # noqa: E402
import legal  # noqa: E402
from test_payments import run, texts  # noqa: E402


@pytest.mark.parametrize("path,title", [("/termos", "Termos e condições"), ("/privacidade", "Política de privacidade")])
def test_legal_pages_render(site, path, title):
    r = site.get(path)
    assert r.status_code == 200 and f"<h1>{title}</h1>" in r.text
    assert "__" not in r.text and "<script" not in r.text
    assert "a definir" in r.text                                 # operator and contact not set yet


def test_operator_and_contact_come_from_the_settings(site, monkeypatch):
    monkeypatch.setattr(legal, "NAME", "Serviços Exemplo, Lda")
    monkeypatch.setattr(legal, "WHATSAPP", "84 000 0000")
    monkeypatch.setattr(legal, "EMAIL", "ajuda@exemplo.co.mz")
    terms = site.get("/termos").text
    assert "<b>Serviços Exemplo, Lda</b>" in terms and "a definir" not in terms
    assert 'href="https://wa.me/258840000000"' in terms and 'href="mailto:ajuda@exemplo.co.mz"' in terms
    assert 'href="https://wa.me/258840000000"' in site.get("/").text   # footer and FAQ


def test_terms_state_the_refund_rule_and_real_prices(site, monkeypatch):
    monkeypatch.setattr(payments, "MPESA", "84 111 2222")
    monkeypatch.setattr(payments, "PRICE_MT", 150)
    monkeypatch.setattr(payments, "SMART_PRICE_MT", 300)
    terms = site.get("/termos").text
    assert "<b>150 MT</b>" in terms and "<b>300 MT</b>" in terms and "até 7 dias" in terms
    assert "84 111 2222" not in terms


def test_privacy_page_states_retention_backups_and_the_ai_provider(site):
    page = site.get("/privacidade").text
    assert "60 dias sem uso" in page and "7 dias" in page and "Anthropic" in page
    assert "apagar os meus dados" in page


def test_chat_links_to_the_terms(site):
    page = site.get("/chat").text
    assert 'href="/termos"' in page and 'href="/privacidade"' in page and 'href="/?inicio"' in page


@pytest.mark.parametrize("word", ["termos", "Reembolso", "contacto", "falar com uma pessoa"])
def test_termos_in_the_chat_gives_the_refund_rule(fake_llm, word, monkeypatch):
    monkeypatch.setattr(legal, "WHATSAPP", "84 000 0000")
    state, replies = run(["oi", word])
    body = texts(replies)[0]
    assert "devolvemos o valor" in body and "WhatsApp 84 000 0000" in body and "/termos" in body


def test_termos_is_an_answer_inside_the_cv_questions(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567"])
    state, replies = run(["termos"], state)
    assert state["step"] == "cv_q"                               # free text, not the command


# ---------- icon ----------

@pytest.mark.parametrize("path", ["/", "/chat", "/termos"])
def test_pages_link_the_icon_and_manifest(site, path):
    html = site.get(path).text
    assert 'href="/static/icon.svg"' in html and 'href="/static/apple-touch-icon.png"' in html
    assert 'href="/manifest.webmanifest"' in html and 'href="data:,"' not in html


def test_icon_files_are_served(site):
    for name, kind in [("icon.svg", "image/svg+xml"), ("icon-32.png", "image/png"),
                       ("apple-touch-icon.png", "image/png"), ("icon-192.png", "image/png"),
                       ("icon-512.png", "image/png"), ("icon-maskable-512.png", "image/png")]:
        r = site.get(f"/static/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind), name
    r = site.get("/favicon.ico")
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_manifest_opens_the_chat_with_the_icons(site):
    m = site.get("/manifest.webmanifest")
    assert m.headers["content-type"].startswith("application/manifest+json")
    data = m.json()
    assert data["start_url"] == "/chat" and data["name"] == "Lena"
    assert {i["src"] for i in data["icons"]} >= {"/static/icon-192.png", "/static/icon-512.png"}
    assert any(i.get("purpose") == "maskable" for i in data["icons"])
    for i in data["icons"]:
        assert site.get(i["src"]).status_code == 200
