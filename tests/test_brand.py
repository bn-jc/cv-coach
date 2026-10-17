"""The product name (brand.py) reaches everything students see."""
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
    return TestClient(app.app, base_url="https://mbora.co.mz")


def test_default_name_and_tagline():
    assert brand.NAME == "Mbora"
    assert brand.TAGLINE == "O seu CV pronto e a vaga certa."


def test_page_shows_the_brand(client):
    html = client.get("/").text
    assert "<title>Mbora</title>" in html
    assert "<h1>Mbora</h1>" in html and "<p>O seu CV pronto e a vaga certa</p>" in html
    assert '<span class="logo" aria-hidden="true">M</span>' in html
    assert '<meta property="og:title" content="Mbora: O seu CV pronto e a vaga certa">' in html
    assert 'data-brand="Mbora"' in html
    assert "__" not in re.sub(r"<script.*?</script>", "", html, flags=re.S)   # every placeholder filled


def test_brand_is_html_escaped(client, monkeypatch):
    monkeypatch.setattr(brand, "NAME", 'A<b>"x"')
    html = client.get("/").text
    assert "<title>A&lt;b&gt;&quot;x&quot;</title>" in html and "<b>\"x\"" not in html


def test_menus_and_llm_instructions_use_the_brand(fake_llm):
    assert "*Mbora*" in flow.MENU and "*Mbora*" in flow.MENU_WEB
    state = None
    for m in ["oi", "4"]:
        state, _ = flow.handle(state, m)
    assert "És o Mbora" in fake_llm.calls[-1]["system"]


def test_old_name_is_gone_from_what_students_see():
    for path in ["flow.py", "llm.py", "static/chat.html", "static/chat.js", "templates/cv.html"]:
        assert "CV Coach" not in (ROOT / path).read_text(encoding="utf-8"), path
