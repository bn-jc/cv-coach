"""Vacancy first: the person pastes an ad, ticks which of the requirements
that matter most they really have, taps their level or situation, adds
their other skills in their own words, and Lena writes a CV aimed at the
vacancy that never claims more than they said."""
import json

import pytest

import flow
import gap
import llm
from conftest import FAKE_CV
from test_flow import AD
from test_payments import run
from test_flow import texts

STUDENT = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio na KPMG, 2023"]
LEVELS = ["Básico", "Intermédio", "Avançado"]
LANGS = ["Básico", "Intermédio", "Fluente", "Nativo"]
YEARS = ["Menos de 1 ano", "1 a 2 anos", "3 a 5 anos", "Mais de 5 anos"]


def req(text, importance, group, options=(), level="", kind="required", type_="skill"):
    return {"text": text, "kind": kind, "type": type_, "level": level, "options": list(options),
            "group": group, "importance": importance}


AD_READ = {"is_job_ad": True, "job_title": "Contabilista Júnior", "requirements": [
    req("Licenciatura em Contabilidade", 5, "Formação", ["Concluída", "Em curso"]),
    req("Excel", 5, "Informática", LEVELS, level="avançado"),
    req("Primavera", 4, "Informática", LEVELS),
    req("Experiência em contabilidade", 4, "Experiência", YEARS, level="2 anos"),
    req("Inglês", 3, "Línguas", LANGS, level="fluente", kind="advantage"),
    req("Carta de condução", 2, "Outros", ["Categoria A", "Categoria B", "Categoria C"], kind="advantage"),
    req("Pontualidade", 1, "Competências"),
    req("Residir em Maputo", 1, "Outros", type_="condition"),
]}
# Shown, grouped: 1 Licenciatura, 2 Experiência, 3 Excel, 4 Primavera, 5 Inglês


@pytest.fixture
def ad_read(monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: json.loads(json.dumps(AD_READ)))


def bodies(replies):
    return [r["body"] for r in replies if r.get("type") == "text"]


def last_text(replies):
    return [r for r in replies if r.get("type") == "text"][-1]


def buttons(reply):
    return [b["label"] for b in reply.get("buttons") or []]


def keys(state):
    return [k for k, _ in flow._questions(state)]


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


# ---------- only what matters most, grouped ----------

def test_the_tick_list_has_only_the_most_important_requirements_grouped(fake_llm, ad_read):
    state, replies = run(["oi", "1", AD])
    assert state["step"] == "vaga_pick"
    msg = replies[0]
    assert msg["body"].startswith("Vaga: *Contabilista Júnior*.\nO mais importante para esta vaga (*essencial* é o centro da função):\n")
    # a heading only where a group has two or more: a small phone isn't filled with headings
    assert ("1 Licenciatura em Contabilidade · essencial\n2 Experiência em contabilidade (2 anos) · importante\n"
            "*Informática*\n3 Excel (avançado) · essencial\n4 Primavera · importante\n5 Inglês (fluente) · vantagem"
            ) in msg["body"]
    for minor in ("Carta de condução", "Pontualidade", "Residir"):     # low importance, or a condition
        assert minor not in msg["body"]
    assert msg["body"].endswith("Responda com os números do que tem mesmo (ex.: *1 3*), ou *nenhuma*. "
                                "Só o que é verdade entra no CV; as suas outras competências vêm a seguir.")
    assert msg["web_body"] == ("Vaga: *Contabilista Júnior*.\nO mais importante para esta vaga (*essencial* é o centro da função). Toque no que tem mesmo e depois em *Confirmar*. "
                               "Só o que é verdade entra no CV; as suas outras competências vêm a seguir.")
    # website: toggles, the two Informática ones under their heading, then Confirmar
    assert [(p["send"], p.get("group")) for p in msg["pick"]] == [
        ("1", None), ("2", None), ("3", "Informática"), ("4", "Informática"), ("5", None)]
    assert buttons(msg) == ["Nenhuma"]


def test_one_group_needs_no_headings(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {
        "is_job_ad": True, "job_title": "Analista", "requirements": [
            req("Excel", 5, "Informática", LEVELS), req("SQL", 4, "Informática", LEVELS)]})
    state, replies = run(["oi", "1", AD])
    assert "*Informática*" not in replies[0]["body"] and "1 Excel · essencial\n2 SQL · importante" in replies[0]["body"]
    assert "group" not in replies[0]["pick"][0]


@pytest.mark.parametrize("typed", ["3 5", "3,5", "35", "3 e 5"])
def test_picks_can_be_typed_many_ways(fake_llm, ad_read, typed):
    state, _ = run(["oi", "1", AD, typed])
    assert [p["text"] for p in state["picked"]] == ["Excel", "Inglês"]
    assert state["unpicked"] == ["Licenciatura em Contabilidade", "Experiência em contabilidade", "Primavera"]


def test_an_unclear_pick_asks_again(fake_llm, ad_read):
    state, replies = run(["oi", "1", AD, "sei usar computador"])
    assert state["step"] == "vaga_pick" and "pick" in replies[0]
    state, replies = run(["9"], state)
    assert state["step"] == "vaga_pick" and "de 1 a 5" in bodies(replies)[0]


# ---------- choices that fit each requirement ----------

def test_each_requirement_gets_its_own_choices(fake_llm, ad_read):
    state, replies = run(["oi", "1", AD, "1 2 3 5"])
    assert bodies(replies)[0] == ("Agora 5 perguntas rápidas sobre a vaga; depois, algumas sobre si. "
                                  "Enganou-se? Escreva *mudar*.\n"
                                  "1/5 *Licenciatura em Contabilidade*: concluída ou em curso?")
    assert buttons(replies[0]) == ["Concluída", "Em curso", "Saltar"]     # room for Saltar
    state, replies = run(["Concluída"], state)
    assert bodies(replies)[0] == "2/5 *Experiência em contabilidade*: há quanto tempo? A vaga pede: 2 anos."
    assert buttons(replies[0]) == YEARS
    state, replies = run(["1 a 2 anos"], state)
    assert bodies(replies)[0] == "3/5 Qual é o seu nível de *Excel*? A vaga pede: avançado."
    assert buttons(replies[0]) == LEVELS
    state, replies = run(["intermédio"], state)
    assert bodies(replies)[0].startswith("4/5 Qual é o seu nível de *Inglês*?")
    assert buttons(replies[0]) == LANGS
    state, replies = run(["Fluente"], state)
    assert state["step"] == "vaga_other" and bodies(replies)[0].startswith("5/5 Que outras competências")
    assert [(p["text"], p["level"]) for p in state["picked"]] == [
        ("Licenciatura em Contabilidade", "Concluída"), ("Experiência em contabilidade", "1 a 2 anos"),
        ("Excel", "Intermédio"), ("Inglês", "Fluente")]


@pytest.mark.parametrize("typed, chosen", [("1 a 2", "1 a 2 anos"), ("2", "1 a 2 anos"),
                                           ("mais de 5", "Mais de 5 anos"), ("3 a 5 anos", "3 a 5 anos")])
def test_a_choice_can_be_typed(fake_llm, ad_read, typed, chosen):
    state, _ = run(["oi", "1", AD, "2", typed])
    assert state["picked"][0]["level"] == chosen


def test_a_level_understands_typos_and_can_be_skipped(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "3", "avancdo"])
    assert state["picked"][0]["level"] == "Avançado"
    state, replies = run(["oi", "1", AD, "3", "muito"])              # not a choice
    assert state["step"] == "vaga_level" and "saltar" in bodies(replies)[0]
    state, _ = run(["saltar"], state)
    assert state["step"] == "vaga_other" and state["picked"][0]["level"] == ""


# ---------- the rest, in their own words ----------

def test_their_other_skills_come_in_their_own_words(fake_llm, ad_read):
    state, replies = run(["oi", "1", AD, "3", "Avançado"])
    assert state["step"] == "vaga_other" and buttons(replies[0]) == ["Saltar", "Mudar o que marquei"]
    state, replies = run(["Word, atendimento ao cliente", "estudante"], state)
    assert state["answers"]["competencias"] == (
        "Excel (Avançado) (confirmadas pela pessoa). Outras: Word, atendimento ao cliente")
    assert "competencias" not in keys(state)          # not asked twice


def test_nothing_ticked_still_lets_them_add_their_skills(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "nenhuma"])
    assert state["step"] == "vaga_other" and state["picked"] == []
    state, _ = run(["saltar", "estudante"], state)
    assert "competencias" not in state["answers"]


def test_an_ad_with_no_skills_goes_straight_to_the_interview(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {
        "is_job_ad": True, "job_title": "Motorista", "requirements": [
            req("Residir na Matola", 3, "Outros", type_="condition")]})
    state, replies = run(["oi", "1", AD, "estudante"])
    assert "competencias" in keys(state)              # asked the usual way


# ---------- follow-ups written for each person ----------

def test_where_questions_only_for_ticked_tools_and_skills(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "1 2 3 4 5", "saltar", "saltar", "saltar", "saltar", "saltar",
                    "saltar", "estudante"])
    assert [k for k in keys(state) if k.startswith(flow.REQ_PREFIX)] == [
        flow.REQ_PREFIX + "Excel", flow.REQ_PREFIX + "Primavera"]    # not the degree, years or English


def test_the_ai_writes_the_where_questions_for_this_person(fake_llm, ad_read):
    fake_llm.proof = [{"skill": "Excel", "question": "No estágio da KPMG, usou Excel para quê?",
                       "example": "reconciliei contas com tabelas dinâmicas"}]
    state, replies = run(["oi", "1", AD, "3 4", "avançado", "básico", "saltar", "estudante"] + STUDENT)
    assert state["vq"][state["q"]][0] == flow.REQ_PREFIX + "Excel"
    assert bodies(replies)[0].endswith("No estágio da KPMG, usou Excel para quê?\n"
                                       "Ex.: reconciliei contas com tabelas dinâmicas")
    assert buttons(replies[0]) == ["Saltar"]
    call = [c for c in fake_llm.calls if c["schema"] is llm.PROOF_SCHEMA][0]
    assert "Estágio na KPMG" in call["user"] and "Excel\nPrimavera" in call["user"]
    state, replies = run(["Reconciliações"], state)                 # Primavera: not written, plain one
    assert "Onde usou ou aprendeu *Primavera*?" in bodies(replies)[0]
    assert fake_llm.count(llm.PROOF_SCHEMA) == 1                   # one call for all


def test_what_they_already_told_is_not_asked_again(fake_llm, ad_read):
    answers = STUDENT[:3] + ["Estágio na KPMG, 2023: lancei facturas no Primavera"]
    state, replies = run(["oi", "1", AD, "3 4", "avançado", "básico", "saltar", "estudante"] + answers)
    proof = [k for k in keys(state) if k.startswith(flow.REQ_PREFIX)]
    assert proof == [flow.REQ_PREFIX + "Excel"]
    n = len(keys(state))
    assert bodies(replies)[0].startswith(f"5/{n} ")               # renumbered


def test_plain_where_questions_if_the_ai_fails(fake_llm, ad_read, monkeypatch):
    def boom(*a, **k):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "proof_questions", boom)
    state, replies = run(["oi", "1", AD, "3", "avançado", "saltar", "estudante"] + STUDENT)
    assert "Onde usou ou aprendeu *Excel*?" in bodies(replies)[0]


def test_the_where_question_is_optional(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "3", "avançado", "saltar", "estudante"] + STUDENT)
    key = flow._questions(state)[state["q"]][0]
    assert key == flow.REQ_PREFIX + "Excel"
    state, _ = run(["saltar"], state)
    assert key not in state["answers"]
    assert "Excel (Avançado)" in state["answers"]["competencias"]       # the skill stays


# ---------- the CV ----------

def test_the_draft_is_aimed_at_the_vacancy_and_offers_the_comparison(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "3", "intermédio", "saltar", "estudante"] + STUDENT)
    state, replies = answer_rest(state)
    assert state["step"] == "cv_review"
    draft = [c for c in fake_llm.calls if c["schema"] is llm.CV_SCHEMA][-1]
    assert "Contabilista Júnior" in draft["system"] and "Excel (obrigatório)" in draft["system"]
    assert "A pessoa confirmou: Excel (Intermédio)" in draft["system"]
    assert "NÃO tem: Licenciatura em Contabilidade; Experiência em contabilidade; Primavera; Inglês" in draft["system"]
    assert "Carta de condução" not in draft["system"].split("NÃO tem")[1]   # never shown: not a "no"
    assert "*comparar*" in bodies(replies)[-1]
    assert buttons(last_text(replies)) [:3] == ["Está bom", "Mais curto", "Mais formal"] and buttons(last_text(replies))[-1] == "Ver o que falta"
    state, replies = run(["comparar"], state)
    assert "Cumpre" in bodies(replies)[0]


def test_the_cv_never_claims_more_than_the_person_said(fake_llm, ad_read, monkeypatch):
    bold = json.loads(json.dumps(FAKE_CV))
    bold["skills"] = ["Excel avançado (tabelas dinâmicas)", "Software: Primavera, Sage"]
    bold["languages"] = ["Português (nativo)", "Inglês (fluente)"]
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: json.loads(json.dumps(bold)))
    state, _ = run(["oi", "1", AD, "3 5", "intermédio", "básico", "saltar", "estudante"] + STUDENT)
    state, _ = answer_rest(state)
    cv = state["cv"]
    assert "Excel intermédio (tabelas dinâmicas)" in cv["skills"]        # lowered to their level
    assert "Software: Sage" in cv["skills"]                                # Primavera: not ticked
    assert "Inglês (básico)" in cv["languages"] and "Português (nativo)" in cv["languages"]


def test_their_own_words_can_still_add_a_skill_they_did_not_tick(fake_llm, ad_read, monkeypatch):
    cv = json.loads(json.dumps(FAKE_CV))
    cv["skills"] = ["Excel", "Primavera"]
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: json.loads(json.dumps(cv)))
    state, _ = run(["oi", "1", AD, "3", "avançado", "lancei facturas no Primavera", "estudante"] + STUDENT)
    state, _ = answer_rest(state)
    assert "Primavera" in state["cv"]["skills"]


def test_an_edit_cannot_raise_a_level_either(fake_llm, ad_read, monkeypatch):
    state, _ = run(["oi", "1", AD, "3", "básico", "saltar", "estudante"] + STUDENT)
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
    assert buttons(last_text(replies))[:3] == ["Está bom", "Mais curto", "Mais formal"]


def test_the_ai_interview_asks_about_what_was_ticked(fake_llm, ad_read, monkeypatch):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    fake_llm.next_qs = [("excel", "Onde usou Excel?")]
    state, _ = run(["oi", "1", AD, "3", "avançado", "Word", "estudante", "Ana Machava", "84 123 4567"])
    assert state["interview"] == "ai"
    ask = [c for c in fake_llm.calls if c["schema"] is llm.NEXT_Q_SCHEMA][-1]
    assert "A pessoa confirmou: Excel (Avançado)" in ask["system"]
    assert "Não perguntes pelos requisitos que disse não ter" in ask["system"]
    assert "competencias: Excel (Avançado) (confirmadas pela pessoa). Outras: Word" in ask["user"]


# ---------- the website's live preview ----------

def test_the_preview_fills_in_from_their_answers(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "3", "intermédio", "Word", "estudante", "Ana Machava", "84 123 4567",
                    "Licenciatura em Contabilidade, UEM"])
    p = flow.preview(state)
    assert p["name"] == "Ana Machava" and p["contact"] == "84 123 4567" and p["job"] == "Contabilista Júnior"
    assert p["sections"][0] == {"title": "Competências", "lines": ["Excel (Intermédio)", "Word"]}
    assert {"title": "Formação", "lines": ["Licenciatura em Contabilidade, UEM"]} in p["sections"]


def test_no_preview_outside_the_interview(fake_llm, ad_read):
    assert flow.preview(run(["oi"])[0]) is None
    assert flow.preview(run(["oi", "1", AD])[0]) is None        # nothing of theirs yet
    state, _ = run(["oi", "2", "estudante"] + STUDENT + ["Excel", "Português"])
    assert state["step"] == "cv_review" and flow.preview(state) is None


# ---------- with a CV, and starting over ----------

def test_with_a_cv_option_one_compares_and_can_reuse_the_ad(fake_llm):
    state, _ = run(["oi", "1", "ja tenho cv",
                    "João Cossa. Técnico de vendas na Vodacom 2021-2023. Excel, atendimento.", AD])
    state, replies = run(["menu", "1"], state)
    assert state["step"] == "gap_ad" and "mesma" in bodies(replies)[0]
    state, replies = run(["mesma"], state)
    assert "Cumpre" in bodies(replies)[0]


def test_starting_a_cv_without_a_vacancy_forgets_the_old_one(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "3", "avançado", "Word"])
    state, _ = run(["menu", "2"], state)
    for k in ("for_job", "job_reqs", "picked", "other_skills"):
        assert k not in state


def test_a_choice_already_in_the_requirement_is_not_repeated(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {
        "is_job_ad": True, "job_title": "Vendedor", "requirements": [
            req("12ª classe concluída", 5, "Formação", ["Concluída", "Em curso"])]})
    state, _ = run(["oi", "1", AD, "1", "Concluída", "saltar", "estudante"])
    assert state["answers"]["competencias"].startswith("12ª classe concluída (confirmadas")


def test_a_category_question_and_no_count_for_a_single_question(fake_llm, monkeypatch):
    monkeypatch.setattr(llm, "extract_requirements", lambda ad: {
        "is_job_ad": True, "job_title": "Motorista", "requirements": [
            req("Carta de condução", 5, "Outros", ["Categoria A", "Categoria B", "Categoria C"])]})
    state, replies = run(["oi", "1", AD, "1"])
    assert bodies(replies)[0].endswith("1/2 *Carta de condução*: que categoria?")
    state, replies = run(["oi", "1", AD, "nenhuma"])
    assert bodies(replies)[0].startswith("Que outras competências")      # one question: no "1/1"


@pytest.mark.parametrize("step_msgs, first", [
    (["3 5"], "Agora 2 perguntas rápidas"),                          # Excel not answered yet: asked
    (["3 5", "avançado", "fluente"], "Que outras competências")])     # Excel answered: kept, not asked again
def test_mudar_reopens_the_list_with_the_earlier_ticks(fake_llm, ad_read, step_msgs, first):
    state, _ = run(["oi", "1", AD] + step_msgs)
    assert state["step"] in ("vaga_level", "vaga_other")
    state, replies = run(["mudar"], state)
    assert state["step"] == "vaga_pick" and "picked" not in state
    assert [p["send"] for p in replies[0]["pick"] if p.get("on")] == ["3", "5"]
    assert "Antes marcou: 3 5." in replies[0]["body"]
    state, replies = run(["3"], state)                                   # now only Excel
    assert [p["text"] for p in state["picked"]] == ["Excel"]
    assert bodies(replies)[0].startswith(first)


def test_a_wrong_choice_mentions_how_to_change(fake_llm, ad_read):
    state, replies = run(["oi", "1", AD, "3", "muito"])
    assert "*mudar*" in bodies(replies)[0] and state["step"] == "vaga_level"


@pytest.mark.parametrize("typed", ["umas semanas", "6 meses", "pouco tempo"])
def test_weeks_or_months_mean_under_a_year(fake_llm, ad_read, typed):
    state, _ = run(["oi", "1", AD, "2", typed])
    assert state["picked"][0]["level"] == "Menos de 1 ano"


def test_the_preview_adds_what_they_told_the_ai_about_skills(fake_llm, ad_read, monkeypatch):
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", True)
    fake_llm.next_qs = [("competencias", "Que ferramentas usa?"), ("extras", "Fez voluntariado?")]
    state, replies = run(["oi", "1", AD, "3", "avançado", "saltar", "estudante", "Ana Machava", "84 123 4567"])
    assert bodies(replies)[0] == "Agora até 8 perguntas sobre si.\n1/8 Que ferramentas usa?"
    state, _ = run(["Word e PowerPoint"], state)
    lines = flow.preview(state)["sections"][0]["lines"]
    assert lines == ["Excel (Avançado)", "Word e PowerPoint"]


def test_mudar_keeps_the_answers_already_given(fake_llm, ad_read):
    """Reported: adding one skill after 'mudar' asked every quick question again."""
    state, _ = run(["oi", "1", AD, "3 5", "avançado", "fluente"])
    assert state["step"] == "vaga_other"
    state, _ = run(["mudar"], state)
    state, replies = run(["3 4 5"], state)                      # Primavera added
    assert bodies(replies)[0].startswith("Agora 2 perguntas rápidas")   # Primavera + other skills
    assert "*Primavera*" in bodies(replies)[0]
    assert {p["text"]: p["level"] for p in state["picked"]}["Excel"] == "Avançado"   # kept


def test_after_the_ticks_a_compatibility_score_weighted_by_importance(fake_llm, ad_read):
    """Licenciatura (5) and Excel (5) ticked of Licenciatura 5, Excel 5, Primavera 4,
    Experiência 4, Inglês 3 (advantage: 1.5), Carta 2 (advantage: 1), Pontualidade 1."""
    state, _ = run(["oi", "1", AD, "1 3", "concluída", "avançado"])
    state, replies = run(["saltar"], state)
    body = bodies(replies)[0]
    assert body.startswith("*Compatibilidade com a vaga: 47%*, pelo que marcou.")   # 10 of 21.5
    assert "Falta o essencial" not in body
    state, _ = run(["oi", "1", AD, "2"])
    state, _ = run(["1 a 2 anos", "saltar"], state)
    assert state["step"] == "cv_profile"
    pct, lacking = flow._self_score(state)
    assert lacking == ["Licenciatura em Contabilidade", "Excel"]


def test_the_importance_labels():
    assert [gap.importance_label(w) for w in (5, 4, 3, 2, 1)] == ["essencial", "importante", "importante", "útil", "útil"]
    assert gap.importance_label(5, "advantage") == "vantagem"
    assert gap.score([{"importance": 5, "kind": "required", "status": "matched"},
                      {"importance": 5, "kind": "required", "status": "partial"}]) == 75
    assert gap.score([]) is None


def test_interview_practice_asks_which_interview_and_uses_the_vacancy_and_cv(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD, "nenhuma", "saltar", "ja trabalho"])
    state["cv"] = dict(FAKE_CV)
    state["step"] = "menu"
    state, replies = run(["4"], state)
    assert state["step"] == "iv_pick" and texts(replies)[0].startswith("Para que entrevista")
    assert buttons(replies[0])[0] == "Vaga: Contabilista Júnior"
    state, replies = run(["mesma"], state)
    assert texts(replies)[0].startswith("Treino para: *Contabilista*")
    ctx = [c for c in fake_llm.calls if c["kind"] == "interview_questions"][-1]["user"]
    assert "Contabilista Júnior" in ctx and "Licenciatura em Contabilidade (essencial)" in ctx
    assert "CV da pessoa:" in ctx and FAKE_CV["name"] in ctx
    run(["Trabalhei na contabilidade de uma loja."], state)
    fb = [c for c in fake_llm.calls if c["kind"] == "interview_feedback"][-1]
    assert "Contabilista Júnior" in fb["user"] and "Nunca inventes" in fb["system"]


def test_interview_practice_for_a_role_without_a_vacancy(fake_llm):
    state, replies = run(["oi", "4"])
    assert buttons(replies[0]) == ["Colar outra vaga", "Sem vaga: uma função"]
    state, replies = run(["funcao"], state)
    assert "Maputo" not in str(replies) and replies[0]["pick"][0]["label"] == "Estágio"
    state, replies = run(["Estágio em contabilidade no BCI"], state)
    assert state["step"] == "interview"
    ctx = [c for c in fake_llm.calls if c["kind"] == "interview_questions"][-1]["user"]
    assert "Entrevista para: Estágio em contabilidade no BCI" in ctx


def test_treinar_entrevista_after_a_letter_goes_straight_to_that_vacancy(fake_llm, ad_read):
    state, _ = run(["oi", "1", AD])
    state["step"] = "menu"
    state, replies = run(["4 mesma"], state)
    assert state["step"] == "interview"
