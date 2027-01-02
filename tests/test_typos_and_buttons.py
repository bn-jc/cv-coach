"""Forgiving command matching, quick-reply buttons, and the website's extras
(short menu, folded draft, retry, link preview). The LLM is always mocked."""
import pytest
from fastapi.testclient import TestClient

import flow
import llm
import pdf
import web
from textmatch import Vocab, norm, osa

ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio de auditoria na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]
AD = ("Procuramos Contabilista Júnior em Maputo. Requisitos: Licenciatura em "
      "Contabilidade, Excel avançado, Python e SQL.")


@pytest.fixture(autouse=True)
def fake_pdf(monkeypatch):
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")


def run(messages, state=None):
    replies = []
    for m in messages:
        state, replies = flow.handle(state, m)
    return state, replies


def texts(replies):
    return [r for r in replies if r["type"] == "text"]


def last_buttons(replies):
    return [b["label"] for b in texts(replies)[-1].get("buttons", [])]


@pytest.fixture
def review(fake_llm):
    state, _ = run(["oi", "2", "estudante"] + ANSWERS)
    assert state["step"] == "cv_review"
    return state


# ---------- textmatch ----------

@pytest.mark.parametrize("raw,expected", [
    ("Olá!", "ola"), ("OK!!", "ok"), ("siim", "sim"), ("1.", "1"), ("1)", "1"),
    ("Opção 1", "opcao 1"), ("Tá bom", "ta bom"), ("  MENU  ", "menu"),
])
def test_norm(raw, expected):
    assert norm(raw) == expected


def test_osa_counts_a_swap_as_one():
    assert osa("mneu", "menu") == 1
    assert osa("vodacon", "vodacom") == 1
    assert osa("abc", "abc") == 0


def test_vocab_typos_only_on_long_enough_words():
    v = Vocab("ok", "menu")
    assert "mneu" in v and "Menu!" in v
    assert "ko" not in v              # 2-letter words must match exactly
    d = Vocab("apagar", "apagar os meus dados", fuzzy_min=10)
    assert "pagar" not in d           # short phrase: exact only
    assert "apagar os meus dado" in d


# ---------- menu ----------

@pytest.mark.parametrize("msg", ["2", "2.", "2)", "dois", "Criar CV", "criar curriculo", "2 Criar CV sem vaga", "opção 2",
                                 "Criar CV sem vaga"])
def test_menu_option_create_variants(fake_llm, msg):
    state, replies = run(["oi", msg])
    assert state["step"] == "cv_profile"                 # "Criar CV" first asks student or worker


@pytest.mark.parametrize("msg", ["menu", "Menu!", "mneu", "MENU", "voltar", "Olá!", "ola", "bom dia!", "Boa tarde"])
def test_menu_and_greeting_variants(fake_llm, msg):
    state, _ = run(["oi", "2", "estudante", "Ana Machava"])
    state, replies = flow.handle(state, msg)
    assert state["step"] == "menu"
    assert last_buttons(replies) == ["Candidatar a uma vaga", "Criar CV sem vaga", "Escrever carta",
                                     "Treinar entrevista", "Refinar CV", "Motorista, pedreiro, doméstica…"]


@pytest.mark.parametrize("msg", ["obrigado", "Obrigada!", "obg", "valeu", "Kanimambo"])
def test_thanks_gets_a_friendly_reply(fake_llm, msg):
    state, replies = run(["oi", msg])
    assert "De nada" in texts(replies)[0]["body"]
    assert state["step"] == "menu"


def test_unknown_menu_choice_still_says_so(fake_llm):
    state, replies = run(["oi", "xyz"])
    assert "Não percebi" in texts(replies)[0]["body"]


# ---------- reviewing the draft ----------

@pytest.mark.parametrize("msg", ["ok", "OK!", "okay", "okey", "okk", "tá bom", "Está bem", "blz",
                                 "beleza", "Sim", "ss", "ya", "certo"])
def test_ok_variants_never_trigger_an_edit(fake_llm, review, msg):
    calls = fake_llm.count(llm.CV_SCHEMA)
    state, replies = flow.handle(review, msg)
    assert state["step"] == "cv_layout"          # asked for the layout, i.e. treated as OK
    assert fake_llm.count(llm.CV_SCHEMA) == calls


def test_thanks_during_review_is_not_an_edit(fake_llm, review):
    calls = fake_llm.count(llm.CV_SCHEMA)
    state, _ = flow.handle(review, "obrigado")
    assert fake_llm.count(llm.CV_SCHEMA) == calls
    assert state["cv"] == review["cv"]


def test_real_edit_requests_still_work(fake_llm, review):
    state, replies = flow.handle(review, "mais curto")
    assert "Revisto: Versão CURTA" in texts(replies)[0]["body"]


@pytest.mark.parametrize("msg,layout", [
    ("clasico", "classico"), ("Moderno!", "moderno"), ("compato", "compacto"),
    ("dois", "moderno"), ("2.", "moderno"), ("três", "compacto"),
])
def test_layout_variants(fake_llm, review, msg, layout):
    state, _ = run(["ok", msg], review)
    assert state["layout"] == layout


# ---------- deleting data ----------

@pytest.mark.parametrize("msg", ["apagar os meus dados", "Apagar os meus dados.", "apaga os meus dados",
                                 "apagar os meus dado", "apagar tudo", "eliminar os meus dados"])
def test_delete_command_variants(fake_llm, msg):
    state, _ = run(["oi", msg])
    assert state["step"] == "confirm_delete"


def test_short_lookalike_is_not_delete(fake_llm):
    state, _ = run(["oi", "pagar"])
    assert state["step"] == "menu"


@pytest.mark.parametrize("msg", ["SIM", "Sim!", "siim", "s", "ya"])
def test_delete_confirmation_variants(fake_llm, msg):
    state, _ = run(["oi", "apagar os meus dados", msg])
    assert state is None


@pytest.mark.parametrize("msg", ["não", "nao", "menu", "Cancelar"])
def test_anything_else_cancels_delete(fake_llm, msg):
    state, _ = run(["oi", "apagar os meus dados", msg])
    assert state is not None and state["step"] == "menu"


# ---------- free-text steps keep the student's words ----------

def test_command_words_are_answers_inside_the_cv_questions(fake_llm):
    state, _ = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Apagar dados pessoais de clientes, KPMG"])
    assert state["answers"]["formacao"] == "Apagar dados pessoais de clientes, KPMG"
    assert state["step"] == "cv_q"


def test_sim_is_an_interview_answer(fake_llm):
    state, _ = run(["oi", "4", "estágio em contabilidade"])
    calls = len(fake_llm.calls)
    state, replies = flow.handle(state, "Sim")
    assert len(fake_llm.calls) == calls + 1     # sent for feedback
    assert state["iq"] == 1


@pytest.mark.parametrize("msg", ["mesma", "Mesma!", "a mesma", "mesma vaga"])
def test_same_ad_variants(fake_llm, review, msg):
    fake_llm.judge = lambda user: [{"requirement": r, "status": "missing", "reason": "", "course_ids": []}
                                   for r in ["a", "b", "c", "d"]]
    state, _ = run(["menu", "1", AD, "3"], review)
    state, replies = flow.handle(state, msg)
    assert texts(replies)[0]["body"] == "Texto gerado."


# ---------- buttons ----------

def test_menu_buttons_send_the_option_numbers(fake_llm):
    state, replies = run(["oi"])
    menu = texts(replies)[0]
    assert menu["body"] == flow.MENU and menu["web_body"] == flow.MENU_WEB
    assert [flow._menu_option(b["send"]) for b in menu["buttons"]] == ["1", "2", "3", "4", "5", "6"]


def test_buttons_through_the_whole_cv(fake_llm):
    state, replies = run(["oi", "2", "estudante", "Ana Machava", "84 123 4567", "Lic"])
    assert last_buttons(replies) == ["Nenhuma"]                        # question 4
    state, replies = run(["nenhuma", "Excel"], state)
    assert last_buttons(replies) == ["Nenhum"]                         # question 6
    state, replies = flow.handle(state, "nenhum")
    draft, prompt = texts(replies)[0], texts(replies)[1]
    assert draft.get("fold") is True and "fold" not in prompt
    assert last_buttons(replies)[:3] == ["Está bom", "Mais curto", "Mais longo"]
    state, replies = flow.handle(state, "ok")
    assert last_buttons(replies) == ["Clássico", "Moderno", "Compacto"]
    state, replies = flow.handle(state, "2")
    assert last_buttons(replies) == ["PDF", "Mudar modelo", "Comparar com vaga", "Menu"]


def test_interview_has_a_stop_button(fake_llm):
    state, replies = run(["oi", "4", "estágio em contabilidade"])
    stop = texts(replies)[0]["buttons"][0]
    assert stop["label"] == "Parar treino"
    state, _ = flow.handle(state, stop["send"])
    assert state["step"] == "menu"


def test_delete_buttons(fake_llm):
    state, replies = run(["oi", "apagar os meus dados"])
    assert last_buttons(replies) == ["Sim, apagar", "Cancelar"]
    state, replies = flow.handle(state, "sim")
    assert last_buttons(replies) == ["Começar"]


def test_llm_error_offers_retry_and_menu(fake_llm):
    state, _ = run(["oi", "2", "estudante"] + ANSWERS[:-1])
    fake_llm.fail = True
    state, replies = flow.handle(state, ANSWERS[-1])
    err = texts(replies)[0]
    assert err["body"] == flow.ERROR_MSG and err["retry"] is True
    assert last_buttons(replies) == ["Menu"]


# ---------- employer spelling ----------

def _cv_with(org):
    return {"name": "J", "contact": "", "summary": "", "skills": [], "languages": [], "extras": [],
            "education": [], "experience": [{"title": "Vendedor", "org": org, "dates": "", "details": []}]}


@pytest.mark.parametrize("source,org,kept", [
    ("trabalhei na vodacon", "Vodacom", True),       # model fixed the student's typo
    ("estagio no bcii", "BCI", True),
    ("trabalhei na kpmg", "KPMG Moçambique", True),
    ("trabalhei na vodacom", "Deloitte", False),     # invented employer still removed
    ("trabalhei na movitel", "Mcel", False),
])
def test_grounding_tolerates_spelling_fixes_only(source, org, kept):
    assert bool(llm.ground_cv(_cv_with(org), source)["experience"]) is kept


# ---------- website ----------

@pytest.fixture
def client(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    import app
    return TestClient(app.app, base_url="https://cv.example.org")


def test_web_gets_short_menu_and_buttons(client):
    replies = client.post("/api/message", json={"text": "oi"}).json()["replies"]
    assert replies[0]["body"] == flow.MENU_WEB
    assert [b["send"] for b in replies[0]["buttons"]] == ["1", "2", "3", "4", "5", "6"]


def test_web_marks_the_draft_as_foldable(client):
    for m in ["oi", "2", "estudante"] + ANSWERS[:-1]:
        client.post("/api/message", json={"text": m})
    replies = client.post("/api/message", json={"text": ANSWERS[-1]}).json()["replies"]
    assert replies[0]["fold"] is True and "fold" not in replies[1]


def test_web_error_offers_retry(client, fake_llm):
    for m in ["oi", "2", "estudante"] + ANSWERS[:-1]:
        client.post("/api/message", json={"text": m})
    fake_llm.fail = True
    replies = client.post("/api/message", json={"text": ANSWERS[-1]}).json()["replies"]
    assert replies[0]["retry"] is True
    fake_llm.fail = False   # the same message works on retry: the answer wasn't lost
    replies = client.post("/api/message", json={"text": ANSWERS[-1]}).json()["replies"]
    assert replies[0].get("fold") is True


def test_rate_limited_first_visit_keeps_its_session(client, monkeypatch):
    monkeypatch.setattr(web, "RATE_IP_PER_MIN", 0)
    r = client.post("/api/message", json={"text": "oi"})
    assert r.status_code == 429 and r.json()["replies"][0]["retry"] is True
    assert web.COOKIE in r.headers.get("set-cookie", "")


def test_link_preview_tags_use_the_public_address(client):
    html = client.get("/").text
    assert '<meta property="og:image" content="https://cv.example.org/static/og.png">' in html
    assert '<meta property="og:url" content="https://cv.example.org/">' in html
    assert "__BASE_URL__" not in html
    img = client.get("/static/og.png")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert len(img.content) < 300_000   # WhatsApp skips large preview images


# ---------- misspelled words in CVs and job ads ----------

@pytest.mark.parametrize("right,typed", [
    ("licenciatura", "lisensiatura"), ("Licenciatura", "lisenciatura"), ("excel", "ezel"),
    ("contabilidade", "contabelidade"), ("experiência", "esperiencia"), ("formação", "formasao"),
    ("avançado", "avansado"), ("chefe", "xefe"), ("python", "piton"), ("vendas", "venda"),
    ("logística", "logistica"), ("marketing", "marketin"),
])
def test_same_word_accepts_common_misspellings(right, typed):
    from textmatch import same_word
    assert same_word(right, typed)


@pytest.mark.parametrize("a,b", [
    ("carta", "carga"), ("dados", "dedos"), ("gestão", "questão"), ("word", "world"), ("sql", "sq"),
])
def test_same_word_keeps_different_words_apart(a, b):
    from textmatch import same_word
    assert not same_word(a, b)


def test_keyword_judge_reads_past_misspellings():
    import gap
    cv = "Lisensiatura em Contabelidade na UEM. Ezel avansado, ingles, esperiencia em vendas."
    for req in ["Licenciatura em Contabilidade", "Excel avançado", "Inglês", "Experiência em vendas"]:
        assert gap.judge_by_keywords(req, cv)[0] == gap.MATCHED, req
    assert gap.judge_by_keywords("Carta de condução", "Carga e descarga")[0] == gap.MISSING


def test_misspelled_degree_still_gets_no_course():
    import gap
    assert gap.courses_for("Lisenciatura em Gestão", gap.load_courses()) == []


def test_llm_is_told_to_correct_spelling():
    import llm
    assert "lisensiatura" in llm.BASE_RULES and "forma correcta" in llm.BASE_RULES


# ---------- messages with several slips, fillers and SMS shorthand ----------

@pytest.mark.parametrize("vocab,message", [
    ("GREETINGS", "olá lena"), ("GREETINGS", "ola tudo bem"), ("GREETINGS", "boa tardi lena"), ("GREETINGS", "oi oi"),
    ("MENU_WORDS", "cansela"), ("MENU_WORDS", "menu por favor"), ("MENU_WORDS", "qero voltar ao menu"),
    ("DELETE_CMDS", "kero apagar os meus dados"), ("DELETE_CMDS", "apagar os meus dados por favor"),
    ("YES", "sin"), ("YES", "sm"), ("YES", "sim pf"), ("YES", "ya pode"),
    ("OK", "ok obrigado"), ("PDF_CMDS", "pdf pf"), ("OK", "esta bom assim"), ("OK", "ta bom lena"), ("OK", "okei obrigado"),
    ("THANKS", "obrigado lena"), ("THANKS", "obg pela ajuda"), ("THANKS", "valeu mesmo"), ("THANKS", "muito obg"),
    ("SAME_AD", "mesma vaga pf"), ("SAME_AD", "a mesma vaga sim"), ("SAME_AD", "mesma lena"),
])
def test_commands_survive_fillers_and_slips(vocab, message):
    assert message in getattr(flow, vocab)


@pytest.mark.parametrize("message", [
    "nao obrigado", "nao quero", "ok mas mais curto", "pode ser mais curto", "mais formal pf", "oque",
    "obrigado mas falta o telefone", "apagar a linha do email", "ola, o meu nome é joao", "sim trabalhei",
    "Ana Machava", "Licenciatura em Contabilidade, UEM",
])
def test_answers_and_edit_requests_are_not_commands(message):
    for name in ["GREETINGS", "MENU_WORDS", "DELETE_CMDS", "YES", "OK", "THANKS", "SAME_AD", "LAYOUT_CMDS"]:
        assert message not in getattr(flow, name), name


@pytest.mark.parametrize("message,option", [
    ("kero uma carta", "3"), ("quero treinar", "4"), ("kero comparar com uma vaga", "1"),
    ("comparar o meu cv", "1"), ("fazer curriculum vitae", "2"), ("entrevista pf lena", "4"),
    ("carta apresentacao", "3"), ("nao quero carta", None), ("bom dia", None),
])
def test_menu_understands_keywords(message, option):
    assert flow._menu_option(message) == option
