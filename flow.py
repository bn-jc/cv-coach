"""Conversation flow. Pure logic: takes the user's state and message, returns
the new state and the replies. No I/O here except calls into llm.

handle() returns (state, replies). state is None when the user's data must be
deleted. Each reply is {"type": "text", "body": str} or
{"type": "document", "bytes": bytes, "filename": str}. Replies may also include
{"type": "event", "name": str} for usage tracking; they are not sent.
"""
import copy

import gap
import llm
import pdf

MENU = (
    "Olá! Sou o *CV Coach*. Responda com um número:\n"
    "1 Criar CV\n"
    "2 Comparar CV com uma vaga\n"
    "3 Carta de apresentação\n"
    "4 Simular entrevista\n"
    "Escreva *menu* para voltar aqui. Para apagar tudo: *apagar os meus dados*."
)

CV_QUESTIONS = [
    ("nome", "1/6 Qual é o seu nome completo?"),
    ("contacto", "2/6 Contacto para o CV: telefone e/ou email, e cidade.\nEx.: 84 123 4567, ana@gmail.com, Maputo"),
    ("formacao", "3/6 Formação: curso, escola/universidade e anos.\nEx.: Licenciatura em Contabilidade, UEM, 2019-2023"),
    ("experiencia", "4/6 Experiência: empregos, estágios ou voluntariado (função, empresa, datas). Se não tiver, escreva *nenhuma*."),
    ("competencias", "5/6 O que sabe fazer? Ex.: Excel, atendimento ao cliente, Python"),
    ("linguas_extras", "6/6 Línguas e extras (carta de condução, certificados). Se nada, escreva *nenhum*."),
]

ERROR_MSG = "Desculpe, houve um erro. Tente de novo daqui a pouco."
MIN_AD_CHARS = 60
MAX_AD_CHARS = 4000
MAX_CV_CHARS = 6000

GREETINGS = {"oi", "ola", "olá", "bom dia", "boa tarde", "boa noite", "hi", "hello", "inicio", "início", "start"}
DELETE_CMDS = {"apagar os meus dados", "apagar meus dados", "apagar dados", "apagar"}
YES = {"sim", "s", "yes"}
PDF_CMDS = {"ok", "pdf", "sim", "gerar pdf", "está bom", "esta bom"}
LAYOUT_CMDS = {"modelo", "modelos", "mudar modelo", "layout"}
LAYOUT_IDS = list(pdf.LAYOUTS)  # number shown to the user = position + 1
LAYOUT_PROMPT = "Escolha o modelo do CV:\n" + "\n".join(
    f"{i} {pdf.LAYOUTS[k]['name']} — {pdf.LAYOUTS[k]['desc']}" for i, k in enumerate(LAYOUT_IDS, 1)
) + "\nTodos funcionam em candidaturas online."

REVIEW_PROMPT = ("Responda *OK* para receber o CV em PDF, ou peça uma mudança "
                 "(ex.: *mais curto*, *mais formal*, *destacar Excel*).")
MAX_EDIT_CHARS = 500


def text(body):
    return {"type": "text", "body": body}


def event(name):
    return {"type": "event", "name": name}


def cv_to_text(cv):
    """Plain-text CV, used for WhatsApp preview and for gap analysis."""
    out = [f"*{cv['name']}*"] + ([cv["contact"]] if cv.get("contact") else [])
    if cv.get("summary"):
        out += ["", cv["summary"]]
    for title, key in (("Experiência", "experience"), ("Formação", "education")):
        if cv.get(key):
            out += ["", f"*{title}*"]
            for e in cv[key]:
                head = " - ".join(x for x in (e["title"], e["org"]) if x)
                out.append(f"{head} ({e['dates']})" if e.get("dates") else head)
                out += [f"• {d}" for d in e.get("details", [])]
    for title, key in (("Competências", "skills"), ("Línguas", "languages"), ("Outros", "extras")):
        if cv.get(key):
            out += ["", f"*{title}*", ", ".join(cv[key])]
    return "\n".join(out)


def _cv_text_for_analysis(state):
    if state.get("cv"):
        return cv_to_text(state["cv"])
    return state.get("cv_raw", "")


def _go_menu(state):
    state["step"] = "menu"
    return state, [text(MENU)]


def handle(state, message):
    original = state or {}
    state = copy.deepcopy(original)
    msg = (message or "").strip()
    low = " ".join(msg.lower().split())

    # Global commands work from any step.
    if low in DELETE_CMDS:
        state["step"] = "confirm_delete"
        return state, [text("Isto apaga o seu CV e respostas. Confirma? Responda *SIM* ou *menu*.")]
    if state.get("step") == "confirm_delete":
        if low in YES:
            return None, [text("Os seus dados foram apagados. Escreva *oi* para recomeçar."),
                          event("data_deleted")]
        return _go_menu(state)
    if low in GREETINGS or low in {"menu", "voltar", "0"} or not state.get("step"):
        return _go_menu(state)
    if low in LAYOUT_CMDS and state.get("cv") and state["step"] != "cv_q":
        return _ask_layout(state)

    step = state["step"]
    if not msg:
        return state, [text("Escreva a sua resposta em texto, ou *menu*.")]
    try:
        if step == "menu":
            return _menu_choice(state, low)
        if step == "cv_q":
            return _cv_answer(state, msg)
        if step == "cv_review":
            return _cv_review(state, msg, low)
        if step == "cv_layout":
            return _cv_layout(state, msg, low)
        if step == "gap_cv":
            return _gap_cv(state, msg)
        if step == "gap_ad":
            return _gap_ad(state, msg)
        if step == "letter_ad":
            return _letter(state, msg)
        if step == "interview":
            return _interview_answer(state, msg)
    except llm.LLMError:
        return original, [text(ERROR_MSG)]
    return _go_menu(state)


def _menu_choice(state, low):
    if low == "1":
        state.update(step="cv_q", q=0, answers={})
        return state, [text(CV_QUESTIONS[0][1])]
    if low == "2":
        if _cv_text_for_analysis(state):
            state["step"] = "gap_ad"
            return state, [text("Cole aqui o texto do anúncio da vaga.")]
        state["step"] = "gap_cv"
        return state, [text("Ainda não tenho o seu CV. Cole o texto do CV aqui, ou escreva *1* para o criar.")]
    if low == "3":
        if not _cv_text_for_analysis(state):
            state["step"] = "menu"
            return state, [text("Primeiro preciso do seu CV. Escreva *1* para o criar.")]
        state["step"] = "letter_ad"
        if state.get("job_ad"):
            return state, [text("Cole o anúncio da vaga, ou escreva *mesma* para usar a última vaga.")]
        return state, [text("Cole aqui o texto do anúncio da vaga.")]
    if low == "4":
        return _interview_start(state)
    if low in PDF_CMDS and state.get("cv"):
        return _request_pdf(state)
    return state, [text("Não percebi. Responda 1, 2, 3 ou 4, ou escreva *menu*.")]


# ---------- 1. CV builder ----------

def _cv_answer(state, msg):
    q = state["q"]
    state["answers"][CV_QUESTIONS[q][0]] = msg[:1500]
    if q + 1 < len(CV_QUESTIONS):
        state["q"] = q + 1
        return state, [text(CV_QUESTIONS[q + 1][1])]
    # Last answer: q stays put until the draft succeeds, so a retry works.
    cv = llm.draft_cv(state["answers"])
    state["cv"] = cv
    state["edits"] = []
    state["step"] = "cv_review"
    return state, [text(cv_to_text(cv)), text(REVIEW_PROMPT), event("cv_completed")]


def _cv_review(state, msg, low):
    if low in PDF_CMDS:
        return _request_pdf(state)
    if low in {"1", "2", "3", "4"}:
        return _menu_choice(state, low)
    if len(msg) < 4:
        return state, [text(REVIEW_PROMPT)]
    instruction = msg[:MAX_EDIT_CHARS]
    # Earlier requests count as user-given facts, so later edits keep them.
    edits = state.get("edits", [])
    state["cv"] = llm.revise_cv(state["cv"], instruction, state.get("answers", {}),
                                earlier_edits=edits)
    state["edits"] = edits + [instruction]
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"])), text(REVIEW_PROMPT), event("cv_edited")]


def _ask_layout(state):
    state["step"] = "cv_layout"
    return state, [text(LAYOUT_PROMPT)]


def _parse_layout(low):
    if low.isdigit() and 1 <= int(low) <= len(LAYOUT_IDS):
        return LAYOUT_IDS[int(low) - 1]
    name = gap.normalize(low)
    for key, layout in pdf.LAYOUTS.items():
        if name in (key, gap.normalize(layout["name"])):
            return key
    return None


def _request_pdf(state):
    """The first PDF asks for a layout; later ones reuse the saved choice."""
    if state.get("layout") in pdf.LAYOUTS:
        return _send_pdf(state)
    return _ask_layout(state)


def _cv_layout(state, msg, low):
    choice = _parse_layout(low)
    if choice is None and low in PDF_CMDS:
        choice = pdf.DEFAULT_LAYOUT
    if choice:
        state["layout"] = choice
        new_state, replies = _send_pdf(state)
        return new_state, replies + [event(f"layout_{choice}")]
    if len(msg) >= 4:  # e.g. "mais curto" after a too-long warning
        return _cv_review(state, msg, low)
    return state, [text(LAYOUT_PROMPT)]


def _send_pdf(state):
    layout = state.get("layout") if state.get("layout") in pdf.LAYOUTS else pdf.DEFAULT_LAYOUT
    name = pdf.LAYOUTS[layout]["name"]
    try:
        data = pdf.render_pdf(state["cv"], layout)
    except pdf.TooLong:
        if layout != "compacto":
            state["step"] = "cv_layout"
            n = LAYOUT_IDS.index("compacto") + 1
            return state, [text(f"O CV não cabe numa página no modelo {name}. Escreva *{n}* para o "
                                "modelo Compacto, ou *mais curto* e eu encurto-o.")]
        state["step"] = "cv_review"
        return state, [text("O CV não cabe numa página. Escreva *mais curto* e eu encurto-o.")]
    state["step"] = "menu"
    return state, [
        {"type": "document", "bytes": data, "filename": pdf.filename(state["cv"])},
        text(f"Aqui está o seu CV em PDF (modelo {name}). Escreva *modelo* para mudar o modelo, "
             "*2* para o comparar com uma vaga, ou *menu*."),
        event("pdf_sent"),
    ]


# ---------- 2. Gap analysis ----------

def _gap_cv(state, msg):
    if msg.lower() == "1":
        return _menu_choice(state, "1")
    if len(msg) < MIN_AD_CHARS:
        return state, [text("O texto parece curto demais para um CV. Cole o CV completo, ou escreva *1* para o criar.")]
    state["cv_raw"] = msg[:MAX_CV_CHARS]
    state["step"] = "gap_ad"
    return state, [text("Obrigado. Agora cole o texto do anúncio da vaga.")]


def _gap_ad(state, msg):
    if len(msg) < MIN_AD_CHARS:
        return state, [text("O anúncio parece curto demais. Cole o texto completo da vaga.")]
    state["job_ad"] = msg[:MAX_AD_CHARS]
    reqs = llm.extract_requirements(state["job_ad"])
    catalogue = gap.load_courses()
    report = gap.analyse(reqs["requirements"], _cv_text_for_analysis(state), catalogue,
                         judge=llm.judge_requirements)
    state["step"] = "menu"
    body = gap.format_report(report, catalogue, reqs.get("job_title", ""))
    return state, [text(body), text("Escreva *3* para uma carta para esta vaga, *4* para treinar a entrevista, ou *menu*."),
                   event("gap_report")]


# ---------- 3. Cover letter ----------

def _letter(state, msg):
    if msg.lower() in {"mesma", "a mesma"} and state.get("job_ad"):
        ad = state["job_ad"]
    elif len(msg) < MIN_AD_CHARS:
        return state, [text("Cole o texto completo do anúncio da vaga.")]
    else:
        ad = state["job_ad"] = msg[:MAX_AD_CHARS]
    letter = llm.cover_letter(_cv_text_for_analysis(state), ad)
    state["step"] = "menu"
    return state, [text(letter), text("Reveja e ajuste antes de enviar. Escreva *menu* para voltar."),
                   event("cover_letter")]


# ---------- 4. Mock interview ----------

def _interview_start(state):
    context = state.get("job_ad") or _cv_text_for_analysis(state) or "Vaga de entrada, sem detalhes."
    questions = llm.interview_questions(context)
    if not questions:
        raise llm.LLMError("no questions")
    state.update(step="interview", iq=0, questions=questions)
    return state, [text(f"Vamos treinar. Responda como numa entrevista.\n\nPergunta 1/{len(questions)}: {questions[0]}"),
                   event("interview_started")]


def _interview_answer(state, msg):
    qs, i = state["questions"], state["iq"]
    feedback = llm.interview_feedback(qs[i], msg)
    i += 1
    if i < len(qs):
        state["iq"] = i
        return state, [text(feedback), text(f"Pergunta {i + 1}/{len(qs)}: {qs[i]}")]
    state["step"] = "menu"
    state.pop("questions", None)
    state.pop("iq", None)
    return state, [text(feedback), text("Fim do treino. Escreva *4* para repetir ou *menu*."),
                   event("interview_completed")]
