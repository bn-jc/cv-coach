"""After the first draft: quick taps for what the CV lacks (dates, school,
languages, more tasks), each skippable; answers go in without an AI rewrite."""
import flow
import llm

XIKALA = {"name": "Xikala Vito", "contact": "84 123 4567 | Maputo",
          "summary": "Programador na Vodacom, licenciado em Informática.",
          "experience": [{"title": "Programador", "org": "Vodacom", "dates": "Até hoje",
                          "details": ["Desenvolvi funcionalidades para aplicações internas.",
                                      "Corrigi erros reportados pelos utilizadores."]}],
          "education": [{"title": "Licenciatura em Informática", "org": "", "dates": "", "details": []}],
          "projects": [], "skills": ["Integração de APIs"], "certifications": [], "languages": [], "extras": []}


def _draft(monkeypatch, fake_llm, smart=True, thin=False):
    monkeypatch.setattr(flow, "FILL_GAPS", True)
    monkeypatch.setattr(flow.pdf, "is_thin", lambda cv, *a, **k: thin)
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: {**XIKALA, "experience": [dict(XIKALA["experience"][0])],
                                                         "education": [dict(XIKALA["education"][0])]})
    fake_llm.tasks = {"role": "Programador", "tasks": ["Corrigi erros reportados pelos utilizadores.",
                                                       "Revi código de colegas.", "Automatizei testes."],
                      "examples": {}}
    state = {"step": "cv_q", "answers": {"nome": "Xikala Vito", "experiencia": "Programador na Vodacom"},
             "smart": smart, "profile": "worker"}
    return flow._draft(state)


def test_a_thin_cv_gets_quick_questions_before_it_is_shown(monkeypatch, fake_llm):
    state, replies = _draft(monkeypatch, fake_llm)
    assert state["step"] == "cv_fill"
    assert [g["key"] for g in state["fill"]] == ["datas", "escola", "linguas", "tarefas"]
    assert replies[0]["body"].startswith("O CV está quase pronto, mas ainda tem espaço.")
    assert "Em que anos trabalhou como Programador na Vodacom?" in replies[0]["body"]
    assert any(p["label"].startswith("Desde ") for p in replies[0]["pick"])


def test_answers_go_into_the_cv_and_skips_are_fine(monkeypatch, fake_llm):
    state, _ = _draft(monkeypatch, fake_llm)
    state, replies = flow.handle(state, "Desde 2021")
    assert state["cv"]["experience"][0]["dates"] == "2021 – presente"
    state, replies = flow.handle(state, "UEM, 2020")
    assert state["cv"]["education"][0]["org"] == "UEM" and state["cv"]["education"][0]["dates"] == "2020"
    state, replies = flow.handle(state, "saltar")
    assert state["cv"]["languages"] == []
    # more tasks: the ones already in the CV are not offered again
    labels = [p["label"] for p in replies[0]["pick"]]
    assert labels == ["Revi código de colegas.", "Automatizei testes."]
    state, replies = flow.handle(state, "1 2")
    assert state["step"] == "cv_review"
    assert state["cv"]["experience"][0]["details"][-2:] == ["Revi código de colegas.", "Automatizei testes."]
    assert "mais_tarefas" in state["answers"] and "onde_estudou" in state["answers"]


def test_a_full_cv_goes_straight_to_the_review(monkeypatch, fake_llm):
    monkeypatch.setattr(flow, "FILL_GAPS", True)
    full = {**XIKALA, "experience": [{**XIKALA["experience"][0], "dates": "2019 – presente",
                                      "details": ["a.", "b.", "c.", "d.", "e."]}],
            "education": [{"title": "Licenciatura", "org": "UEM", "dates": "2018", "details": []}],
            "languages": ["Português"]}
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: full)
    monkeypatch.setattr(flow.pdf, "is_thin", lambda cv, *a, **k: False)
    state, _ = flow._draft({"step": "cv_q", "answers": {"nome": "X"}, "smart": True})
    assert state["step"] == "cv_review"


def test_a_cv_under_half_a_page_gets_one_fuller_pass(monkeypatch, fake_llm):
    state, _ = _draft(monkeypatch, fake_llm, thin=True)
    for answer in ("saltar", "saltar", "saltar", "saltar"):
        state, replies = flow.handle(state, answer)
    assert state["step"] == "cv_review"
    fuller = [c for c in fake_llm.calls if c["kind"] == "revise_cv"]
    assert len(fuller) == 1 and "Versão MÉDIA" in fuller[0]["user"]


def test_the_thin_check_measures_the_page():
    import pytest
    pytest.importorskip("weasyprint")
    import pdf
    assert pdf.is_thin(XIKALA) is True
    long_ = {**XIKALA, "experience": [{**XIKALA["experience"][0], "details": ["Uma frase bastante longa sobre o trabalho "
                                       "feito na empresa, explicando como e para quê, com vinte palavras ou mais."] * 30}]}
    assert pdf.is_thin(long_) is False
