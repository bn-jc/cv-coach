"""Editable CV as a Word file: the document itself, the chat command, delivery."""
import io

import docx
import pytest
from fastapi.testclient import TestClient

import flow
import pdf
import web
import word
from conftest import FAKE_CV

ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 3º ano",
           "Estágio na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]


def paragraphs(data):
    return [(p.style.name, p.text) for p in docx.Document(io.BytesIO(data)).paragraphs]


# ---------- the document ----------

@pytest.mark.parametrize("layout", list(pdf.LAYOUTS))
def test_docx_has_the_cv_in_pdf_order(layout):
    data = word.render_docx(FAKE_CV, layout)
    assert data[:2] == b"PK"                                   # a real .docx (zip)
    paras = paragraphs(data)
    assert paras[0] == ("Title", "Ana Machava")
    headings = [t.lower() for s, t in paras if s == "Heading 1"]
    assert headings == ["perfil", "formação", "experiência", "competências", "línguas"]
    texts = [t for _, t in paras]
    assert "Licenciatura em Contabilidade, UEM | 2019-2023" in texts
    assert "Apoiei auditorias" in texts
    assert not docx.Document(io.BytesIO(data)).tables          # ATS-friendly: no tables


def test_layouts_look_different():
    classic = docx.Document(io.BytesIO(word.render_docx(FAKE_CV, "classico")))
    modern = docx.Document(io.BytesIO(word.render_docx(FAKE_CV, "moderno")))
    assert "FORMAÇÃO" in [p.text for p in classic.paragraphs]
    assert "Formação" in [p.text for p in modern.paragraphs]
    assert str(modern.styles["Heading 1"].font.color.rgb) == "0F5C6E"
    small = docx.Document(io.BytesIO(word.render_docx(FAKE_CV, "compacto")))
    assert small.styles["Normal"].font.size < classic.styles["Normal"].font.size


def test_docx_metadata_names_the_student_not_the_library():
    props = docx.Document(io.BytesIO(word.render_docx(FAKE_CV))).core_properties
    assert props.author == "Ana Machava" and props.title == "CV - Ana Machava"
    assert "python-docx" not in (props.comments + props.last_modified_by)


def test_filename_and_type():
    assert word.filename(FAKE_CV) == "CV_Ana_Machava.docx"
    assert word.mime_for("CV_Ana.docx") == word.DOCX_MIME
    assert word.mime_for("CV_Ana.pdf") == "application/pdf"


# ---------- in the chat ----------

def make_cv(fake_llm):
    state = None
    for m in ["oi", "2", "estudante"] + ANSWERS + ["ok", "moderno"]:
        state, replies = flow.handle(state, m)
    return state, replies


def test_word_is_the_default_and_pdf_offers_word_back(fake_llm, monkeypatch):
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    state, replies = make_cv(fake_llm)                         # ok + Moderno: Word first
    doc = next(r for r in replies if r["type"] == "document")
    assert doc["filename"].endswith(".docx")
    buttons = [b["send"] for r in replies if r["type"] == "text" for b in r.get("buttons") or []]
    assert buttons[0] == "pdf"
    state, replies = flow.handle(state, "pdf")
    assert next(r for r in replies if r["type"] == "document")["filename"].endswith(".pdf")
    buttons = [b["send"] for r in replies if r["type"] == "text" for b in r.get("buttons") or []]
    assert buttons[0] == "word"
    state, replies = flow.handle(state, "word")
    doc = next(r for r in replies if r["type"] == "document")
    assert doc["filename"] == "CV_Ana_Machava.docx" and doc["bytes"][:2] == b"PK"
    assert {"type": "event", "name": "docx_sent"} in replies
    assert "Formação" in [t for _, t in paragraphs(doc["bytes"])]   # the chosen layout: Moderno
    assert state["step"] == "menu"


@pytest.mark.parametrize("message", ["word", "Word", "wrod", "em word", "versão editável", "quero em word pf"])
def test_word_is_understood_however_it_is_typed(fake_llm, monkeypatch, message):
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    state, _ = make_cv(fake_llm)
    _, replies = flow.handle(state, message)
    assert any(r["type"] == "document" and r["filename"].endswith(".docx") for r in replies)


def test_word_without_a_cv_asks_for_one(fake_llm):
    state, _ = flow.handle(None, "oi")
    state, replies = flow.handle(state, "word")
    assert "Primeiro preciso do seu CV" in replies[0]["body"]
    assert not any(r["type"] == "document" for r in replies)


def test_word_typed_as_a_cv_answer_is_an_answer(fake_llm):
    state = None
    for m in ["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Lic", "nenhuma"]:
        state, _ = flow.handle(state, m)
    state, replies = flow.handle(state, "Word")                # question 5: skills
    assert state["answers"]["competencias"] == "Word"
    assert not any(r["type"] == "document" for r in replies)


# ---------- delivery ----------

@pytest.fixture
def site(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    web._pdfs.clear()
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    return app, TestClient(app.app, base_url="https://testserver")


def test_website_download_is_a_word_file_and_is_counted(site):
    app, c = site
    for m in ["oi", "2", "estudante"] + ANSWERS + ["ok"]:
        c.post("/api/message", json={"text": m})
    replies = c.post("/api/message", json={"text": "classico"}).json()["replies"]   # Word by default
    doc = next(r for r in replies if r["type"] == "document")
    assert doc["filename"].endswith(".docx")
    r = c.get(doc["url"])
    assert r.status_code == 200 and r.headers["content-type"] == word.DOCX_MIME
    assert 'filename="CV_Ana_Machava.docx"' in r.headers["content-disposition"]
    stats = c.get("/stats", headers={"Authorization": "Bearer secret"}).json()
    assert stats["totals"]["docx_sent"] == 1 and stats["by_channel"]["web"]["docx_sent"] == 1


def test_whatsapp_uploads_the_word_type(site, monkeypatch):
    app, _ = site
    calls = []
    monkeypatch.setattr(app, "_graph_post", lambda path, **kw: calls.append((path, kw)) or {"id": "m1"})
    app.wa_send_document("258840000000", b"PK..", "CV_Ana.docx")
    upload = calls[0][1]
    assert upload["data"]["type"] == word.DOCX_MIME and upload["files"]["file"][2] == word.DOCX_MIME
    assert calls[1][1]["json"]["document"]["filename"] == "CV_Ana.docx"
