"""Vacancy first: the person pastes an ad, ticks the skills it asks for that
they really have, picks their level, and Lena writes a CV aimed at the
vacancy that never claims more than they said."""
import json

import pytest

import flow
import llm
from conftest import FAKE_CV
from test_flow import AD
from test_payments import run

STUDENT = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio na KPMG, 2023"]
LEVELLED = {"is_job_ad": True, "job_title": "Contabilista Júnior", "requirements": [
    {"text": "Licenciatura em Contabilidade", "kind": "required", "type": "skill", "level": "", "scale": "none"},
    {"text": "Excel", "kind": "required", "type": "skill", "level": "avançado", "scale": "skill"},
    {"text": "Python", "kind": "required", "type": "skill", "level": "", "scale": "skill"},
    {"text": "Inglês", "kind": "advantage", "type": "skill", "level": "fluente", "scale": "language"},
    {"text": "Residir em Maputo", "kind": "required", "type": "condition", "level": "", "scale": "none"},
]}


@pytest.fixture
def levelled(monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: json.loads(json.dumps(LEVELLED)))


def bodies(replies):
    return [r["body"] for r in replies if r.get("type") == "text"]


def last_text(replies):
    return [r for r in replies if r.get("type") == "text"][-1]


def buttons(reply):
    return [b["label"] for b in reply.get("buttons") or []]


def answer_rest(state, proof="Usei no estágio da KPMG"):
    """Answer what's left of the interview; returns the last replies."""
    replies = []
    while state["step"] == "cv_q":
        key = flow._questions(state)[state["q"]][0]
        state, replies = run([proof if key.startswith(flow.REQ_PREFIX) else "Português e inglês"], state)
    return state, replies


# ---------- the start ----------

def test_option_one_asks_for_the_ad_first(fake_llm):
    state, replies = run(["oi", "1"])
    assert state["step"] == "vaga_ad"
    assert "anúncio" in bodies(replies)[0]
    assert buttons(replies[0]) == ["Criar CV sem vaga", "Já tenho CV"]


def test_create_without_a_vacancy_is_one_tap_away(fake_llm):
    state, _ = run(["oi", "1", "2"])
    assert state["step"] == "cv_profile" and not state.get("for_job")


def test_an_ad_pasted_straight_away_works(fake_llm):
    long_ad = AD + " " + "Oferecemos formação e seguro de saúde. " * 5
    state, _ = run([long_ad])
    assert state["step"] == "vaga_pick" and state["for_job"]
    state, _ = run(["menu", long_ad], state)
    assert state["step"] == "vaga_pick"


def test_a_text_that_is_not_an_ad_keeps_the_other_doors_open(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {"is_job_ad": False, "requirements": []})
    state, replies = run(["oi", "1", "Olá, quero um emprego de contabilista em Maputo por favor, obrigado"])
    assert state["step"] == "vaga_ad"
    assert buttons(replies[0]) == ["Criar CV sem vaga", "Já tenho CV"]


# ---------- ticking skills ----------

def test_the_ad_becomes_a_tick_list_of_skills(fake_llm, levelled):
    state, replies = run(["oi", "1", AD])
    assert state["step"] == "vaga_pick"
    msg = replies[0]
    assert "Contabilista Júnior" in msg["body"]
    # WhatsApp: a numbered list to answer with numbers; conditions are not skills
    assert "1 Licenciatura em Contabilidade\n2 Excel (avançado)\n3 Python\n4 Inglês (fluente) · vantagem" in msg["body"]
    assert "Residir" not in msg["body"]
    assert "só o que tem mesmo" in msg["body"]
    # website: toggle buttons, then Confirmar
    assert [p["send"] for p in msg["pick"]] == ["1", "2", "3", "4"]
    assert "Toque nas que tem" in msg["web_body"]
    assert buttons(msg) == ["Nenhuma"]


@pytest.mark.parametrize("typed", ["2 4", "2,4", "24", "2 e 4"])
def test_picks_can_be_typed_many_ways(fake_llm, levelled, typed):
    state, _ = run(["oi", "1", AD, typed])
    assert [p["text"] for p in state["picked"]] == ["Excel", "Inglês"]
    assert state["unpicked"] == ["Licenciatura em Contabilidade", "Python"]


def test_an_unclear_pick_asks_again(fake_llm, levelled):
    state, replies = run(["oi", "1", AD, "sei usar computador"])
    assert state["step"] == "vaga_pick" and "pick" in replies[0]
    state, replies = run(["9"], state)
    assert state["step"] == "vaga_pick" and "de 1 a 4" in bodies(replies)[0]


def test_levels_are_asked_only_where_they_make_sense(fake_llm, levelled):
    state, replies = run(["oi", "1", AD, "1 2 4"])          # degree, Excel, English
    assert state["step"] == "vaga_level"
    assert "Excel" in bodies(replies)[0] and "A vaga pede: avançado" in bodies(replies)[0]
    assert buttons(replies[0]) == ["Básico", "Intermédio", "Avançado"]
    state, replies = run(["intermédio"], state)
    assert "Inglês" in bodies(replies)[0]
    assert buttons(replies[0]) == ["Básico", "Intermédio", "Fluente", "Nativo"]
    state, replies = run(["Fluente"], state)
    assert state["step"] == "cv_profile"
    assert [(p["text"], p["level"]) for p in state["picked"]] == [
        ("Licenciatura em Contabilidade", ""), ("Excel", "intermedio"), ("Inglês", "fluente")]


def test_a_level_can_be_skipped_or_must_be_a_real_level(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "2"])
    state, replies = run(["muito"], state)                   # not a level
    assert state["step"] == "vaga_level" and "saltar" in bodies(replies)[0]
    state, _ = run(["saltar"], state)
    assert state["step"] == "cv_profile" and state["picked"][0]["level"] == ""


def test_nenhuma_asks_for_their_own_skills_instead(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "nenhuma", "estudante"])
    assert state["picked"] == [] and len(state["unpicked"]) == 4
    keys = [k for k, _ in state["vq"]]
    assert "competencias" in keys and not any(k.startswith(flow.REQ_PREFIX) for k in keys)


def test_an_ad_with_no_skills_goes_straight_to_the_interview(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {
        "is_job_ad": True, "job_title": "Motorista", "requirements": [
            {"text": "Residir na Matola", "kind": "required", "type": "condition", "level": "", "scale": "none"}]})
    state, replies = run(["oi", "1", AD])
    assert state["step"] == "cv_profile" and "Motorista" in bodies(replies)[0]


# ---------- the interview and the CV ----------

def test_ticked_skills_become_answers_and_required_ones_get_a_where_question(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "1 2 3 4", "avançado", "básico", "fluente", "estudante"])
    assert state["answers"]["competencias"] == (
        "Licenciatura em Contabilidade; Excel (nível: avançado); Python (nível: básico); "
        "Inglês (nível: fluente) (confirmadas pela pessoa)")
    keys = [k for k, _ in state["vq"]]
    # required, not languages, at most 3: degree, Excel, Python
    assert [k for k in keys if k.startswith(flow.REQ_PREFIX)] == [
        flow.REQ_PREFIX + "Licenciatura em Contabilidade", flow.REQ_PREFIX + "Excel", flow.REQ_PREFIX + "Python"]
    assert "competencias" not in keys


def test_the_where_question_is_optional(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "2", "avançado", "estudante"] + STUDENT)
    key, body = flow._questions(state)[state["q"]]
    assert key == flow.REQ_PREFIX + "Excel" and "Onde usou" in body
    state, replies = run(["saltar"], state)
    assert key not in state["answers"]
    assert "Excel (nível: avançado)" in state["answers"]["competencias"]     # the skill stays


def test_the_draft_is_aimed_at_the_vacancy_and_offers_the_comparison(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "2", "intermédio", "estudante"] + STUDENT)
    state, replies = answer_rest(state)
    assert state["step"] == "cv_review"
    draft = [c for c in fake_llm.calls if c["schema"] is llm.CV_SCHEMA][-1]
    assert "Contabilista Júnior" in draft["system"] and "Excel (obrigatório)" in draft["system"]
    assert "A pessoa confirmou: Excel (nível: intermédio)" in draft["system"]
    assert "NÃO tem: Licenciatura em Contabilidade; Python; Inglês" in draft["system"]
    assert "*comparar*" in bodies(replies)[-1]
    assert buttons(last_text(replies)) == ["Está bom", "Mais curto", "Ver o que falta"]
    state, replies = run(["comparar"], state)
    assert "Cumpre" in bodies(replies)[0]


def test_the_cv_never_claims_more_than_the_person_said(fake_llm, levelled, monkeypatch):
    bold = json.loads(json.dumps(FAKE_CV))
    bold["skills"] = ["Excel avançado (tabelas dinâmicas)", "Programação: Python, SQL", "Primavera"]
    bold["languages"] = ["Português (nativo)", "Inglês (fluente)"]
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: json.loads(json.dumps(bold)))
    state, _ = run(["oi", "1", AD, "2 4", "intermédio", "básico", "estudante"] + STUDENT)
    state, _ = answer_rest(state)
    cv = state["cv"]
    assert "Excel intermédio (tabelas dinâmicas)" in cv["skills"]        # lowered to their level
    assert "Programação: SQL" in cv["skills"]                              # Python: they said no
    assert "Inglês (básico)" in cv["languages"] and "Português (nativo)" in cv["languages"]


def test_their_own_words_can_still_add_a_skill_they_did_not_tick(fake_llm, levelled, monkeypatch):
    cv = json.loads(json.dumps(FAKE_CV))
    cv["skills"] = ["Excel", "Python"]
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: json.loads(json.dumps(cv)))
    state, _ = run(["oi", "1", AD, "2", "avançado", "estudante", "Ana Machava", "84 123 4567",
                    "Licenciatura em Contabilidade, UEM", "Estágio na KPMG, automatizei relatórios com Python"])
    state, _ = answer_rest(state)
    assert "Python" in state["cv"]["skills"]


def test_an_edit_cannot_raise_a_level_either(fake_llm, levelled, monkeypatch):
    state, _ = run(["oi", "1", AD, "2", "básico", "estudante"] + STUDENT)
    state, _ = answer_rest(state)
    revised = json.loads(json.dumps(state["cv"]))
    revised["skills"] = ["Excel avançado"]
    monkeypatch.setattr(llm, "revise_cv", lambda *a, **k: json.loads(json.dumps(revised)))
    state, _ = run(["mais formal"], state)
    assert state["cv"]["skills"] == ["Excel básico"]


def test_a_plain_cv_interview_has_no_vacancy_in_the_prompt(fake_llm):
    state, replies = run(["oi", "2", "estudante"] + STUDENT + ["Excel", "Português"])
    assert state["step"] == "cv_review"
    draft = [c for c in fake_llm.calls if c["schema"] is llm.CV_SCHEMA][-1]
    assert "O CV é para esta vaga" not in draft["system"]
    assert "*comparar*" not in bodies(replies)[-1]
    assert buttons(last_text(replies)) == ["Está bom", "Mais curto", "Mais formal"]


def test_the_ai_interview_asks_about_what_was_ticked(fake_llm, levelled, monkeypatch):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    fake_llm.next_qs = [("excel", "Onde usou Excel?")]
    state, _ = run(["oi", "1", AD, "2", "avançado", "estudante", "Ana Machava", "84 123 4567"])
    assert state["interview"] == "ai"
    ask = [c for c in fake_llm.calls if c["schema"] is llm.NEXT_Q_SCHEMA][-1]
    assert "A pessoa candidata-se a esta vaga" in ask["system"]
    assert "A pessoa confirmou: Excel (nível: avançado)" in ask["system"]
    assert "Não perguntes pelos requisitos que disse não ter" in ask["system"]
    assert "competencias: Excel (nível: avançado)" in ask["user"]


# ---------- with a CV, and starting over ----------

def test_with_a_cv_option_one_compares_and_can_reuse_the_ad(fake_llm):
    state, _ = run(["oi", "1", "ja tenho cv",
                    "João Cossa. Técnico de vendas na Vodacom 2021-2023. Excel, atendimento.", AD])
    state, replies = run(["menu", "1"], state)
    assert state["step"] == "gap_ad" and "mesma" in bodies(replies)[0]
    state, replies = run(["mesma"], state)
    assert "Cumpre" in bodies(replies)[0]


def test_starting_a_cv_without_a_vacancy_forgets_the_old_one(fake_llm, levelled):
    state, _ = run(["oi", "1", AD, "2", "avançado"])
    state, _ = run(["menu", "2"], state)
    assert not state.get("for_job") and "job_reqs" not in state and "picked" not in state
