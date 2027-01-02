"""Manual M-Pesa / e-Mola payments: the free part, the paid package, the code,
the owner's confirmation on /painel, and what is stored."""
import pytest
from fastapi.testclient import TestClient

import flow
import payments
import pdf
import web
import word

ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 3º ano",
           "Estágio na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]
AD = ("Procuramos Contabilista Júnior em Maputo. Requisitos: Licenciatura em "
      "Contabilidade, Excel avançado, Python e SQL.")
OWNER = {"Authorization": "Bearer secret"}


@pytest.fixture
def paid_mode(monkeypatch):
    monkeypatch.setattr(payments, "MPESA", "84 111 2222")
    monkeypatch.setattr(payments, "EMOLA", "86 333 4444")
    monkeypatch.setattr(payments, "NAME", "Lena Pilot")
    monkeypatch.setattr(payments, "PRICE_MT", 150)
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    monkeypatch.setattr(word, "render_docx", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"PK-fake")


def run(messages, state=None):
    replies = []
    for m in messages:
        state, replies = flow.handle(state, m)
    return state, replies


def texts(replies):
    return [r["body"] for r in replies if r["type"] == "text"]


def docs(replies):
    return [r for r in replies if r["type"] == "document"]


# ---------- the flow ----------

def test_payments_are_off_without_a_number(fake_llm, monkeypatch):
    monkeypatch.setattr(payments, "MPESA", "")
    monkeypatch.setattr(payments, "EMOLA", "")
    monkeypatch.setattr(word, "render_docx", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"PK-fake")
    _, replies = run(["oi", "1", "estudante"] + ANSWERS + ["ok", "1"])
    assert docs(replies)                                   # free, as before


def test_cv_in_the_chat_and_job_comparison_stay_free(fake_llm, paid_mode):
    state, replies = run(["oi", "1", "estudante"] + ANSWERS)
    assert "*Ana Machava*" in texts(replies)[0]           # the CV preview
    state, replies = run(["mais curto"], state)
    assert "Revisto" in texts(replies)[0]                  # edits are free
    state, replies = run(["menu", "2", AD], state)
    assert "Cumpre" in texts(replies)[0]                   # comparison is free


@pytest.mark.parametrize("ask", [["ok"], ["menu", "word"], ["menu", "pdf"], ["menu", "3"], ["menu", "4"]])
def test_files_letter_and_interview_ask_for_payment(fake_llm, paid_mode, ask):
    state, _ = run(["oi", "1", "estudante"] + ANSWERS)
    state, replies = run(ask, state)
    assert not docs(replies)
    body = texts(replies)[0]
    assert "150 MT" in body and "84 111 2222" in body and "86 333 4444" in body and "Lena Pilot" in body
    assert state["pay_ref"] in body and state["pay_ref"].startswith("LENA-")
    assert state["step"] == "pay_code"


def test_the_reference_stays_the_same(fake_llm, paid_mode):
    state, _ = run(["oi", "1", "estudante"] + ANSWERS + ["ok"])
    ref = state["pay_ref"]
    state, _ = run(["menu", "3"], state)
    assert state["pay_ref"] == ref


def test_code_is_checked_and_recorded_as_pending(fake_llm, paid_mode):
    state, _ = run(["oi", "1", "estudante"] + ANSWERS + ["ok"])
    state, replies = flow.handle(state, "obrigada")
    assert "não parece um código" in texts(replies)[0] and state["step"] == "pay_code"
    state, replies = flow.handle(state, " 9c24 abcdef ")
    pay = [r for r in replies if r["type"] == "payment"]
    assert pay == [{"type": "payment", "ref": state["pay_ref"], "code": "9C24ABCDEF",
                    "plan": "package", "amount": 150}]
    assert {"type": "event", "name": "payment_submitted"} in replies
    assert state["pay_status"] == "pending" and state["step"] == "menu"
    state, replies = flow.handle(state, "word")             # not confirmed yet
    assert "está a ser confirmado" in texts(replies)[0] and not docs(replies)


@pytest.mark.parametrize("typed,code", [
    ("9C24ABCDEF", "9C24ABCDEF"), ("código: 9c24abcdef", "9C24ABCDEF"),
    ("PP231011.1234.A12345", "PP231011.1234.A12345"), ("ok", None), ("ABCDEFGH", None), ("123", None),
])
def test_transaction_codes(typed, code):
    assert payments.clean_code(typed) == code


# ---------- through the app: confirm, reject, unlock ----------

@pytest.fixture
def site(tmp_path, monkeypatch, fake_llm, paid_mode):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    web._pdfs.clear()
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    return app, db, TestClient(app.app, base_url="https://testserver")


def say(c, t):
    return c.post("/api/message", json={"text": t}).json()["replies"]


def pay(c):
    for m in ["oi", "1", "estudante"] + ANSWERS + ["ok"]:
        replies = say(c, m)
    ref = next(w for w in replies[0]["body"].split() if w.strip("*").startswith("LENA-")).strip("*.,")
    say(c, "9C24ABCDEF")
    return ref


def test_owner_confirms_and_the_next_message_unlocks(site):
    app, db, c = site
    ref = pay(c)
    listed = c.get("/api/payments", headers=OWNER).json()
    assert listed["enabled"] is True and listed["price_mt"] == 150
    assert [(p["ref"], p["code"], p["amount"], p["status"]) for p in listed["payments"]] == \
        [(ref, "9C24ABCDEF", 150, "pending")]
    assert c.post(f"/api/payments/{ref}", json={"action": "confirm"}, headers=OWNER).json()["status"] == "confirmed"
    replies = say(c, "word")
    assert replies[0]["body"].startswith("✅ Pagamento confirmado")
    assert "Escolha o modelo" in replies[1]["body"]        # first file: pick a layout
    replies = say(c, "1")
    assert [r["filename"] for r in replies if r["type"] == "document"] == ["CV_Ana_Machava.docx"]
    stats = c.get("/stats", headers=OWNER).json()
    assert stats["payments"] == {"pending": 0, "confirmed": 1, "rejected": 0, "revenue_mt": 150,
                                 "smart_confirmed": 0}
    assert stats["totals"]["payment_submitted"] == 1


def test_rejected_code_asks_again_and_a_new_code_is_pending(site):
    app, db, c = site
    ref = pay(c)
    c.post(f"/api/payments/{ref}", json={"action": "reject"}, headers=OWNER)
    body = say(c, "word")[0]["body"]
    assert "Não conseguimos confirmar o código 9C24ABCDEF" in body and ref in body
    say(c, "8B13XYZ987")
    p = c.get("/api/payments", headers=OWNER).json()["payments"]
    assert [(x["code"], x["status"]) for x in p] == [("8B13XYZ987", "pending")]


def test_test_payments_unlock_but_are_not_revenue(site):
    app, db, c = site
    ref = pay(c)
    c.post(f"/api/payments/{ref}", json={"action": "test"}, headers=OWNER)
    assert say(c, "word")[0]["body"].startswith("✅")
    assert c.get("/stats", headers=OWNER).json()["payments"]["revenue_mt"] == 0


def test_payment_endpoints_need_the_owner_token(site):
    app, db, c = site
    ref = pay(c)
    assert c.get("/api/payments").status_code == 401
    assert c.post(f"/api/payments/{ref}", json={"action": "confirm"}).status_code == 401
    assert c.post(f"/api/payments/{ref}", json={"action": "confirm"},
                  headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post("/api/payments/LENA-NOPE1", json={"action": "confirm"}, headers=OWNER).status_code == 404
    assert c.post(f"/api/payments/{ref}", json={"action": "free"}, headers=OWNER).status_code == 400


def test_deleting_data_keeps_the_books_but_not_the_link(site):
    app, db, c = site
    ref = pay(c)
    c.post(f"/api/payments/{ref}", json={"action": "confirm"}, headers=OWNER)
    say(c, "apagar os meus dados")
    say(c, "sim")
    conn = db.connect()
    row = conn.execute("SELECT user_key, amount, status FROM payments WHERE ref=?", (ref,)).fetchone()
    assert row["user_key"] is None and row["amount"] == 150 and row["status"] == "confirmed"


def test_what_is_stored_about_a_payment(site):
    app, db, c = site
    pay(c)
    conn = db.connect()
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(payments)")}
    assert cols == {"ref", "user_key", "amount", "code", "status", "channel", "created", "updated", "plan"}
