"""Lena is for everyone, students first: one question picks the question set,
the CV order and how the AI writes."""
import io

import docx
import pytest

import flow
import llm
import pdf
import word
from conftest import FAKE_CV

STUDENT = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 3º ano",
           "Estágio na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]
WORKER = ["Carlos Sitoe", "84 765 4321, Beira", "Contabilista, Mcel, 2019-2024; Auditor, KPMG Moçambique, 2023",
          "Licenciatura em Contabilidade, UEM, 2015", "Excel, Primavera, gestão de equipas", "Português, inglês"]


def run(messages, state=None):
    replies = []
    for m in messages:
        state, replies = flow.handle(state, m)
    return state, replies


def texts(replies):
    return [r["body"] for r in replies if r["type"] == "text"]


def test_criar_cv_asks_student_or_worker_first(fake_llm):
    state, replies = run(["oi", "2"])
    assert state["step"] == "cv_profile"
    assert texts(replies) == [flow.PROFILE_QUESTION_ALL]                  # no vacancy: practical jobs too
    assert [b["send"] for b in replies[0]["buttons"]] == ["estudante", "ja trabalho", "oficio"]


@pytest.mark.parametrize("answer,profile", [
    ("estudante", "student"), ("Estudante / recém-formado", "student"), ("sou estudante", "student"),
    ("recém-formada", "student"), ("finalista", "student"), ("1", "student"),
    ("ja trabalho", "worker"), ("Já trabalho", "worker"), ("trabalho", "worker"),
    ("tenho experiência", "worker"), ("profissional", "worker"), ("2", "worker"),
])
def test_profile_answers_are_understood(fake_llm, answer, profile):
    state, replies = run(["oi", "2", answer])
    assert state["profile"] == profile and state["step"] == "cv_q"
    assert {"type": "event", "name": f"profile_{profile}"} in replies


def test_unclear_answer_asks_again_with_buttons(fake_llm):
    state, replies = run(["oi", "2", "Carlos Sitoe"])
    assert state["step"] == "cv_profile"
    assert "estudante" in texts(replies)[0] and replies[0]["buttons"] == flow.PROFILE_BUTTONS + [flow.B_TRADE]


def test_worker_gets_job_questions_first(fake_llm):
    state, replies = run(["oi", "2", "ja trabalho"])
    asked = [texts(replies)[0]]
    for a in WORKER[:-1]:
        state, replies = flow.handle(state, a)
        asked.append(texts(replies)[0])
    assert [q[:3] for q in asked] == ["1/6", "2/6", "3/6", "4/6", "5/6", "6/6"]
    assert asked[2].startswith("3/6 Experiência: empregos") and asked[3].startswith("4/6 Formação")
    state, _ = flow.handle(state, WORKER[-1])
    assert state["answers"]["experiencia"].startswith("Contabilista, Mcel")
    assert state["answers"]["formacao"].startswith("Licenciatura")


def test_worker_cv_puts_experience_first_everywhere(fake_llm):
    state, replies = run(["oi", "2", "ja trabalho"] + WORKER)
    cv = state["cv"]
    assert cv["education_first"] is False
    preview = texts(replies)[0]
    assert preview.index("*Experiência*") < preview.index("*Formação*")
    html = pdf.render_html(cv)
    assert html.index(">Experiência<") < html.index(">Formação<")
    headings = [p.text.lower() for p in docx.Document(io.BytesIO(word.render_docx(cv))).paragraphs
                if p.style.name == "Heading 1"]
    assert headings.index("experiência") < headings.index("formação")


def test_student_cv_keeps_education_first(fake_llm):
    state, replies = run(["oi", "2", "estudante"] + STUDENT)
    assert state["cv"]["education_first"] is True
    preview = texts(replies)[0]
    assert preview.index("*Formação*") < preview.index("*Experiência*")


def test_order_survives_an_edit(fake_llm):
    state, _ = run(["oi", "2", "ja trabalho"] + WORKER + ["mais curto"])
    assert state["cv"]["education_first"] is False
    # the edit request sends only CV content to the AI, not the order flag
    assert '"education_first"' not in fake_llm.calls[-1]["user"]


def test_ai_writes_for_the_profile(fake_llm):
    state, _ = run(["oi", "2", "ja trabalho"] + WORKER)
    draft = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]["system"]
    assert "já trabalha" in draft and "trabalho final" not in draft
    state, _ = run(["menu", "3", "Procuramos contabilista sénior com 5 anos de experiência em Primavera e Excel."], state)
    letter = [c for c in fake_llm.calls if c["kind"] == "cover_letter"][-1]["system"]
    assert "experiência profissional" in letter and "pouca experiência" not in letter
    run(["menu", "4", "estágio em contabilidade"], state)
    questions = [c for c in fake_llm.calls if c["kind"] == "interview_questions"][-1]["system"]
    assert "alguém com experiência profissional" in questions


def test_student_is_the_default_for_older_conversations(fake_llm):
    # A conversation saved before the profile question existed has no profile.
    state = {"step": "menu", "cv": dict(FAKE_CV)}
    run(["4", "estágio em contabilidade"], state)
    questions = [c for c in fake_llm.calls if c["kind"] == "interview_questions"][-1]["system"]
    assert "estudante ou recém-formado" in questions
    assert pdf.sections(FAKE_CV)[0] == ("Formação", "education")


def test_base_rules_cover_everyone_students_first():
    assert "sobretudo estudantes e recém-formados, mas também quem já trabalha" in llm.BASE_RULES


def test_stats_count_profiles(tmp_path, fake_llm):
    import db
    conn = db.connect(str(tmp_path / "s.db"))
    for name in ["profile_student", "profile_student", "profile_worker"]:
        db.log_event(conn, "k", name)
    assert db.stats(conn)["profiles"] == {"student": 2, "worker": 1}
