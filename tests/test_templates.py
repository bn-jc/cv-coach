"""Ready-made CVs for practical jobs: only personal questions, tasks ticked
from the template, and the AI writes the final draft."""
import pytest
import flow
import llm
import templates
from test_payments import run, texts
from test_web import app_db, client, say  # noqa: F401

MOTORISTA = ["oi", "2", "motorista"]
ANSWERS = ["João Cossa", "84 123 4567, Maputo", "Transportes Lalgy, 2018-2024", "1 3, conduzo camiões-cisterna",
           "12ª classe", "nao", "Categoria C (pesados)", "Mais de 5 anos", "1 3", "1 4", "1 3"]


def buttons(reply):
    return [b["label"] for b in reply.get("buttons", [])]


def test_every_template_is_complete():
    assert len(templates.TEMPLATES) == 15
    for key, tpl in templates.TEMPLATES.items():
        assert tpl["name"] and tpl["words"] and tpl["work_ex"] and tpl["cert_ex"], key
        assert 5 <= len(tpl["items"]) <= 9, key                  # the tick reply reads the digits 1-9
        for k, label, question, opts in tpl["extras"]:
            assert label and question.endswith("?") and 2 <= len(opts) <= 4, key
        assert templates.find(tpl["name"]) == key, key          # its own name finds it


@pytest.mark.parametrize("typed, key", [
    ("sou motorista", "motorista"), ("Empregada doméstica", "empregada"), ("empregada de mesa", "empregado_mesa"),
    ("babá", "ama"), ("garçom", "empregado_mesa"), ("pedreiro", "pedreiro"), ("7", "motorista"), ("soldador", "serralheiro"),
    ("contabilista", None), ("16", None), ("empregada", None)])     # "empregada" alone: employed
def test_a_job_is_found_by_number_or_name(typed, key):
    assert templates.find(typed) == key


def test_the_profile_question_offers_practical_jobs_only_without_a_vacancy(fake_llm):
    state, replies = run(["oi", "2"])
    assert texts(replies)[0] == "Antes de começar: qual é o seu caso?"
    assert buttons(replies[0])[-1] == "Pedreiro, motorista…"
    state, replies = run(["oficio"], state)
    assert state["step"] == "tpl_pick"
    body = texts(replies)[0]
    assert body.startswith("Para que trabalho é o CV?\n1 Pedreiro(a)\n2 Carpinteiro(a)")
    assert "15 Vendedor(a) / Caixa" in body and "6 Serralheiro" in body and "*outro*" in body
    assert buttons(replies[0]) == ["Outro trabalho"]                   # WhatsApp: numbers in the text
    assert len(replies[0]["web_buttons"]) == 16                        # website: all 15 + Outro


def test_typing_the_job_at_the_profile_question_starts_its_template(fake_llm):
    state, replies = run(MOTORISTA)
    assert state["step"] == "tpl_q" and state["tpl"] == "motorista"
    assert texts(replies)[0] == ("As tarefas de motorista já estão escritas: só tem de tocar no que faz. "
                                 "São 11 perguntas rápidas.\n\n1/11 Qual é o seu nome completo?")


def test_a_job_not_on_the_list_goes_to_the_normal_cv(fake_llm):
    state, replies = run(["oi", "2", "oficio", "outro"])
    assert state["step"] == "cv_q" and state["profile"] == "worker" and "tpl" not in state


def test_the_motorista_path_end_to_end(fake_llm):
    state, replies = run(MOTORISTA + ANSWERS[:3])
    tick = replies[0]
    assert tick["body"].startswith("4/11 O que faz como motorista?\n1 Conduzir com segurança e pontualidade")
    assert "(ex.: *1 3, conduzo camiões-cisterna*)" in tick["body"] and "Só o que é verdade entra no CV." in tick["body"]
    assert tick["pick_extra"] and "Escreva na caixa antes de *Confirmar*" in tick["web_body"]
    assert [p["label"] for p in tick["pick"]][:2] == ["Conduzir com segurança e pontualidade", "Transportar pessoas"]
    assert buttons(tick) == ["Nenhuma"]
    state, replies = run([ANSWERS[3]], state)
    assert texts(replies)[0] == "5/11 Até onde estudou?\nEnganou-se nas tarefas? Escreva *mudar*."
    assert buttons(replies[0]) == templates.SCHOOLING + ["Saltar"]
    state, replies = run(ANSWERS[4:6], state)
    assert texts(replies)[0] == "7/11 Que carta de condução tem?"
    state, replies = run(ANSWERS[6:8], state)
    assert texts(replies)[0].startswith("9/11 Que qualidades tem como motorista?")
    state, replies = run(ANSWERS[8:10], state)
    assert texts(replies)[0].startswith("11/11 (a última) Que línguas fala?\n1 Português")
    state, replies = run([ANSWERS[10]], state)
    assert state["step"] == "cv_review"
    a = state["answers"]
    assert a["tarefas"] == ("Tarefas e competências como Motorista (confirmadas pela pessoa): Conduzir com "
                            "segurança e pontualidade; Transportar e entregar mercadoria; conduzo camiões-cisterna")
    assert a["linguas"] == "Português, Changana" and "certificados" not in a
    call = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]
    assert "trabalho prático: Motorista" in call["system"] and "nunca acrescentes tarefas" in call["system"]
    assert "Carta de condução: Categoria C (pesados)" in call["user"]           # under its label
    assert "Anos a conduzir: Mais de 5 anos" in call["user"] and "Escolaridade: 12ª classe" in call["user"]
    assert state["cv"]["extras"][-1] == "Referências disponíveis a pedido"   # never asked for
    review = replies[-2] if replies[-1]["type"] == "event" else replies[-1]
    assert "*destacar a carta de condução*" in review["body"] and "Excel" not in review["body"]
    assert buttons(review) [:3] == ["Está bom", "Mais curto", "Mais longo"]


def test_unticked_tasks_are_kept_out_of_the_cv(fake_llm, monkeypatch):
    cv = {"name": "João", "contact": "", "summary": "", "experience": [], "education": [], "projects": [],
          "skills": ["Transportar pessoas", "Conduzir com segurança e pontualidade"], "certifications": [],
          "languages": [], "extras": []}
    monkeypatch.setattr(llm, "draft_cv", lambda *a, **k: dict(cv))
    state, _ = run(MOTORISTA + ANSWERS)
    assert state["cv"]["skills"] == ["Conduzir com segurança e pontualidade"]   # "Transportar pessoas" not ticked


def test_no_experience_and_no_certificate_are_fine(fake_llm):
    state, replies = run(MOTORISTA + ["João Cossa", "84 123 4567", "ainda não trabalhei"])
    assert "experiencia" not in state["answers"] and texts(replies)[0].startswith("4/11")
    state, replies = run(["nenhuma", "saltar", "Não"], state)
    assert texts(replies)[0].startswith("7/11") and "tarefas" not in state["answers"]


def test_bad_answers_are_asked_again(fake_llm):
    state, replies = run(MOTORISTA + ["ok"])
    assert state["ti"] == 0                                                     # not a name
    state, replies = run(["João Cossa", "84 123 4567", "Lalgy, 2018-2024", "asdfgh"], state)
    assert texts(replies)[0].startswith("Não percebi") and state["ti"] == 3
    state, replies = run(["1", "doutoramento"], state)
    assert texts(replies)[0] == "Toque numa opção, ou em *Saltar*." and state["ti"] == 4


def test_a_typed_choice_works(fake_llm):
    state, _ = run(MOTORISTA + ANSWERS[:4] + ["12"])
    assert state["answers"]["formacao"] == "12ª classe"


def test_the_live_preview_follows_the_template(fake_llm):
    state, _ = run(MOTORISTA + ANSWERS[:7])
    p = flow.preview(state)
    titles = [s["title"] for s in p["sections"]]
    assert p["name"] == "João Cossa" and "Carta de condução" in titles and "Tarefas" in titles


def test_a_later_vacancy_or_normal_cv_forgets_the_template(fake_llm):
    state, _ = run(MOTORISTA + ANSWERS)
    state, _ = run(["menu", "2", "criar novo", "ja trabalho"], state)
    assert "tpl" not in state and "tpl_unpicked" not in state and state["interview"] != "tpl"


def test_the_website_gets_all_the_jobs_as_buttons(app_db):
    c = client(app_db[0])
    say(c, "2")
    reply = say(c, "oficio")[0]
    assert reply["body"].endswith("*Outro trabalho* está no fim.")
    assert [b["label"] for b in reply["buttons"]][:2] == ["Pedreiro(a)", "Carpinteiro(a)"] and len(reply["buttons"]) == 16


@pytest.mark.parametrize("typed, job", [("sou pedreira", "pedreira"), ("pedreiro", "pedreiro"),
                                        ("empregado doméstico", "empregado doméstico"),
                                        ("empregada doméstica", "empregada doméstica")])
def test_the_job_is_named_the_way_they_typed_it(fake_llm, typed, job):
    state, replies = run(["oi", "2", typed, "Rosa Mabunda", "84 123 4567"])
    assert texts(replies)[0].split(" ", 1)[1].startswith(f"Onde trabalhou como {job} e quanto tempo?")


def test_a_tapped_job_uses_both_forms(fake_llm):
    state, replies = run(["oi", "2", "oficio", "1", "Rosa Mabunda", "84 123 4567"])
    assert texts(replies)[0].startswith("3/9 Onde trabalhou como pedreiro(a)")


def test_mudar_goes_back_to_the_ticks_and_then_on(fake_llm):
    state, _ = run(MOTORISTA + ANSWERS[:6])                                  # now at the carta question
    assert state["ti"] == 6
    state, replies = run(["mudar"], state)
    tick = replies[0]
    assert state["ti"] == 3 and [p["send"] for p in tick["pick"] if p.get("on")] == ["1", "3"]
    assert "Antes marcou: 1 3." in tick["body"]
    state, replies = run(["2"], state)
    assert state["ti"] == 6 and texts(replies)[0] == "7/11 Que carta de condução tem?"   # back where they were
    assert state["answers"]["tarefas"].endswith(": Transportar pessoas")
    assert state["answers"]["formacao"] == "12ª classe"                       # kept


def test_typed_extras_go_with_confirmar_on_the_website(app_db):
    c = client(app_db[0])
    for m in ["2", "motorista", "João Cossa", "84 123 4567", "Lalgy, 2018-2024"]:
        reply = [r for r in say(c, m) if r["type"] == "text"][-1]
    assert reply["pick_extra"] is True                                      # chat.js sends "1 3, <typed>"


def test_no_job_yet_means_no_experience_entry_and_the_ai_is_told(fake_llm):
    """Reported: 'Ainda não trabalhei' still gave an Experiência entry 'Motorista'."""
    state, _ = run(MOTORISTA + ANSWERS[:2] + ["Ainda não trabalhei"] + ANSWERS[3:])
    facts = [c for c in fake_llm.calls if c["kind"] == "draft_cv"][-1]["user"]
    assert "Ainda não trabalhou como Motorista: 'experience' vazio" in facts
    assert "Qualidades pessoais: Pontualidade, Honestidade" in facts
    assert "Disponibilidade: Imediata, Turnos" in facts


def test_a_city_typed_alone_is_kept_with_the_phone_that_follows(fake_llm):
    """Reported: 'Maputo' was refused (no phone), then '842217064' replaced it."""
    state, replies = run(MOTORISTA + ["Benjamim Chambule", "Maputo"])
    assert state["ti"] == 1
    state, _ = run(["842217064"], state)
    assert state["answers"]["contacto"] == "842217064, Maputo"


def test_the_ready_made_cvs_are_one_tap_from_the_menu(fake_llm):
    for first in ("6", "oficio"):
        state, replies = run(["oi", first])
        assert state["step"] == "tpl_pick" and "Motorista" in [b["label"] for b in replies[0]["web_buttons"]]
    assert "6 CV pronto para ofícios" in flow.MENU
