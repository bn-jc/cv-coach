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
    assert "Responda a 6 perguntas" in r.text and "A Lena faz o seu CV" in r.text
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
    assert "<dt>150 MT</dt>" in html and "<dt>300 MT</dt>" in html and "<dt>Grátis</dt>" in html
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
    assert re.search(r"<title>Lena: o seu CV em 6 perguntas</title>", site.get("/").text)
