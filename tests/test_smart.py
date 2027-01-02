"""Smart mode: the AI writes the CV interview, suggests tasks and refines the
CV. Paid (300 MT, or the difference after the 150 MT package) when payments
are on; free to switch on when they are off."""
import pytest
from fastapi.testclient import TestClient

import flow
import llm
import payments
import web
from test_payments import ANSWERS, OWNER, docs, paid_mode, run, say, texts  # noqa: F401

QS = [("experiencia", "Onde trabalha ou trabalhou, e em que função? Ex.: Data Engineer, Vodacom, 2019-2026"),
      ("competencias", "Que ferramentas usa no dia-a-dia? Ex.: Python, SQL, Spark"),
      ("formacao", "O que estudou, onde e quando? Ex.: Engenharia Informática, UEM, 2018"),
      ("linguas", "Que línguas fala, e a que nível? Ex.: inglês técnico")]


def smart_on(messages=()):
    state, _ = run(["oi", "smart"])
    assert state["smart"] is True
    return run(list(messages), state) if messages else (state, [])


# ---------- payments off: free to try ----------

def test_smart_switches_on_for_free_without_payments(fake_llm):
    state, replies = run(["oi", "smart"])
    assert state["smart"] and texts(replies)[0].startswith("Modo Smart activado")
    state, replies = run(["smart"], state)
    assert texts(replies)[0].startswith("O modo Smart já está activo")


def test_ai_writes_the_questions_after_name_and_contact(fake_llm):
    fake_llm.next_qs = QS
    state, replies = smart_on(["2", "ja trabalho"])
    assert texts(replies)[0] == "Qual é o seu nome completo?"          # no "1/6" in Smart
    state, replies = run(["Benjamim Chambule", "84 990 2174, Maputo"], state)
    assert state["step"] == "ai_q" and texts(replies)[0] == f"Agora até 8 perguntas sobre si.\n1/8 {QS[0][1]}"
    assert not replies[0].get("buttons")                               # "Já chega" only from question 4
    call = [c for c in fake_llm.calls if c["kind"] == "next_question"][-1]
    assert "Benjamim" not in call["user"] and "990" not in call["user"]  # name and contact stay out
    state, replies = run(["Data Engineer, Vodacom, 2019-2026"], state)   # no task offer configured
    assert texts(replies)[0] == f"2/8 {QS[1][1]}"
    state, replies = run(["Python, AWS Glue", "Licenciatura, UP, 2027"], state)
    assert texts(replies)[0] == f"4/8 {QS[3][1]}" and [b["label"] for b in replies[0]["buttons"]] == ["Já chega"]
    state, replies = run(["Português e inglês"], state)                  # the AI says done
    assert state["step"] == "cv_review" and "cv_completed" in [r.get("name") for r in replies]
    draft = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]["user"]
    assert "experiencia: Data Engineer, Vodacom, 2019-2026" in draft
    assert "linguas: Português e inglês" in draft
    assert "Ex.:" not in draft                  # examples in the questions are not facts


def test_ja_chega_drafts_at_once(fake_llm):
    fake_llm.next_qs = QS
    state, _ = smart_on(["2", "estudante", "Ana Machava", "84 123 4567", "Estágio na KPMG, 2023"])
    state, replies = run(["já chega"], state)
    assert state["step"] == "cv_review"


def test_interview_stops_at_the_question_limit(fake_llm):
    fake_llm.next_qs = [("extras", f"Pergunta {i}? Ex.: x") for i in range(20)]
    state, _ = smart_on(["2", "estudante", "Ana Machava", "84 123 4567"])
    for i in range(flow.MAX_AI_QUESTIONS):
        state, replies = run([f"resposta {i}"], state)
    assert state["step"] == "cv_review"
    # One call writes the first question; each answer's call judges it and writes the next.
    assert sum(c["kind"] == "next_question" for c in fake_llm.calls) == flow.MAX_AI_QUESTIONS + 1


def test_tasks_are_offered_after_the_experience_answer(fake_llm):
    fake_llm.next_qs = QS
    fake_llm.tasks = {"role": "Data Engineer na Vodacom", "tasks": ["Criei pipelines", "Modelei dados"],
                      "examples": {}}
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    state, replies = run(["Data Engineer, Vodacom, 2019-2026"], state)
    assert state["step"] == "cv_tasks" and "fez alguma destas?" in texts(replies)[0]
    state, replies = run(["1"], state)
    assert state["answers"]["tarefas"].endswith("Criei pipelines") and texts(replies)[0] == f"2/8 {QS[1][1]}"


def test_ai_interview_offers_tasks_for_an_earlier_job_too(fake_llm):
    fake_llm.next_qs = QS
    fake_llm.tasks = {"role": "Data Engineer na Vodacom", "tasks": ["Criei pipelines"], "examples": {}}
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    state, replies = run(["Data Engineer, Vodacom, 2019-2026"], state)           # one job first
    fake_llm.tasks = {"role": "Analista no BCI", "tasks": ["Fiz relatórios"], "examples": {}}
    state, replies = run(["1"], state)
    assert texts(replies)[0] == f"2/8 {QS[1][1]}"                                 # nothing earlier yet
    state["ai"]["pending"] = {"topic": "experiencia", "question": "Teve outro emprego antes?"}
    state, replies = run(["Analista, BCI, 2016-2019"], state)                     # the AI asked for more
    assert state["answers"]["experiencia"].endswith("; Analista, BCI, 2016-2019")
    assert texts(replies)[0].startswith("Como Analista no BCI, fez alguma destas?")
    state, replies = run(["1"], state)
    assert state["answers"]["tarefas_anterior"] == "Tarefas que fez como Analista no BCI: Fiz relatórios"
    assert state["step"] == "ai_q"


def test_an_ai_error_keeps_the_answer_for_a_retry(fake_llm):
    fake_llm.next_qs = QS
    state, _ = smart_on(["2", "estudante", "Ana Machava", "84 123 4567"])
    fake_llm.fail = True
    after, replies = run(["Estágio na KPMG, 2023"], state)
    assert after == state and replies[0].get("retry")


def test_without_smart_the_fixed_questions_stay(fake_llm):
    state, replies = run(["oi", "2", "estudante"])
    assert texts(replies)[0].startswith("1/6 ") and state["interview"] == "fixed"


# ---------- payments on: Smart is paid ----------

def test_ai_helpers_need_smart_when_payments_are_on(fake_llm, paid_mode):
    fake_llm.tasks = {"role": "Estagiária na KPMG", "tasks": ["Revi contas"], "examples": {}}
    state, replies = run(["oi", "2", "estudante"])
    assert texts(replies)[0].startswith("Dica: no modo *Smart*")        # one hint, then question 1
    state, _ = run(ANSWERS, state)
    assert not any(c["kind"] == "suggest_tasks" for c in fake_llm.calls)  # no tasks, no fitted examples
    state, replies = run(["menu", "5"], state)                           # Refinar CV -> Smart offer
    assert state["step"] == "smart_offer" and "*300 MT*" in texts(replies)[0]


def test_smart_costs_300_and_the_code_is_recorded_as_smart(fake_llm, paid_mode):
    state, replies = run(["oi", "smart"])
    body = texts(replies)[0]
    assert "Custa *300 MT*" in body and "LENA-" not in body        # explain first, no reference yet
    assert [b["label"] for b in replies[0]["buttons"]] == ["Quero o Smart", "Agora não"]
    state, replies = run(["smart"], state)                          # the "Quero o Smart" button
    body = texts(replies)[0]
    assert "*300 MT*" in body and "LENA-" in body and state["pay_plan"] == "smart"
    state, replies = run(["9C24ABCDEF"], state)
    pay = [r for r in replies if r["type"] == "payment"][0]
    assert (pay["plan"], pay["amount"]) == ("smart", 300)


def test_upgrade_after_the_package_costs_the_difference_with_a_new_reference(fake_llm, paid_mode):
    state = {"step": "menu", "paid": True, "pay_ref": "LENA-AAAAA", "pay_status": "confirmed", "cv": {}}
    state, replies = run(["smart"], state)
    assert "Já tem o pacote: passar a Smart custa *150 MT*" in texts(replies)[0]
    state, replies = run(["quero"], state)
    assert "*150 MT*" in texts(replies)[0] and state["pay_ref"] != "LENA-AAAAA"
    state, replies = run(["9C24ABCDEF"], state)
    assert [r["amount"] for r in replies if r["type"] == "payment"] == [150]


def test_package_wall_mentions_smart(fake_llm, paid_mode):
    state, replies = run(["oi", "2", "estudante"] + ANSWERS + ["ok"])
    assert "Ou escreva *smart* para o modo Smart (300 MT)" in texts(replies)[0]


@pytest.fixture
def site(tmp_path, monkeypatch, fake_llm, paid_mode):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    return db, TestClient(app.app, base_url="https://testserver")


def test_owner_confirms_smart_and_it_unlocks_everything(site, fake_llm):
    db, c = site
    say(c, "oi")
    say(c, "smart")
    body = say(c, "smart")[0]["body"]
    ref = next(w for w in body.split() if w.strip("*").startswith("LENA-")).strip("*.,")
    say(c, "9C24ABCDEF")
    listed = c.get("/api/payments", headers=OWNER).json()["payments"]
    assert [(p["ref"], p["amount"], p["plan"]) for p in listed] == [(ref, 300, "smart")]
    c.post(f"/api/payments/{ref}", json={"action": "confirm"}, headers=OWNER)
    fake_llm.next_qs = QS
    replies = say(c, "1")
    assert replies[0]["body"].startswith("✅ Pagamento confirmado: o modo Smart está activo.")
    stats = c.get("/stats", headers=OWNER).json()
    assert stats["payments"]["smart_confirmed"] == 1 and stats["payments"]["revenue_mt"] == 300


def test_old_databases_get_the_plan_column(tmp_path):
    import sqlite3
    import db
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE payments (ref TEXT PRIMARY KEY, user_key TEXT, amount INTEGER NOT NULL, "
                "code TEXT NOT NULL, status TEXT NOT NULL, channel TEXT, created REAL NOT NULL, "
                "updated REAL NOT NULL)")
    old.execute("INSERT INTO payments VALUES('LENA-OLD11','k',150,'9C24','confirmed','web',1,1)")
    old.commit()
    old.close()
    conn = db.connect(path)
    assert db.list_payments(conn)[0]["plan"] == "package"


@pytest.mark.parametrize("msg,smart", [("smart", True), ("Smart!", True), ("modo smart", True),
                                       ("start", False), ("oi", False)])
def test_smart_is_an_exact_word_not_a_greeting_typo(fake_llm, msg, smart):
    state, _ = run([msg])
    assert bool(state.get("smart")) is smart


def test_smart_messages_are_shown_on_the_web_too(fake_llm):
    # Menu replies have a short web_body; these must not lose their message there.
    _, replies = run(["oi", "smart"])
    assert replies[0].get("web_body", replies[0]["body"]).startswith("Modo Smart activado")


# ---------- checking answers ----------

def test_smart_asks_again_when_the_ai_says_the_answer_misses_the_question(fake_llm):
    fake_llm.next_qs = QS
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    real = fake_llm.next_qs
    fake_llm.verdict = {"answer_ok": False, "clarify": "Falta o nome da empresa. Onde trabalhou? Ex.: Vodacom"}
    state, replies = run(["Gosto muito de futebol"], state)
    assert texts(replies)[0] == "Falta o nome da empresa. Onde trabalhou? Ex.: Vodacom"
    assert "experiencia" not in state["answers"] and state["step"] == "ai_q"
    call = [c for c in fake_llm.calls if c["kind"] == "next_question"][-1]["user"]
    assert "Última resposta: Gosto muito de futebol" in call
    fake_llm.verdict = None
    state, replies = run(["Data Engineer, Vodacom, 2019-2026"], state)
    assert state["answers"]["experiencia"] == "Data Engineer, Vodacom, 2019-2026"
    assert real


def test_smart_takes_the_answer_after_two_clarifications(fake_llm):
    fake_llm.next_qs = QS
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    fake_llm.verdict = {"answer_ok": False, "clarify": "Pode dar mais detalhe?"}
    for _ in range(flow.MAX_CLARIFY):
        state, replies = run(["Trabalhei em vários sítios"], state)
        assert texts(replies)[0] == "Pode dar mais detalhe?"
    state, _ = run(["Trabalhei em vários sítios"], state)
    assert state["answers"]["experiencia"] == "Trabalhei em vários sítios"   # never stuck


def test_instant_checks_in_smart_cost_no_ai_call(fake_llm):
    fake_llm.next_qs = QS
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    calls = len(fake_llm.calls)
    state, replies = run(["asdfgh"], state)
    assert texts(replies)[0].startswith("Não percebi") and QS[0][1] in texts(replies)[0]
    assert len(fake_llm.calls) == calls


def test_agora_nao_goes_back_without_a_reference(fake_llm, paid_mode):
    state, _ = run(["oi", "smart", "agora não"])
    assert state["step"] == "menu" and "pay_ref" not in state


def test_a_menu_number_after_the_offer_still_works(fake_llm, paid_mode):
    state, replies = run(["oi", "smart", "2"])
    assert state["step"] == "cv_profile" and "pay_ref" not in state


def test_a_follow_up_about_the_same_job_gets_no_second_task_offer(fake_llm):
    """Reported: 'Em que período trabalhou como Vendedor na Vodacom?' answered with
    dates was taken for a second job, and the same tasks were offered again."""
    fake_llm.next_qs = QS
    fake_llm.tasks = {"role": "Vendedor na Vodacom", "tasks": ["Atendi clientes"], "examples": {}}
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    state, _ = run(["Vendedor na loja Vodacom, vendia telemóveis e recargas.", "1"], state)
    for answer in ("Março a Outubro de 2023, Maputo", "Na Vodacom, de 2022 a 2023"):
        state["ai"]["pending"] = {"topic": "experiencia", "question": "Em que período trabalhou?"}
        state, replies = run([answer], state)
        assert "fez alguma destas?" not in texts(replies)[0] and state["step"] == "ai_q"
    assert "tarefas_anterior" not in state["answers"]


def test_tasks_listed_for_the_same_job_are_not_a_second_job(fake_llm):
    """Reported: 'Na loja Tmcel, quais eram as suas tarefas?' answered 'Atender clientes,
    Usar CRM, Cumprir metas' offered the Vendedor tasks a second time."""
    fake_llm.next_qs = QS
    fake_llm.tasks = {"role": "Vendedor na loja TMcel", "tasks": ["Atendi clientes"], "examples": {}}
    state, _ = smart_on(["2", "ja trabalho", "Benjamim Chambule", "84 990 2174"])
    state, _ = run(["Vendedor na loja TMcel, vendia telemóveis.", "1"], state)
    state["ai"]["pending"] = {"topic": "experiencia",
                              "question": "Na loja Tmcel, quais eram as suas tarefas principais como vendedor?"}
    state, replies = run(["Atender clientes, Usar CRM, Cumprir metas de vendas"], state)
    assert "fez alguma destas?" not in texts(replies)[0]
    state["ai"]["pending"] = {"topic": "experiencia", "question": "Que tarefas fazia?"}
    state, replies = run(["Atender clientes, Usar CRM"], state)
    assert "fez alguma destas?" not in texts(replies)[0]
    assert flow._other_job(state, "Caixa no Shoprite, 2021-2022")
    assert flow._other_job(state, "Assistente, BCI, 2016-2019")
