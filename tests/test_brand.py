"""The site and coach names (brand.py) reach everything students see."""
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
    return TestClient(app.app, base_url="https://meucv.co.mz")


def test_default_name_and_tagline():
    assert (brand.NAME, brand.AGENT, brand.ARTICLE) == ("MeuCV", "Lena", "a")
    assert brand.HELLO == "Olá! Sou a *Lena*, do MeuCV."
    assert brand.TAGLINE == "O seu CV pronto e a vaga certa."


def test_page_shows_the_brand(client):
    html = client.get("/").text
    assert "<title>MeuCV</title>" in html
    assert "<h1>MeuCV</h1>" in html and "<p>Com a Lena · O seu CV pronto e a vaga certa</p>" in html
    assert '<span class="logo" aria-hidden="true">L</span>' in html
    assert '<meta property="og:title" content="MeuCV: O seu CV pronto e a vaga certa">' in html
    assert 'data-hello="Olá! Sou a *Lena*, do MeuCV."' in html
    assert "__" not in re.sub(r"<script.*?</script>", "", html, flags=re.S)   # every placeholder filled


def test_brand_is_html_escaped(client, monkeypatch):
    monkeypatch.setattr(brand, "NAME", 'A<b>"x"')
    html = client.get("/").text
    assert "<title>A&lt;b&gt;&quot;x&quot;</title>" in html and "<b>\"x\"" not in html


def test_menus_and_llm_instructions_use_the_brand(fake_llm):
    assert flow.MENU.startswith("Olá! Sou a *Lena*, do MeuCV.")
    assert flow.MENU_WEB.startswith("Olá! Sou a *Lena*, do MeuCV.")
    state = None
    for m in ["oi", "4"]:
        state, _ = flow.handle(state, m)
    assert "És a Lena, a assistente do MeuCV" in fake_llm.calls[-1]["system"]


def test_old_name_is_gone_from_what_students_see():
    for path in ["flow.py", "llm.py", "static/chat.html", "static/chat.js", "templates/cv.html"]:
        assert "CV Coach" not in (ROOT / path).read_text(encoding="utf-8"), path


def test_masculine_coach_name(monkeypatch):
    import importlib
    monkeypatch.setenv("AGENT_NAME", "Zito")
    monkeypatch.setenv("AGENT_ARTICLE", "o")
    try:
        b = importlib.reload(brand)
        assert b.HELLO == "Olá! Sou o *Zito*, do MeuCV."
    finally:
        monkeypatch.undo()
        importlib.reload(brand)


def test_old_brand_is_gone():
    for path in ["flow.py", "llm.py", "web.py", "brand.py", "static/chat.html", "static/chat.js"]:
        assert "Mbora" not in (ROOT / path).read_text(encoding="utf-8"), path
