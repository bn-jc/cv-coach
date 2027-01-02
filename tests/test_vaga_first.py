"""Vacancy first: the person pastes an ad, Lena asks about what it requires,
then writes a CV aimed at it and can compare it with the same ad."""
import flow
import llm
from conftest import REQS
from test_flow import AD
from test_payments import run

STUDENT = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio na KPMG, 2023"]


def bodies(replies):
    return [r["body"] for r in replies if r.get("type") == "text"]


def buttons(reply):
    return [b["label"] for b in reply.get("buttons") or []]


def test_option_one_asks_for_the_ad_first(fake_llm):
    state, replies = run(["oi", "1"])
    assert state["step"] == "vaga_ad"
    assert "anúncio" in bodies(replies)[0]
    assert buttons(replies[0]) == ["Criar CV sem vaga", "Já tenho CV"]


def test_create_without_a_vacancy_is_one_tap_away(fake_llm):
    state, _ = run(["oi", "1", "2"])
    assert state["step"] == "cv_profile" and not state.get("for_job")


def test_the_ad_starts_an_interview_about_its_requirements(fake_llm):
    state, replies = run(["oi", "1", AD])
    assert state["step"] == "cv_profile" and state["for_job"]
    assert "Contabilista Júnior" in bodies(replies)[0]
    state, replies = run(["estudante"], state)
    assert state["interview"] == "vaga"
    keys = [k for k, _ in state["vq"]]
    assert keys[:4] == ["nome", "contacto", "formacao", "experiencia"]
    assert [k for k in keys if k.startswith(flow.REQ_PREFIX)] == [flow.REQ_PREFIX + r for r in REQS]
    assert keys[-1] == "linguas_extras"
    total = len(keys)
    assert bodies(replies)[0].startswith(f"1/{total} ")


def test_requirement_questions_keep_what_they_have_and_skip_what_they_dont(fake_llm):
    state, _ = run(["oi", "1", AD, "estudante"] + STUDENT)
    q = state["vq"][state["q"]]
    assert q[0] == flow.REQ_PREFIX + "Licenciatura em Contabilidade"
    state, _ = run(["Sim, licenciatura na UEM"], state)
    state, replies = run(["Usei no estágio para reconciliações"], state)   # Excel avançado
    assert "Python" in bodies(replies)[0]
    assert buttons(replies[-1]) == ["Não tenho"]
    state, _ = run(["nao tenho"], state)                                    # Python: skipped
    assert flow.REQ_PREFIX + "Python" not in state["answers"]
    assert state["answers"][flow.REQ_PREFIX + "Excel avançado"] == "Usei no estágio para reconciliações"


def test_the_draft_is_aimed_at_the_vacancy_and_offers_the_comparison(fake_llm):
    state, _ = run(["oi", "1", AD, "estudante"] + STUDENT)
    while state["step"] == "cv_q":
        state, replies = run(["não tenho"], state) if state["vq"][state["q"]][0].startswith(flow.REQ_PREFIX) \
            else run(["Português e inglês"], state)
    assert state["step"] == "cv_review"
    draft = [c for c in fake_llm.calls if c["schema"] is llm.CV_SCHEMA][-1]
    assert "Contabilista Júnior" in draft["system"] and "Excel avançado (obrigatório)" in draft["system"]
    assert "*comparar*" in bodies(replies)[-1]
    assert buttons([r for r in replies if r.get("type") == "text"][-1]) == ["Está bom", "Mais curto", "Ver o que falta"]
    before = fake_llm.count(llm.REQ_SCHEMA)
    state, replies = run(["comparar"], state)
    assert "Cumpre" in bodies(replies)[0]
    assert fake_llm.count(llm.REQ_SCHEMA) == before        # the ad is not read twice


def test_a_plain_cv_interview_has_no_vacancy_in_the_prompt(fake_llm):
    state, replies = run(["oi", "2", "estudante"] + STUDENT + ["Excel", "Português"])
    assert state["step"] == "cv_review"
    draft = [c for c in fake_llm.calls if c["schema"] is llm.CV_SCHEMA][-1]
    assert "O CV é para esta vaga" not in draft["system"]
    assert "*comparar*" not in bodies(replies)[-1]
    assert buttons([r for r in replies if r.get("type") == "text"][-1]) == ["Está bom", "Mais curto", "Mais formal"]


def test_an_ad_pasted_straight_away_works(fake_llm):
    long_ad = AD + " " + "Oferecemos formação e seguro de saúde. " * 5
    state, replies = run([long_ad])
    assert state["step"] == "cv_profile" and state["for_job"]
    state, replies = run(["menu", long_ad], state)
    assert state["step"] == "cv_profile" and state["for_job"]


def test_a_text_that_is_not_an_ad_keeps_the_other_doors_open(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {"is_job_ad": False, "requirements": []})
    state, replies = run(["oi", "1", "Olá, quero um emprego de contabilista em Maputo por favor, obrigado"])
    assert state["step"] == "vaga_ad"
    assert buttons(replies[0]) == ["Criar CV sem vaga", "Já tenho CV"]


def test_with_a_cv_option_one_compares_and_can_reuse_the_ad(fake_llm):
    state, _ = run(["oi", "1", "ja tenho cv",
                    "João Cossa. Técnico de vendas na Vodacom 2021-2023. Excel, atendimento.", AD])
    state, replies = run(["menu", "1"], state)
    assert state["step"] == "gap_ad" and "mesma" in bodies(replies)[0]
    state, replies = run(["mesma"], state)
    assert "Cumpre" in bodies(replies)[0]


def test_the_ai_interview_is_told_about_the_vacancy(fake_llm, monkeypatch):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    fake_llm.next_qs = [("excel", "Onde usou Excel avançado?")]
    state, replies = run(["oi", "1", AD, "estudante", "Ana Machava", "84 123 4567"])
    assert state["interview"] == "ai"
    ask = [c for c in fake_llm.calls if c["schema"] is llm.NEXT_Q_SCHEMA][-1]
    assert "A pessoa candidata-se a esta vaga" in ask["system"] and "Python (obrigatório)" in ask["system"]


def test_starting_a_cv_without_a_vacancy_forgets_the_old_one(fake_llm):
    state, _ = run(["oi", "1", AD])
    state, _ = run(["menu", "2"], state)
    assert not state.get("for_job") and "job_reqs" not in state
