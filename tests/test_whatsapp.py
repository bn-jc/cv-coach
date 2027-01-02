"""WhatsApp: tap buttons and lists, reading taps, and the per-number limit."""
import pytest

import app
import flow
import web
from conftest import wa_on, wa_post


def module_buttons():
    """Every quick reply defined at module level in flow.py."""
    out = []
    for name, value in vars(flow).items():
        if name.startswith("B_") and isinstance(value, dict):
            out.append(value)
        elif name.endswith("_BUTTONS") and isinstance(value, list):
            out += [b for b in value if isinstance(b, dict)]
    return out


def test_every_button_fits_a_whatsapp_button():
    buttons = module_buttons()
    assert len(buttons) > 10
    for b in buttons:
        assert len(b.get("wa") or b["label"]) <= app.WA_BUTTON_TITLE, b


def test_three_choices_are_buttons_more_are_a_list():
    three = app.wa_interactive("Escolha", flow.REVIEW_BUTTONS)
    assert three["type"] == "button"
    assert [b["reply"]["id"] for b in three["action"]["buttons"]] == ["ok", "mais curto", "mais formal"]
    assert [b["reply"]["title"] for b in three["action"]["buttons"]][0] == "Está bom"

    four = app.wa_interactive(flow.MENU, flow.MENU_BUTTONS)
    assert four["type"] == "list"
    rows = four["action"]["sections"][0]["rows"]
    assert [r["id"] for r in rows] == ["1", "2", "3", "4", "5", "6"]
    assert rows[3]["title"] == "Treinar entrevista"
    assert len(four["action"]["button"]) <= 20


def test_whatsapp_uses_the_short_label():
    msg = app.wa_interactive(flow.PROFILE_QUESTION, flow.PROFILE_BUTTONS)
    titles = [b["reply"]["title"] for b in msg["action"]["buttons"]]
    assert titles == ["Estudante ou formado", "Já trabalho"]


def test_long_titles_are_cut_not_rejected():
    long = [flow.btn("Uma opção com um nome muito comprido", "x")]
    title = app.wa_interactive("?", long)["action"]["buttons"][0]["reply"]["title"]
    assert len(title) <= 20 and title.endswith("…")


@pytest.fixture
def client(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    from fastapi.testclient import TestClient
    return TestClient(app.app, base_url="https://testserver"), db


@pytest.fixture
def graph(monkeypatch):
    calls = []

    def post(path, **kw):
        calls.append((path, kw.get("json")))
        return {"messages": [{"id": "wamid.x"}]}
    monkeypatch.setattr(app, "_graph_post", post)
    return calls


def test_replies_with_buttons_go_as_interactive(graph):
    app.send_replies("2588", [flow.text("Escolha o modelo", flow.LAYOUT_BUTTONS), flow.text("Só texto")])
    assert graph[0][1]["type"] == "interactive"
    assert graph[0][1]["interactive"]["body"]["text"] == "Escolha o modelo"
    assert graph[1][1]["type"] == "text"


def test_a_long_body_goes_as_text_then_the_buttons(graph):
    body = "CV\n" + "linha de texto\n" * 120          # over 1024 characters
    app.send_replies("2588", [flow.text(body, flow.REVIEW_BUTTONS)])
    assert [c[1]["type"] for c in graph] == ["text", "interactive"]
    assert graph[1][1]["interactive"]["body"]["text"] == app.WA_TAP


def test_if_buttons_fail_the_text_still_arrives(monkeypatch):
    calls = []

    def post(path, **kw):
        calls.append(kw["json"]["type"])
        return None if kw["json"]["type"] == "interactive" else {}
    monkeypatch.setattr(app, "_graph_post", post)
    app.send_replies("2588", [flow.text("Escolha", flow.REVIEW_BUTTONS)])
    assert calls == ["interactive", "text"]


def test_reading_what_was_tapped():
    read = app.wa_message_text
    assert read({"type": "text", "text": {"body": "oi"}}) == "oi"
    assert read({"type": "interactive", "interactive": {
        "type": "button_reply", "button_reply": {"id": "mais curto", "title": "Mais curto"}}}) == "mais curto"
    assert read({"type": "interactive", "interactive": {
        "type": "list_reply", "list_reply": {"id": "2", "title": "Comparar com vaga"}}}) == "2"
    assert read({"type": "button", "button": {"payload": "menu", "text": "Menu"}}) == "menu"
    assert read({"type": "image", "image": {"id": "1"}}) is None


@pytest.fixture
def hook(client, monkeypatch):
    c, _ = client
    wa_on(monkeypatch)
    handled, texts = [], []
    monkeypatch.setattr(app, "handle_wa_message", lambda to, said: handled.append((to, said)))
    monkeypatch.setattr(app, "wa_send_text", lambda to, body: texts.append((to, body)))
    n = [0]

    def post(message):
        n[0] += 1
        message = dict({"from": "2588", "id": f"wamid.{n[0]}"}, **message)
        wa_post(c, {"entry": [{"changes": [{"value": {"messages": [message]}}]}]})
    return post, handled, texts


def test_a_tap_runs_like_typing_its_command(hook):
    post, handled, texts = hook
    post({"type": "interactive", "interactive": {"type": "list_reply",
                                                 "list_reply": {"id": "2", "title": "Criar CV sem vaga"}}})
    post({"type": "sticker", "sticker": {"id": "9"}})
    assert handled == [("2588", "2")]
    assert texts == [("2588", "Por agora só leio mensagens de texto.")]


def test_too_many_messages_from_one_number(hook, monkeypatch):
    monkeypatch.setattr(app, "WA_RATE_PER_MIN", 3)
    post, handled, texts = hook
    for _ in range(6):
        post({"type": "text", "text": {"body": "oi"}})
    assert len(handled) == 3
    assert texts == [("2588", app.WA_SLOW_DOWN)]        # told once, not on every message
    post_other = {"from": "2589", "type": "text", "text": {"body": "oi"}}
    post(post_other)
    assert handled[-1] == ("2589", "oi")                  # other numbers are not affected


def test_daily_limit(hook, monkeypatch):
    monkeypatch.setattr(app, "WA_RATE_PER_DAY", 2)
    post, handled, texts = hook
    for _ in range(4):
        post({"type": "text", "text": {"body": "oi"}})
    assert len(handled) == 2
    assert texts == [("2588", app.WA_DAY_LIMIT)]


def test_the_website_does_not_get_the_whatsapp_label(client):
    c, _ = client
    c.post("/api/message", json={"text": "oi"})
    r = c.post("/api/message", json={"text": "2"}).json()
    buttons = [x for x in r["replies"] if x["type"] == "text"][-1]["buttons"]
    assert buttons[0] == {"label": "Estudante / recém-formado", "send": "estudante"}


def test_whole_path_hello_to_profile_buttons(client, graph, monkeypatch):
    """Meta sends 'oi', then a tap on 'Criar CV': the menu arrives as a list and
    the profile question as two buttons."""
    c, _ = client
    wa_on(monkeypatch)

    def send(i, message):
        wa_post(c, {"entry": [{"changes": [{"value": {"messages": [
            dict({"from": "25884", "id": f"wamid.p{i}"}, **message)]}}]}]})
    send(1, {"type": "text", "text": {"body": "oi"}})
    send(2, {"type": "interactive", "interactive": {"type": "list_reply",
                                                    "list_reply": {"id": "2", "title": "Criar CV sem vaga"}}})
    kinds = [(call[1]["type"], call[1].get("interactive", {}).get("type")) for call in graph]
    assert kinds == [("interactive", "list"), ("interactive", "button")]
    assert graph[1][1]["interactive"]["body"]["text"] == flow.PROFILE_QUESTION_ALL


def test_webhook_is_closed_without_whatsapp(client, monkeypatch):
    """A website-only deploy: nobody can post fake WhatsApp messages."""
    c, _ = client
    for name in ("WA_TOKEN", "WA_PHONE_ID", "APP_SECRET"):
        monkeypatch.setattr(app, name, "")
    handled = []
    monkeypatch.setattr(app, "handle_wa_message", lambda to, said: handled.append(said))
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "2588", "id": "wamid.z", "type": "text", "text": {"body": "oi"}}]}}]}]}
    assert c.post("/webhook", json=payload).status_code == 404
    wa_on(monkeypatch)
    monkeypatch.setattr(app, "APP_SECRET", "")            # token set, secret forgotten
    assert c.post("/webhook", json=payload).status_code == 404
    assert handled == []


def test_unsigned_or_wrongly_signed_calls_are_refused(client, monkeypatch):
    c, _ = client
    wa_on(monkeypatch)
    handled = []
    monkeypatch.setattr(app, "handle_wa_message", lambda to, said: handled.append(said))
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "2588", "id": "wamid.s", "type": "text", "text": {"body": "oi"}}]}}]}]}
    assert c.post("/webhook", json=payload).status_code == 403
    assert wa_post(c, payload, secret="wrong").status_code == 403
    assert wa_post(c, payload).status_code == 200
    assert handled == ["oi"]
