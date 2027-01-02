"""A fuller CV: follow-up questions, the AI interview by default in the pilot,
and a layout that uses every fact (projects, certificates, grouped skills)."""
import pytest
from fastapi.testclient import TestClient

import flow
import llm
import pdf
import web
import word
from test_payments import paid_mode, run, texts  # noqa: F401

WORKER_START = ["oi", "1", "ja trabalho", "Benjamim Chambule", "84 990 2174, Maputo"]


@pytest.fixture
def follow_ups(monkeypatch):
    monkeypatch.setattr(flow, "ASK_FOLLOW_UPS", True)


# ---------- follow-ups in the 6 questions ----------

def test_worker_gets_a_result_and_an_earlier_job_question(fake_llm, follow_ups, paid_mode):
    state, replies = run(WORKER_START + ["Data Engineer, Vodacom, 2019-2026"])
    assert state["step"] == "cv_more" and texts(replies)[0].startswith("Um resultado concreto")
    assert [b["label"] for b in replies[0]["buttons"]] == ["Saltar"]
    state, replies = run(["Reduzi o tempo dos relatórios de 2 dias para 2 horas"], state)
    assert texts(replies)[0].startswith("Teve outro emprego antes deste?")
    state, replies = run(["Analista de BI, Millennium bim, 2016-2019"], state)
    assert texts(replies)[0].startswith("4/6 ")                       # back to the counted questions
    assert state["answers"]["resultados"].startswith("Reduzi")
    assert state["answers"]["anterior"] == "Analista de BI, Millennium bim, 2016-2019"
    state, _ = run(["Engenharia de Software, UP, 2017", "Python, SQL", "inglês"], state)
    draft = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]["user"]
    assert "resultados: Reduzi o tempo" in draft and "anterior: Analista de BI" in draft


def test_follow_ups_can_be_skipped(fake_llm, follow_ups, paid_mode):
    state, _ = run(WORKER_START + ["Data Engineer, Vodacom, 2019-2026", "saltar"])
    state, replies = run(["não"], state)
    assert texts(replies)[0].startswith("4/6 ") and "resultados" not in state["answers"]


def test_two_jobs_already_given_skip_the_earlier_job_question(fake_llm, follow_ups, paid_mode):
    state, _ = run(WORKER_START + ["Data Engineer, Vodacom, 2019-2026; Analista, BCI, 2016-2019", "saltar"])
    assert state["step"] == "cv_q" and state["q"] == 3


def test_student_gets_only_the_result_question_and_none_without_experience(fake_llm, follow_ups, paid_mode):
    start = ["oi", "1", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM, 3º ano"]
    state, replies = run(start + ["Estágio na KPMG, 2023"])
    assert "nota 17 no trabalho final" in texts(replies)[0]
    state, replies = run(["saltar"], state)
    assert texts(replies)[0].startswith("5/6 ")
    state, replies = run(start + ["nenhuma"])
    assert texts(replies)[0].startswith("5/6 ")


def test_a_nonsense_follow_up_is_asked_again(fake_llm, follow_ups, paid_mode):
    state, _ = run(WORKER_START + ["Data Engineer, Vodacom, 2019-2026"])
    state, replies = run(["asdfgh"], state)
    assert state["step"] == "cv_more" and "resultados" not in state["answers"]
    assert "Saltar" in texts(replies)[0] and "Um resultado concreto" in texts(replies)[0]


def test_follow_ups_come_after_the_tasks_step(fake_llm, follow_ups):
    fake_llm.tasks = {"role": "Data Engineer na Vodacom", "tasks": ["Criei pipelines"], "examples": {}}
    state, replies = run(WORKER_START + ["Data Engineer, Vodacom, 2019-2026"])   # payments off: tasks on
    assert state["step"] == "cv_tasks"
    state, replies = run(["1"], state)
    assert state["step"] == "cv_more" and texts(replies)[0].startswith("Um resultado concreto")


# ---------- the AI interview by default in the pilot ----------

def test_pilot_uses_the_ai_interview_by_default(fake_llm, monkeypatch):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    state, replies = run(["oi", "1", "ja trabalho"])
    assert state["interview"] == "ai" and texts(replies)[0] == "Qual é o seu nome completo?"


def test_with_payments_on_the_free_path_keeps_the_6_questions(fake_llm, monkeypatch, paid_mode):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    state, replies = run(["oi", "1", "ja trabalho"])
    assert state["interview"] == "fixed" and texts(replies)[1].startswith("1/6 ")   # after the Smart hint


def test_landing_copy_follows_the_interview(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    import app
    c = TestClient(app.app, base_url="https://lena.example")
    assert "Responda a 6 perguntas" in c.get("/").text
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    html = c.get("/").text
    assert "Converse com a Lena" in html and "6 perguntas" not in html


# ---------- fuller layout ----------

CV = {"name": "Benjamim Chambule", "contact": "84 990 2174", "summary": "Data Engineer.",
      "experience": [{"title": "Data Engineer", "org": "Vodacom", "dates": "2019 - Presente",
                      "details": ["Reduzi o tempo dos relatórios de 2 dias para 2 horas."]}],
      "education": [], "projects": [{"title": "Plataforma de dados", "org": "Vodacom", "dates": "2023",
                                     "details": ["Migrei os relatórios para a AWS."]}],
      "skills": ["Linguagens: Python, SQL", "Cloud: AWS"], "certifications": ["AWS Certified Data Engineer"],
      "languages": ["Inglês (fluente)"], "extras": []}


def test_grouped_skills_and_certificates_get_a_line_each():
    assert pdf.list_sections(CV) == [("Competências", ["Linguagens: Python, SQL", "Cloud: AWS"]),
                                     ("Certificações", ["AWS Certified Data Engineer"]),
                                     ("Línguas", ["Inglês (fluente)"])]
    assert pdf.list_sections({"skills": ["Excel", "Word"]}) == [("Competências", ["Excel, Word"])]


def test_chat_preview_and_files_show_projects_and_certificates(monkeypatch):
    text = flow.cv_to_text(dict(CV, education_first=False))
    assert "*Projectos*\nPlataforma de dados - Vodacom (2023)" in text
    assert "*Competências*\nLinguagens: Python, SQL\nCloud: AWS" in text
    assert "*Certificações*\nAWS Certified Data Engineer" in text
    html = pdf.render_html(CV)
    assert "<h2>Projectos</h2>" in html and "<p>Cloud: AWS</p>" in html
    import docx, io
    d = docx.Document(io.BytesIO(word.render_docx(CV)))
    paras = [p.text for p in d.paragraphs]
    assert "CERTIFICAÇÕES" in [p.upper() for p in paras] and "Cloud: AWS" in paras and any("Plataforma de dados" in p for p in paras)


def test_grounding_checks_projects_and_certificates():
    cv = {"name": "X", "contact": "", "summary": "", "experience": [], "education": [], "languages": [],
          "extras": [], "skills": [],
          "projects": [{"title": "App", "org": "Google", "dates": "2020", "details": []},
                       {"title": "Pipeline", "org": "", "dates": "2023",
                        "details": ["Processei 5 milhões de linhas.", "Automatizei relatórios."]}],
          "certifications": ["AWS 2024", "Scrum"]}
    out = llm.ground_cv(cv, "projecto pipeline em 2023, automatizei relatorios; certificado scrum")
    assert [p["title"] for p in out["projects"]] == ["Pipeline"]           # Google was never mentioned
    assert out["projects"][0]["details"] == ["Automatizei relatórios."]     # invented number removed
    assert out["certifications"] == ["Scrum"]


def test_prompts_ask_for_the_fuller_layout_and_untranslated_titles(fake_llm):
    llm.draft_cv({"experiencia": "Data Engineer, Vodacom"}, profile="worker")
    llm.revise_cv(dict(CV), "mais formal", {"experiencia": "Data Engineer, Vodacom"}, profile="worker")
    for kind in ("draft_cv", "revise_cv"):
        system = [c for c in fake_llm.calls if c["kind"] == kind][-1]["system"]
        assert "'projects'" in system and "'certifications'" in system and "Não traduzas cargos" in system
    assert "2 a 3 frases" in [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]["system"]
