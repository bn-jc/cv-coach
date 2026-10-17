"""The usage dashboard page (/painel): served, safe, and holding no data itself."""
import re

import pytest
from fastapi.testclient import TestClient

import brand
import web


@pytest.fixture
def client(tmp_path, monkeypatch):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    import app
    return TestClient(app.app, base_url="https://testserver")


def test_page_is_served_without_any_numbers(client):
    r = client.get("/painel")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert '<meta name="robots" content="noindex, nofollow">' in r.text
    assert "Lena · Painel" in r.text and "__" not in r.text
    assert "users_total" not in r.text          # numbers only arrive via /stats with the token


def test_page_works_under_the_csp(client):
    html = client.get("/painel").text
    assert not re.search(r"<script(?![^>]*\bsrc=)", html), "inline script would be blocked"
    assert "<style" not in html and " style=" not in html, "inline style would be blocked"
    assert client.get("/static/painel.js").status_code == 200
    assert client.get("/static/painel.css").status_code == 200


def test_brand_is_escaped(client, monkeypatch):
    monkeypatch.setattr(brand, "NAME", "<b>x</b>")
    assert "&lt;b&gt;x&lt;/b&gt; · Painel" in client.get("/painel").text


def test_dashboard_script_only_sets_text_never_html():
    js = (web.STATIC / "painel.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js
    assert "sessionStorage" in js and "localStorage" not in js   # token stays in this tab only


def test_stats_still_needs_the_token(client, monkeypatch):
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    assert client.get("/stats").status_code == 401
    assert client.get("/stats", headers={"Authorization": "Bearer secret"}).status_code == 200
