"""Conversation flow tests. The LLM is always mocked (see conftest.FakeLLM)."""
import copy

import pytest

import flow
import llm
import pdf
import word

AD = ("Procuramos Contabilista Júnior em Maputo. Requisitos: Licenciatura em "
      "Contabilidade, Excel avançado, Python e SQL.")
REAL_RENDER_PDF = pdf.render_pdf
ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio de auditoria na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]


@pytest.fixture(autouse=True)
def fake_pdf(monkeypatch):
    """Records the layout each PDF was rendered with."""
    rendered = []

    def render(cv, layout=pdf.DEFAULT_LAYOUT):
        rendered.append(layout)
        return b"%PDF-fake"
    monkeypatch.setattr(pdf, "render_pdf", render)
    return rendered


@pytest.fixture(autouse=True)
def fake_word(monkeypatch):
    """Records the layout each Word file was made with."""
    made = []

    def render(cv, layout=pdf.DEFAULT_LAYOUT):
        made.append(layout)
        return b"PK-fake-docx"
    monkeypatch.setattr(word, "render_docx", render)
    return made


def run(messages, state=None):
    """Send messages in order; return final state and the replies to the last one."""
    replies = []
    for m in messages:
        state, replies = flow.handle(state, m)
    return state, replies


def texts(replies):
    return [r["body"] for r in replies if r["type"] == "text"]


def events(replies):
    return [r["name"] for r in replies if r["type"] == "event"]


def build_cv(fake_llm):
    return run(["oi", "2", "estudante"] + ANSWERS)


# ---------- menu and global commands ----------

def test_new_user_gets_menu(fake_llm):
    state, replies = flow.handle({}, "qualquer coisa")
    assert state["step"] == "menu"
    assert "1 Candidatar a uma vaga" in texts(replies)[0] and "2 Criar CV sem vaga" in texts(replies)[0]


@pytest.mark.parametrize("cmd", ["menu", "Oi", "  MENU  ", "olá"])
def test_menu_from_any_step(fake_llm, cmd):
    state, _ = run(["oi", "2", "estudante", "Ana Machava"])
    state, replies = flow.handle(state, cmd)
    assert state["step"] == "menu"


def test_unknown_menu_choice(fake_llm):
    state, replies = run(["oi", "9"])
    assert state["step"] == "menu"
    assert "Não percebi" in texts(replies)[0]


def test_blank_message_not_sent_to_llm(fake_llm):
    state, _ = run(["oi", "4", "estágio em contabilidade"])
    n = len(fake_llm.calls)
    state, replies = flow.handle(state, "   ")
    assert len(fake_llm.calls) == n
    assert state["step"] == "interview" and state["iq"] == 0


# ---------- 1. CV builder, edits, PDF ----------

def test_cv_builder_asks_six_questions_then_drafts(fake_llm):
    state, replies = run(["oi", "2", "estudante"])
    asked = [texts(replies)[0]]
    for a in ANSWERS[:-1]:
        state, replies = flow.handle(state, a)
        asked.append(texts(replies)[0])
    assert [q[:3] for q in asked] == ["1/6", "2/6", "3/6", "4/6", "5/6", "6/6"]
    assert fake_llm.count(llm.CV_SCHEMA) == 0
    state, replies = flow.handle(state, ANSWERS[-1])
    assert fake_llm.count(llm.CV_SCHEMA) == 1
    assert state["step"] == "cv_review"
    assert "*Ana Machava*" in texts(replies)[0]
    assert "está bom" in texts(replies)[1]
    assert events(replies) == ["cv_completed"]
    assert state["answers"]["nome"] == "Ana Machava"


def test_ok_asks_for_layout_then_sends_word(fake_llm, fake_pdf, fake_word):
    state, _ = build_cv(fake_llm)
    state, replies = flow.handle(state, "OK")
    assert state["step"] == "cv_layout"
    prompt = texts(replies)[0]
    assert "1 Clássico" in prompt and "2 Moderno" in prompt and "3 Compacto" in prompt
    assert not [r for r in replies if r["type"] == "document"]

    state, replies = flow.handle(state, "2")
    docs = [r for r in replies if r["type"] == "document"]
    assert docs == [{"type": "document", "bytes": b"PK-fake-docx", "filename": "CV_Ana_Machava.docx"}]
    assert fake_word == ["moderno"] and fake_pdf == []           # Word is the default
    assert "Word (modelo Moderno)" in texts(replies)[0] and "*PDF*" in texts(replies)[0]
    assert state["step"] == "menu" and state["layout"] == "moderno"
    assert events(replies) == ["docx_sent", "layout_moderno"]

    state, replies = flow.handle(state, "pdf")                    # PDF on request, same layout
    docs = [r for r in replies if r["type"] == "document"]
    assert docs == [{"type": "document", "bytes": b"%PDF-fake", "filename": "CV_Ana_Machava.pdf"}]
    assert fake_pdf == ["moderno"]
    assert events(replies) == ["pdf_sent"]


def test_pdf_asked_before_the_layout_comes_after_it(fake_llm, fake_pdf, fake_word):
    state, _ = build_cv(fake_llm)
    state, replies = flow.handle(state, "pdf")                    # at review: wants the PDF
    assert state["step"] == "cv_layout"
    state, replies = flow.handle(state, "3")
    assert fake_pdf == ["compacto"] and fake_word == []


@pytest.mark.parametrize("answer,layout", [
    ("1", "classico"), ("3", "compacto"), ("Clássico", "classico"), ("COMPACTO", "compacto"),
    ("ok", "classico"),   # OK keeps the default
])
def test_layout_choice_by_number_or_name(fake_llm, fake_word, answer, layout):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", answer], state)
    assert fake_word == [layout]


def test_invalid_layout_choice_asks_again(fake_llm, fake_pdf, fake_word):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", "7"], state)
    assert state["step"] == "cv_layout" and fake_pdf == [] and fake_word == []


def test_pdf_command_from_menu_reuses_layout(fake_llm, fake_pdf, fake_word):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", "3", "menu"], state)
    state, replies = flow.handle(state, "pdf")
    assert any(r["type"] == "document" for r in replies)
    assert fake_word == ["compacto"] and fake_pdf == ["compacto"]


def test_modelo_command_switches_layout(fake_llm, fake_word):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", "1"], state)
    calls_before = len(fake_llm.calls)
    state, replies = flow.handle(state, "modelo")
    assert state["step"] == "cv_layout"
    state, replies = flow.handle(state, "2")
    assert fake_word == ["classico", "moderno"]
    assert len(fake_llm.calls) == calls_before   # switching layouts never calls the LLM


def test_modelo_after_pdf_resends_a_pdf(fake_llm, fake_pdf, fake_word):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", "1", "pdf", "modelo", "2"], state)
    assert fake_word == ["classico"] and fake_pdf == ["classico", "moderno"]


def test_modelo_without_cv_is_not_a_command(fake_llm):
    state, replies = run(["oi", "modelo"])
    assert state["step"] == "menu"
    assert "Não percebi" in texts(replies)[0]


def test_layout_kept_after_editing(fake_llm, fake_word):
    state, _ = build_cv(fake_llm)
    state, _ = run(["ok", "2", "menu", "2", "estudante"] + ANSWERS, state)   # build a new CV
    state, replies = flow.handle(state, "ok")
    assert any(r["type"] == "document" for r in replies)
    assert fake_word == ["moderno", "moderno"]


def test_edit_request_regenerates_before_pdf(fake_llm):
    state, _ = build_cv(fake_llm)
    state, replies = flow.handle(state, "mais curto")
    assert state["step"] == "cv_review"
    assert "Revisto: Versão CURTA" in texts(replies)[0]
    assert events(replies) == ["cv_edited"]
    state, replies = flow.handle(state, "mais formal")
    state, replies = flow.handle(state, "destacar Excel")
    assert state["edits"] == ["mais formal", "destacar Excel"]      # a length is not kept as a fact
    # earlier requests are passed to the model as user-given facts
    assert "mais formal" in fake_llm.calls[-1]["user"]
    state, replies = run(["ok", "1"], state)
    assert any(r["type"] == "document" for r in replies)


@pytest.mark.parametrize("layout", list(pdf.LAYOUTS))
def test_real_pdf_each_layout_is_one_page_with_text(layout):
    pytest.importorskip("weasyprint")
    from conftest import FAKE_CV
    from weasyprint import HTML
    data = REAL_RENDER_PDF(FAKE_CV, layout)
    assert data.startswith(b"%PDF")
    html = pdf.render_html(FAKE_CV, layout=layout)
    assert f"layouts/{layout}" not in html and "<table" not in html and "<img" not in html
    assert len(HTML(string=html).render().pages) == 1
    long_cv = copy.deepcopy(FAKE_CV)
    long_cv["experience"] = [dict(FAKE_CV["experience"][0], details=["detalhe longo " * 20] * 8)] * 6
    with pytest.raises(pdf.TooLong):
        REAL_RENDER_PDF(long_cv, layout)


def test_compacto_fits_more_than_classico():
    # 9 entries: too long for Clássico even at 9pt, still one page in Compacto.
    pytest.importorskip("weasyprint")
    from conftest import FAKE_CV
    cv = copy.deepcopy(FAKE_CV)
    cv["experience"] = [dict(FAKE_CV["experience"][0], details=["Apoiei auditorias a clientes do sector bancário"] * 4)] * 9
    with pytest.raises(pdf.TooLong):
        REAL_RENDER_PDF(cv, "classico")
    assert REAL_RENDER_PDF(cv, "compacto").startswith(b"%PDF")


def test_unknown_layout_falls_back_to_default():
    from conftest import FAKE_CV
    assert pdf.render_html(FAKE_CV, layout="../../etc/passwd") == pdf.render_html(FAKE_CV)


def test_too_long_suggests_compacto_then_mais_curto(fake_llm, monkeypatch):
    state, _ = build_cv(fake_llm)

    def too_long(cv, layout=pdf.DEFAULT_LAYOUT):
        raise pdf.TooLong()
    monkeypatch.setattr(pdf, "render_pdf", too_long)
    state, replies = run(["ok", "1"], state)                 # Word has no one-page limit
    assert any(r["type"] == "document" for r in replies)
    state, replies = flow.handle(state, "pdf")
    assert state["step"] == "cv_layout"
    assert "*3*" in texts(replies)[0] and "mais curto" in texts(replies)[0]
    state, replies = flow.handle(state, "3")                 # Compacto doesn't fit either
    assert state["step"] == "cv_review"
    assert "mais curto" in texts(replies)[0]


def test_mais_curto_from_layout_step_edits_the_cv(fake_llm, monkeypatch):
    state, _ = build_cv(fake_llm)
    state, _ = flow.handle(state, "ok")                      # at the layout question
    state, replies = flow.handle(state, "mais curto")
    assert state["step"] == "cv_review"
    assert "Revisto: Versão CURTA" in texts(replies)[0]


def test_llm_failure_on_last_answer_can_be_retried(fake_llm):
    state, _ = run(["oi", "2", "estudante"] + ANSWERS[:-1])
    fake_llm.fail = True
    state, replies = flow.handle(state, ANSWERS[-1])
    assert texts(replies) == [flow.ERROR_MSG]
    assert state["step"] == "cv_q" and state["q"] == 5
    fake_llm.fail = False
    state, replies = flow.handle(state, ANSWERS[-1])
    assert state["step"] == "cv_review"


def test_grounding_removes_invented_facts(fake_llm, monkeypatch):
    invented = {
        "name": "Ana", "contact": "", "summary": "Tem 5 anos de experiência. Dedicada.",
        "experience": [
            {"title": "Estagiária", "org": "KPMG Moçambique", "dates": "2023", "details": []},
            {"title": "Gestora", "org": "Deloitte", "dates": "2018-2020", "details": []}],
        "education": [{"title": "Licenciatura", "org": "UEM", "dates": "2019-2024", "details": []}],
        "skills": ["Excel"], "languages": [], "extras": ["Certificado ACCA 2021"]}
    monkeypatch.setattr(llm, "_call", lambda *a, **k: copy.deepcopy(invented))
    state, replies = run(["oi", "2", "estudante"] + ANSWERS)
    cv = state["cv"]
    assert [e["org"] for e in cv["experience"]] == ["KPMG Moçambique"]
    assert cv["education"][0]["dates"] == ""          # 2024 never given
    assert cv["summary"] == "Dedicada."
    assert cv["extras"] == []


# ---------- 2. Gap report ----------

def test_gap_report_after_cv(fake_llm):
    fake_llm.judge = lambda user: [
        {"requirement": r, "status": s, "reason": "", "course_ids": ids}
        for r, s, ids in [("Licenciatura em Contabilidade", "matched", []),
                          ("Excel avançado", "partial", ["coursera-excel-essentials"]),
                          ("Python", "missing", ["not-in-catalogue"]),
                          ("SQL", "missing", [])]]
    state, _ = build_cv(fake_llm)
    state, _ = flow.handle(state, "menu")
    state, replies = flow.handle(state, "1")
    assert state["step"] == "gap_ad"
    state, replies = flow.handle(state, AD)
    report = texts(replies)[0]
    assert "Cumpre 1 de 4" in report
    assert "coursera.org/learn/excel-essentials" in report
    assert "kaggle.com/learn/python" in report      # invented id replaced by catalogue match
    assert "not-in-catalogue" not in report
    assert events(replies) == ["gap_report"]
    assert state["job_ad"] == AD


def test_gap_report_falls_back_when_judge_fails(fake_llm):
    state, _ = build_cv(fake_llm)              # fake judge not configured -> raises
    state, _ = run(["menu", "1", AD], state)
    state, replies = flow.handle(state, "menu")
    state, replies = run(["1", "mesma"], state)
    assert "Cumpre" in texts(replies)[0]


def test_gap_without_cv_asks_for_pasted_cv(fake_llm):
    state, replies = run(["oi", "1", "já tenho CV"])      # option 1 with no CV: "Já tenho CV" button
    assert state["step"] == "gap_cv"
    state, replies = flow.handle(state, "curto")
    assert state["step"] == "gap_cv"
    state, replies = flow.handle(state, "João Cossa. Técnico de vendas na Vodacom 2021-2023. Excel, atendimento ao cliente.")
    assert state["step"] == "gap_ad"
    state, replies = flow.handle(state, AD)
    assert "Cumpre" in texts(replies)[0]


def test_gap_rejects_short_ad(fake_llm):
    state, _ = build_cv(fake_llm)
    state, replies = run(["menu", "1", "vaga"], state)
    assert state["step"] == "gap_ad"
    assert fake_llm.count(llm.REQ_SCHEMA) == 0


# ---------- 3. Cover letter, 4. interview ----------

def test_cover_letter_needs_cv(fake_llm):
    state, replies = run(["oi", "3"])
    assert state["step"] == "menu"
    assert "*2*" in texts(replies)[0]


def test_cover_letter_reuses_last_ad(fake_llm):
    fake_llm.judge = lambda user: [{"requirement": r, "status": "missing", "reason": "",
                                    "course_ids": []} for r in ["a", "b", "c", "d"]]
    state, _ = build_cv(fake_llm)
    state, _ = run(["menu", "1", AD, "3"], state)
    state, replies = flow.handle(state, "mesma")
    assert texts(replies)[0] == "Texto gerado."
    assert AD in fake_llm.calls[-1]["user"]
    assert events(replies) == ["cover_letter"]


def test_mock_interview_three_questions(fake_llm):
    state, replies = run(["oi", "4", "estágio em contabilidade"])
    assert "Pergunta 1/3" in texts(replies)[0]
    assert events(replies) == ["interview_started"]
    state, replies = flow.handle(state, "Sou a Ana.")
    assert "Pergunta 2/3" in texts(replies)[1]
    state, replies = run(["Gosto de números.", "Sou impaciente."], state)
    assert state["step"] == "menu"
    assert "Fim do treino" in texts(replies)[1]
    assert events(replies) == ["interview_completed"]


# ---------- data deletion ----------

def test_delete_requires_confirmation(fake_llm):
    state, _ = build_cv(fake_llm)
    state, replies = flow.handle(state, "Apagar os meus dados")
    assert state["step"] == "confirm_delete"
    state, replies = flow.handle(state, "não")
    assert state is not None and state["cv"]


def test_delete_returns_none_state(fake_llm):
    state, _ = build_cv(fake_llm)
    state, replies = run(["apagar os meus dados", "SIM"], state)
    assert state is None
    assert events(replies) == ["data_deleted"]


# ---------- app-level: storage, deletion, stats ----------

@pytest.fixture
def client(tmp_path, monkeypatch):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    import app
    monkeypatch.setattr(app, "ENABLE_CHAT", True)
    monkeypatch.setattr(app, "CHAT_OUT", tmp_path / "out")
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    from fastapi.testclient import TestClient
    return TestClient(app.app), db


def test_chat_endpoint_full_flow_and_stats(fake_llm, client):
    c, db = client
    say = lambda t: c.post("/chat", json={"user": "258840000000", "text": t}).json()  # noqa: E731
    for m in ["oi", "2", "estudante"] + ANSWERS:
        out = say(m)
    say("ok")
    out = say("2")
    assert out["documents"] and out["documents"][0].endswith("CV_Ana_Machava.docx")
    out = say("pdf")
    assert out["documents"] and out["documents"][0].endswith("CV_Ana_Machava.pdf")

    conn = db.connect()
    # no phone number stored anywhere in the database
    dump = "\n".join(conn.iterdump())
    assert "258840000000" not in dump

    assert c.get("/stats").status_code == 401
    assert c.get("/stats", headers={"Authorization": "Bearer nope"}).status_code == 401
    s = c.get("/stats", headers={"Authorization": "Bearer secret"}).json()
    assert s["users_total"] == 1
    assert s["totals"]["cv_completed"] == 1
    assert s["totals"]["pdf_sent"] == 1 and s["totals"]["docx_sent"] == 1

    say("apagar os meus dados")
    say("sim")
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE user_key IS NOT NULL").fetchone()[0] == 0
    s = c.get("/stats", headers={"Authorization": "Bearer secret"}).json()
    assert s["totals"]["cv_completed"] == 1      # anonymous counts remain


def test_webhook_verify_and_dedupe(fake_llm, client, monkeypatch):
    c, db = client
    import app
    monkeypatch.setattr(app, "VERIFY_TOKEN", "vt")
    from conftest import wa_on, wa_post
    wa_on(monkeypatch)
    r = c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt",
                                  "hub.challenge": "123"})
    assert r.text == "123"
    assert c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x"}).status_code == 403

    sent = []
    monkeypatch.setattr(app, "send_replies", lambda to, replies: sent.append((to, replies)))
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "2588", "id": "wamid.1", "type": "text", "text": {"body": "oi"}}]}}]}]}
    wa_post(c, payload)
    wa_post(c, payload)   # Meta retry: same id
    assert len(sent) == 1
    assert "1 Candidatar a uma vaga" in sent[0][1][0]["body"]


# ---------- Lena is only for students ----------

def test_questions_are_for_students():
    qs = dict(flow.CV_QUESTIONS)
    assert "estuda" in qs["formacao"] and "ano" in qs["formacao"]
    assert "Estágios" in qs["experiencia"] and "projectos do curso" in qs["experiencia"]
    assert "associação de estudantes" in qs["linguas_extras"]
    assert all(len(q) <= 200 for q in qs.values())           # short: mobile data


def test_ai_is_told_it_helps_students(fake_llm):
    import llm
    assert "estudantes e recém-formados" in llm.BASE_RULES
    llm.draft_cv({"nome": "Ana"})
    llm.cover_letter("CV", "Vaga")
    llm.interview_questions("Vaga")
    system = {c["kind"]: c["system"] for c in fake_llm.calls}
    assert "trabalho final" in system["draft_cv"] and "Actividades estudantis" in system["draft_cv"]
    assert "estudante ou recém-formado" in system["cover_letter"]
    assert "estudante ou recém-formado" in system["interview_questions"]


def test_education_comes_before_experience():
    from conftest import FAKE_CV
    import pdf
    text = flow.cv_to_text(FAKE_CV)
    assert text.index("*Formação*") < text.index("*Experiência*")
    html = pdf.render_html(FAKE_CV)
    assert html.index(">Formação<") < html.index(">Experiência<")


# ---------- CV clean-up found in a live test (Data Engineer, Vodacom) ----------

def test_filler_bullets_that_repeat_the_job_are_dropped():
    cv = {"experience": [{"title": "Data Engineer", "org": "Vodacom", "dates": "2019 - 2026",
                          "details": ["Desempenho da função de Data Engineer na Vodacom.",
                                      "Exercício das funções de Data Engineer na Vodacom.",
                                      "Criação de pipelines de dados em AWS Glue."]}]}
    assert llm.drop_filler(cv)["experience"][0]["details"] == ["Criação de pipelines de dados em AWS Glue."]


def test_course_ending_this_year_or_later_is_marked_expected():
    cv = {"education": [{"dates": "2027"}, {"dates": "2026"}, {"dates": "2015 - 2019"}]}
    dates = [e["dates"] for e in llm.mark_expected(cv, this_year=2027)["education"]]
    assert dates == ["Conclusão prevista: 2027", "2026", "2015 - 2019"]


@pytest.mark.parametrize("contact,expected", [
    ("849902174, a@b.mz, Maputo", "84 990 2174, a@b.mz, Maputo"),
    ("Tel: +258849902174", "Tel: +258 84 990 2174"),
    ("84 123 4567 | Beira", "84 123 4567 | Beira"),
    ("NUIT 123849902174", "NUIT 123849902174"),
])
def test_mozambican_mobiles_are_grouped(contact, expected):
    assert llm.format_phones({"contact": contact})["contact"] == expected


def test_review_tip_when_a_job_has_no_tasks():
    bare = {"experience": [{"title": "Data Engineer", "org": "Vodacom", "details": []}]}
    assert flow._review_prompt(bare).startswith("Dica: o CV fica mais forte com o que fez como Data Engineer")
    full = {"experience": [{"title": "Data Engineer", "org": "Vodacom", "details": ["Pipelines"]}]}
    assert flow._review_prompt(full) == flow.REVIEW_PROMPT
    assert flow._review_prompt({"experience": []}) == flow.REVIEW_PROMPT


# ---------- Suggested tasks to confirm ----------

OFFER = {"role": "Data Engineer na Vodacom",
         "tasks": ["Criei pipelines de dados", "Automatizei relatórios", "Modelei bases de dados",
                   "Trabalhei com dados na cloud", "Melhorei a qualidade dos dados"]}
WORKER = ["oi", "2", "trabalho", "Benjamim Chambule", "849902174, Maputo", "Data Engineer, Vodacom, 2019-2026"]


def test_tasks_are_offered_after_experience_and_confirmed_ones_reach_the_draft(fake_llm):
    fake_llm.tasks = OFFER
    state, replies = run(WORKER)
    assert state["step"] == "cv_tasks"
    offer = texts(replies)[0]
    assert offer.startswith("Como Data Engineer na Vodacom, fez alguma destas?\n1 Criei pipelines de dados")
    assert "5 Melhorei a qualidade dos dados" in offer
    state, replies = flow.handle(state, "1 3, e dei formação a colegas")
    assert state["step"] == "cv_q" and texts(replies)[0].startswith("4/6")
    assert state["answers"]["tarefas"] == ("Tarefas que fez como Data Engineer na Vodacom: Criei pipelines "
                                           "de dados; Modelei bases de dados; e dei formação a colegas")
    state, _ = run(["Licenciatura, UP, 2027", "Python", "nenhum"], state)
    draft = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]
    assert "Tarefas que fez como Data Engineer na Vodacom: Criei pipelines" in draft["user"]
    assert "Automatizei relatórios" not in draft["user"]          # not picked, not in the CV


def test_no_tasks_picked_moves_on(fake_llm):
    fake_llm.tasks = OFFER
    state, _ = run(WORKER)
    state, replies = flow.handle(state, "nenhuma")
    assert "tarefas" not in state["answers"] and texts(replies)[0].startswith("4/6")


def test_no_offer_without_experience_or_when_the_ai_fails(fake_llm, monkeypatch):
    fake_llm.tasks = OFFER
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM, 3º ano", "nenhuma"])
    assert state["step"] == "cv_q" and "task_offer" not in state
    # One call, after the course answer, for examples only: none for "nenhuma".
    assert [c["kind"] for c in fake_llm.calls] == ["suggest_tasks"]

    def down(*a, **k):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "suggest_tasks", down)
    state, replies = run(WORKER)
    assert state["step"] == "cv_q" and texts(replies)[0].startswith("4/6")


@pytest.mark.parametrize("msg,picked,own", [
    ("1 3", [0, 2], ""), ("1,3", [0, 2], ""), ("13", [0, 2], ""), ("1 e 3", [0, 2], ""),
    ("2. criei dashboards", [1], "criei dashboards"), ("9", [], ""), ("todas", [0, 1, 2, 3, 4], ""),
    ("Nenhuma", [], ""), ("Formei estagiários", [], "Formei estagiários"),
])
def test_task_answers_are_read(msg, picked, own):
    got, text_ = flow._picked_tasks(msg, OFFER["tasks"])
    assert got == [OFFER["tasks"][i] for i in picked] and text_ == own


# ---------- Editing the CV after accepting it (critique: the report's advice led nowhere) ----------

def _buttons(reply):
    return [b["label"] for b in reply.get("buttons") or []]


def test_gap_report_offers_to_improve_the_cv_and_reopens_it(fake_llm):
    fake_llm.judge = lambda user: [{"requirement": r, "status": "missing", "reason": "", "tip": "", "course_ids": []}
                                   for r in REQS]
    state, _ = build_cv(fake_llm)
    state, replies = run(["ok", "1", "menu", "1", AD], state)
    assert _buttons(replies[1])[0] == "Melhorar o CV"
    state, replies = flow.handle(state, "editar")
    assert state["step"] == "cv_review" and events(replies) == ["cv_reopened"]
    assert "Ana Machava" in texts(replies)[0] and texts(replies)[1] == flow.EDIT_PROMPT
    state, replies = flow.handle(state, "acrescenta: fiz apresentações na faculdade")
    assert state["cv"]["summary"].startswith("Revisto: acrescenta: fiz apresentações")
    assert state["edits"][-1] == "acrescenta: fiz apresentações na faculdade"


def test_menu_create_asks_before_replacing_an_existing_cv(fake_llm):
    state, _ = build_cv(fake_llm)
    state, replies = run(["menu", "2"], state)
    assert state["step"] == "menu" and _buttons(replies[0]) == ["Editar este CV", "Criar um novo"]
    state, replies = flow.handle(state, "criar novo")
    assert state["step"] == "cv_profile"


def test_edit_without_a_cv_offers_to_create_one(fake_llm):
    state, replies = run(["oi", "editar"])
    assert state["step"] == "menu" and "Ainda não tem um CV" in texts(replies)[0]


def test_pasted_cv_report_has_no_edit_button(fake_llm):
    state, replies = run(["oi", "1", "ja tenho cv", "João Cossa. Técnico de vendas na Vodacom 2021-2023. Excel, atendimento.", AD])
    assert "Melhorar o CV" not in _buttons(replies[1])


# ---------- Year counts worked out from the user's own dates ----------

def test_durations_come_from_the_users_date_ranges():
    text_ = "Vodacom, 2019-2026; BCI, 2016 a 2019; Estágio 2022 – presente; 1990 2000"
    assert llm._durations(text_, this_year=2027) == {"7", "3", "5"}


def test_summary_keeps_years_of_experience_but_not_invented_numbers():
    cv = {"summary": "Data Engineer com 7 anos na Vodacom. Liderou 12 projectos.", "experience": [],
          "education": [], "skills": [], "languages": [], "extras": []}
    assert llm.ground_cv(cv, "experiencia: Data Engineer, Vodacom, 2019-2026")["summary"] == \
        "Data Engineer com 7 anos na Vodacom."


# ---------- Refinar CV (menu option 5) ----------

REFINE_QS = ["Na KPMG, que resultado teve? Ex.: revi 40 contas por mês.",
             "Que nível de inglês tem? Ex.: intermédio."]


def test_refine_asks_questions_and_adds_the_answers(fake_llm):
    fake_llm.refine = REFINE_QS
    state, _ = build_cv(fake_llm)
    state, replies = run(["ok", "1", "menu", "5"], state)
    assert state["step"] == "refine" and events(replies) == ["refine_started"]
    assert texts(replies)[0].startswith("Vamos refinar o seu CV: 2 perguntas rápidas.")
    assert texts(replies)[1] == "1/2 " + REFINE_QS[0]
    assert [b["label"] for b in replies[1]["buttons"]] == ["Saltar"]
    state, replies = flow.handle(state, "Revi 40 contas por mês")
    assert texts(replies)[0] == "2/2 " + REFINE_QS[1]
    state, replies = flow.handle(state, "saltar")
    assert state["step"] == "cv_review" and "refine" not in state and events(replies) == ["cv_refined"]
    revise = [c for c in fake_llm.calls if c["kind"] == "revise_cv"][-1]
    assert "Revi 40 contas por mês" in revise["user"] and "inglês" not in revise["user"].split("Pedido:")[1]
    assert state["edits"][-1].startswith("Acrescenta ao CV estes factos")


def test_refine_with_everything_skipped_changes_nothing(fake_llm):
    fake_llm.refine = REFINE_QS
    state, _ = build_cv(fake_llm)
    cv = copy.deepcopy(state["cv"])
    state, replies = run(["menu", "5", "saltar", "nenhum"], state)
    assert state["step"] == "menu" and state["cv"] == cv
    assert texts(replies)[0].startswith("Sem alterações")
    assert not any(c["kind"] == "revise_cv" for c in fake_llm.calls)


def test_refine_needs_a_cv_and_says_when_it_is_complete(fake_llm):
    state, replies = run(["oi", "5"])
    assert state["step"] == "menu" and "Primeiro preciso do seu CV" in texts(replies)[0]
    state, _ = build_cv(fake_llm)              # fake_llm.refine is empty: nothing to ask
    state, replies = run(["menu", "5"], state)
    assert state["step"] == "cv_review" and texts(replies)[0].startswith("O seu CV já está completo.")


@pytest.mark.parametrize("msg", ["5", "refinar", "Refinar CV", "quero refinar o meu cv"])
def test_refine_menu_words(msg):
    assert flow._menu_option(msg) == "5"


@pytest.mark.parametrize("typed,written", [
    ("UP", "Universidade Pedagógica"),
    ("UEM", "Universidade Eduardo Mondlane"),
    ("ISCTEM", "Instituto Superior de Ciências e Tecnologia de Moçambique"),
])
def test_school_written_out_from_the_students_acronym_is_kept(typed, written):
    cv = {"summary": "", "experience": [], "skills": [], "languages": [], "extras": [],
          "education": [{"title": "Licenciatura", "org": written, "dates": "2027", "details": []}]}
    assert llm.ground_cv(cv, f"formacao: Licenciatura, {typed}, 2027")["education"][0]["org"] == written


def test_unknown_school_is_still_removed():
    cv = {"summary": "", "experience": [], "skills": [], "languages": [], "extras": [],
          "education": [{"title": "Licenciatura", "org": "Universidade Católica", "dates": "", "details": []}]}
    assert llm.ground_cv(cv, "formacao: Licenciatura, UP, 2027")["education"] == []


# ---------- Examples fitted to the person's field ----------

FITTED = {"formacao": "Licenciatura em Engenharia Informática, UEM, 2018",
          "competencias": "Python, SQL, Spark, AWS Glue",
          "linguas_extras": "inglês técnico, AWS Certified Data Engineer"}


def test_later_questions_get_examples_from_the_persons_field(fake_llm):
    fake_llm.tasks = {**OFFER, "examples": FITTED}
    state, _ = run(WORKER)
    call = [c for c in fake_llm.calls if c["kind"] == "suggest_tasks"][-1]
    assert "experiencia: Data Engineer, Vodacom, 2019-2026" in call["user"]
    assert "competencias: Excel, Primavera, gestão de equipas, vendas" in call["user"]   # generic, to adapt
    assert "Benjamim" not in call["user"] and "849902174" not in call["user"]           # no name or phone
    state, replies = flow.handle(state, "1 3")
    assert texts(replies)[0].endswith("\nEx.: Licenciatura em Engenharia Informática, UEM, 2018")
    state, replies = flow.handle(state, "Licenciatura, UP, 2027")
    assert texts(replies)[0] == "5/6 O que sabe fazer? Ex.: Python, SQL, Spark, AWS Glue"
    state, replies = flow.handle(state, "Java, Python")
    assert "(ex.: inglês técnico, AWS Certified Data Engineer). Se nada" in texts(replies)[0]
    assert len([c for c in fake_llm.calls if c["kind"] == "suggest_tasks"]) == 1          # one call for all


def test_generic_examples_stay_when_the_ai_fails(fake_llm, monkeypatch):
    def down(*a, **k):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "suggest_tasks", down)
    state, _ = run(WORKER + ["Licenciatura, UP, 2027"])
    assert flow._question(state, 4)["body"] == dict(flow.CV_QUESTIONS_WORKER)["competencias"]


def test_every_tailored_question_has_an_example_slot():
    for questions in flow.QUESTION_SETS.values():
        for key, body in questions:
            if key in llm.EXAMPLE_KEYS:
                assert flow._example(body), key
    assert flow._example(dict(flow.CV_QUESTIONS)["experiencia"]) == "Estágio na KPMG, 2023; trabalho final sobre auditoria"
    assert flow._example(dict(flow.CV_QUESTIONS)["linguas_extras"]) == "associação de estudantes, desporto"


def test_recomecar_keeps_the_finished_cv_and_stops_what_was_half_done(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM", "nenhuma",
                    "Excel", "nenhum"])
    assert state["step"] == "cv_review" and state.get("cv")
    state["refine"] = {"questions": ["x"], "i": 0}                   # something half done
    state, replies = flow.handle(state, "recomeçar")
    assert replies[0]["body"] == "Recomeçámos. O seu CV pronto continua guardado."
    assert state["step"] == "menu" and state["cv"] and "refine" not in state


def test_descarregar_sends_the_cv_from_any_step(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM", "nenhuma",
                    "Excel", "nenhum"])
    state, replies = flow.handle(state, "descarregar o meu cv")
    assert state["step"] == "cv_layout" and replies[0]["body"].startswith("Escolha o modelo do CV")


def test_choices_helper():
    c = flow.choices(["Excel", "Word", "Excel", " "])
    assert [p["send"] for p in c["pick"]] == ["Excel", "Word"] and c["pick_join"] == ", "
    assert flow.choices([]) == {}


def _at_review(fake_llm):
    from conftest import FAKE_CV
    state = {"step": "cv_review", "cv": dict(FAKE_CV, skills=["Excel"], languages=["Português"]),
             "answers": {}, "profile": "student"}
    return state


def test_add_skills_from_the_finished_cv_without_the_ai(fake_llm):
    state = _at_review(fake_llm)
    calls = len(fake_llm.calls)
    state, replies = run(["adicionar competencias"], state)
    assert state["step"] == "cv_add" and "Excel" not in [p["label"] for p in replies[0]["pick"]]
    state, replies = run(["Word, Trabalho em equipa, excel"], state)
    assert state["cv"]["skills"] == ["Excel", "Word", "Trabalho em equipa"]
    assert state["step"] == "cv_review" and "Acrescentado: Word, Trabalho em equipa" in texts(replies)[1]
    assert len(fake_llm.calls) == calls                           # no AI for a plain list


def test_add_education_goes_through_the_ai_as_said(fake_llm):
    state = _at_review(fake_llm)
    state, _ = run(["adicionar formacao"], state)
    state, _ = run(["Curso de Excel, INEFP, 2024"], state)
    assert state["step"] == "cv_review"
    assert "Curso de Excel, INEFP, 2024" in state["edits"][-1]


def test_add_other_offers_the_kinds_and_a_language_is_added(fake_llm):
    state = _at_review(fake_llm)
    state, replies = run(["adicionar outro"], state)
    assert [b["label"] for b in replies[0]["buttons"]] == ["Experiência", "Língua", "Certificado", "Actividade", "Cancelar"]
    state, _ = run(["adicionar linguas"], state)
    state, _ = run(["Inglês (intermédio)"], state)
    assert state["cv"]["languages"] == ["Português", "Inglês (intermédio)"]


def test_cancel_an_addition(fake_llm):
    state = _at_review(fake_llm)
    state, _ = run(["adicionar formacao", "nao acrescentar"], state)
    assert state["step"] == "cv_review" and "add_kind" not in state


def test_a_city_alone_then_a_phone_keeps_both(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "Maputo", "84 123 4567"])
    assert state["answers"]["contacto"] == "84 123 4567, Maputo"


def test_three_lengths_show_the_two_others_and_long_may_take_two_pages(fake_llm):
    from conftest import FAKE_CV
    state = {"step": "cv_review", "cv": dict(FAKE_CV), "answers": {}, "profile": "student"}
    def row(r):
        return [b["label"] for b in [x for x in r if x["type"] == "text"][-1]["buttons"]][:4]
    state, replies = run(["mais longo"], state)
    assert state["length"] == "longo" and state["cv"]["two_pages"] is True
    assert row(replies) == ["Está bom", "Mais curto", "Médio", "Mais formal"]
    assert "edits" not in state                           # a length is not a fact
    system = [c for c in fake_llm.calls if c["kind"] == "revise_cv"][-1]
    assert "Versão LONGA" in system["user"] + system["system"]
    state, replies = run(["medio"], state)
    assert state["length"] == "medio" and state["cv"]["two_pages"] is False
    assert row(replies)[:3] == ["Está bom", "Mais curto", "Mais longo"]


def test_real_pdf_a_long_cv_may_take_two_pages():
    pytest.importorskip("weasyprint")
    from conftest import FAKE_CV
    cv = copy.deepcopy(FAKE_CV)
    cv["experience"] = [dict(FAKE_CV["experience"][0], details=["Apoiei auditorias a clientes do sector bancário"] * 4)] * 9
    with pytest.raises(pdf.TooLong):
        REAL_RENDER_PDF(cv, "classico")
    cv["two_pages"] = True
    assert REAL_RENDER_PDF(cv, "classico").startswith(b"%PDF")


def test_mais_longo_is_measured_and_pushed_past_one_page(fake_llm, monkeypatch):
    from conftest import FAKE_CV
    counts = iter([1, 2])
    monkeypatch.setattr(pdf, "page_count", lambda cv, layout=None: next(counts))
    state = {"step": "cv_review", "cv": dict(FAKE_CV), "answers": {}, "profile": "student"}
    state, replies = run(["mais longo"], state)
    revises = [c for c in fake_llm.calls if c["kind"] == "revise_cv"]
    assert len(revises) == 2 and "Ainda cabe numa página" in revises[-1]["user"] + revises[-1]["system"]
    assert texts(replies)[1].startswith("O CV tem agora 2 páginas.")


def test_mais_longo_says_so_when_the_facts_dont_reach_a_second_page(fake_llm, monkeypatch):
    from conftest import FAKE_CV
    monkeypatch.setattr(pdf, "page_count", lambda cv, layout=None: 1)
    state = {"step": "cv_review", "cv": dict(FAKE_CV), "answers": {}, "profile": "student"}
    state, replies = run(["mais longo"], state)
    assert texts(replies)[1].startswith("Com o que me contou, o CV ainda cabe numa página")
    assert "+ Competências" in [b["label"] for b in replies[1]["buttons"]]
