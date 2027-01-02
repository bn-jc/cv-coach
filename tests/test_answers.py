"""Lena checks that an answer is a real answer before it goes into the CV."""
import pytest

import answers
import flow
from test_payments import run, texts


@pytest.mark.parametrize("key,msg", [
    ("nome", "Ana Machava"), ("nome", "Benjamim Jorge Chambule"), ("nome", "Ana Maria Tembe"),
    ("contacto", "849902174, Maputo"), ("contacto", "+258 84 990 2174"), ("contacto", "ana@gmail.com"),
    ("contacto", "+351 912 345 678"),
    ("formacao", "12ª classe, Escola Secundária Josina Machel, 2020"), ("formacao", "UEM"),
    ("experiencia", "nenhuma"), ("experiencia", "Não tenho"), ("experiencia", "Estágio na KPMG, 2023"),
    ("experiencia", "Vendedor na loja do meu tio, 2022-2024"),
    ("competencias", "SQL, HTML, CSS"), ("competencias", "html css js"), ("competencias", "C, R"),
    ("competencias", "Spss, Stata"), ("competencias", "Excel e Word"), ("linguas_extras", "Português"),
])
def test_real_answers_pass(key, msg):
    assert answers.problem(key, msg) is None


@pytest.mark.parametrize("key,msg,hint", [
    ("nome", "Ana", answers.NAME_HINT), ("nome", "84 123", answers.NAME_HINT),
    ("nome", "asdf qwer", answers.NAME_HINT), ("nome", "ana@gmail.com", answers.NAME_HINT),
    ("contacto", "Maputo", answers.CONTACT_HINT), ("contacto", "84 123 456", answers.SHORT_PHONE),
    ("competencias", "asdfgh", "Não percebi"), ("competencias", "kkkkk", "Não percebi"),
    ("competencias", "...", "Não percebi"), ("competencias", "ok", "Não percebi"),
    ("competencias", "Sim", "Não percebi"), ("competencias", "o que escrevo?", "Parece uma pergunta"),
    ("formacao", "?", "Parece uma pergunta"),
])
def test_nonsense_is_caught(key, msg, hint):
    assert hint in answers.problem(key, msg)


def test_a_bad_answer_is_asked_again_and_not_stored(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567"])
    state, replies = run(["asdfgh"], state)
    assert "formacao" not in state["answers"] and state["q"] == 2
    body = texts(replies)[0]
    assert body.startswith("Não percebi") and "3/6" in body          # the question is repeated
    assert "answer_rejected" in [r.get("name") for r in replies]
    state, _ = run(["Contabilidade, UEM, 3º ano"], state)
    assert state["answers"]["formacao"] == "Contabilidade, UEM, 3º ano" and state["q"] == 3


def test_name_and_contact_say_what_to_write(fake_llm):
    state, replies = run(["oi", "2", "estudante", "Ana"])
    assert texts(replies)[0] == answers.NAME_HINT and state["q"] == 0
    state, replies = run(["Ana Machava", "Maputo"], state)
    assert texts(replies)[0].startswith("Guardei *Maputo*. Falta o telefone") and state["q"] == 1
    state, replies = run(["ana arroba gmail"], state)          # not a city alone, still no phone
    assert texts(replies)[0] == answers.CONTACT_HINT


def test_gibberish_edit_request_spends_no_ai_call(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM",
                    "nenhuma", "Excel", "Português"])
    calls = len(fake_llm.calls)
    state, replies = run(["qwerty asdfgh"], state)
    assert len(fake_llm.calls) == calls and state["step"] == "cv_review"


def test_text_that_is_not_a_job_ad_is_refused(fake_llm, monkeypatch):
    import llm
    monkeypatch.setattr(llm, "extract_requirements",
                        lambda ad: {"is_job_ad": False, "job_title": "", "requirements": []})
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Contabilidade, UEM",
                    "nenhuma", "Excel", "Português", "ok", "menu", "1"])
    state, replies = run(["Olá, hoje fui à praia com os meus amigos e depois comemos matapa em casa da avó."],
                         state)
    assert texts(replies)[0] == flow.NOT_AN_AD and "job_ad" not in state
