"""The coach's name (brand.py) reaches everything students see."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import brand
import flow
import web

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    import app
    return TestClient(app.app, base_url="https://lena.vitana.rsvp")


def test_default_name_and_tagline():
    assert (brand.NAME, brand.AGENT, brand.ARTICLE) == ("Lena", "Lena", "a")
    assert brand.HELLO == "Olá! Sou a *Lena*."
    assert brand.TAGLINE == "O seu CV pronto e a vaga certa."


def test_page_shows_the_brand(client):
    html = client.get("/chat").text
    assert "<title>Lena</title>" in html
    assert "<h1>Lena</h1>" in html and "<p>O seu CV pronto e a vaga certa</p>" in html
    assert '<span class="logo" aria-hidden="true">L</span>' in html
    assert '<meta property="og:title" content="Lena: O seu CV pronto e a vaga certa">' in html
    assert 'data-hello="Olá! Sou a *Lena*."' in html
    # Link previews point at the address the page was served from.
    assert '<meta property="og:url" content="https://lena.vitana.rsvp/chat">' in html
    assert '<meta property="og:image" content="https://lena.vitana.rsvp/static/og.png">' in html
    assert "__" not in re.sub(r"<script.*?</script>", "", html, flags=re.S)   # every placeholder filled


def test_brand_is_html_escaped(client, monkeypatch):
    monkeypatch.setattr(brand, "NAME", 'A<b>"x"')
    html = client.get("/chat").text
    assert "<title>A&lt;b&gt;&quot;x&quot;</title>" in html and "<b>\"x\"" not in html


def test_menus_and_llm_instructions_use_the_brand(fake_llm):
    assert flow.MENU.startswith("Olá! Sou a *Lena*. Cole aqui o anúncio de uma vaga")
    assert flow.MENU_WEB == "O que quer fazer?"   # the page itself greets on the web
    state = None
    for m in ["oi", "4", "estágio em contabilidade"]:
        state, _ = flow.handle(state, m)
    assert "És a Lena, uma assistente. Ajudas pessoas" in fake_llm.calls[-1]["system"]


def test_old_name_is_gone_from_what_students_see():
    for path in ["flow.py", "llm.py", "static/chat.html", "static/chat.js", "templates/cv.html"]:
        assert "CV Coach" not in (ROOT / path).read_text(encoding="utf-8"), path


def _reload_brand(monkeypatch, **env):
    import importlib
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    try:
        return {k: getattr(importlib.reload(brand), k) for k in ("NAME", "HELLO", "SUBTITLE", "ROLE")}
    finally:
        monkeypatch.undo()
        importlib.reload(brand)


def test_separate_site_name(monkeypatch):
    b = _reload_brand(monkeypatch, BRAND_NAME="MeuCV")
    assert b["HELLO"] == "Olá! Sou a *Lena*, do MeuCV."
    assert b["SUBTITLE"] == "Com a Lena · O seu CV pronto e a vaga certa"
    assert b["ROLE"] == "a Lena, a assistente do MeuCV"


def test_masculine_coach_name(monkeypatch):
    b = _reload_brand(monkeypatch, AGENT_NAME="Zito", AGENT_ARTICLE="o")
    assert b["NAME"] == "Zito"
    assert b["HELLO"] == "Olá! Sou o *Zito*."
    assert b["ROLE"] == "o Zito, um assistente"


def test_site_name_equal_to_coach_is_not_repeated(monkeypatch):
    assert _reload_brand(monkeypatch, BRAND_NAME="lena")["HELLO"] == "Olá! Sou a *Lena*."


def test_old_brand_is_gone():
    for path in ["flow.py", "llm.py", "web.py", "brand.py", "static/chat.html", "static/chat.js"]:
        assert "Mbora" not in (ROOT / path).read_text(encoding="utf-8"), path
    for path in ["flow.py", "llm.py", "web.py", "static/chat.html", "static/chat.js"]:
        assert "MeuCV" not in (ROOT / path).read_text(encoding="utf-8"), path
