"""Conversation flow. Pure logic: takes the user's state and message, returns
the new state and the replies. No I/O here except calls into llm.

handle() returns (state, replies). state is None when the user's data must be
deleted. Replies:
- {"type": "text", "body": str} plus optional keys:
    "buttons": [{"label": str, "send": str}]  quick replies; "send" is the
               text the button sends, so typing it works the same way
    "web_body": str   shorter text for the website, where buttons show the options
    "fold": True      long message the website may fold ("ver tudo")
    "retry": True     the request failed; the website offers to resend it
- {"type": "document", "bytes": bytes, "filename": str}
- {"type": "event", "name": str}  usage tracking only, never sent
"""
import copy
import logging
import os
import re
import time

import answers
import brand
import legal
import gap
import llm
import payments
import pdf
import templates
import word
from textmatch import NEGATIONS, Vocab, norm, same_word

log = logging.getLogger("cv_coach.flow")

MENU = (
    f"{brand.HELLO} Cole aqui o anúncio de uma vaga e eu faço o CV para ela. Ou escolha um número:\n"
    "1 Candidatar a uma vaga\n"
    "2 Criar CV sem vaga\n"
    "3 Carta de apresentação\n"
    "4 Simular entrevista\n"
    "5 Refinar CV\n"
    "6 CV pronto para ofícios (motorista, pedreiro, doméstica…)\n"
    "Escreva *menu* para voltar aqui, *recomeçar* para começar de novo, *pdf* para receber o seu CV, "
    "ou *apagar os meus dados* para apagar tudo."
)
# The web page already says hello (static/chat.js), so its menu does not repeat it.
MENU_WEB = "O que quer fazer?"

# Lena is for everyone, students first: one question picks the question set.
PROFILE_QUESTION = "Antes de começar: é estudante ou recém-formado(a), ou já trabalha?"
STUDENT_WORDS = Vocab("estudante", "sou estudante", "estudo", "ainda estudo", "recem formado",
                      "recem formada", "recem licenciado", "recem licenciada", "finalista",
                      "universitario", "universitaria", "estudante recem formado", "1")
WORKER_WORDS = Vocab("ja trabalho", "trabalho", "ja trabalhei", "estou a trabalhar", "profissional",
                     "sou profissional", "tenho experiencia", "experiente", "empregado", "empregada",
                     "trabalhador", "trabalhadora", "2")

# Students (the default): course, internships and projects; education first.
CV_QUESTIONS = [
    ("nome", "1/6 Qual é o seu nome completo?"),
    ("contacto", "2/6 Contacto para o CV: telefone e/ou email, e cidade.\nEx.: 84 123 4567, ana@gmail.com, Maputo"),
    ("formacao", "3/6 O que estuda ou estudou? Curso, universidade/escola e ano ou anos.\n"
                 "Ex.: Licenciatura em Contabilidade, UEM, 3º ano"),
    ("experiencia", "4/6 Estágios, trabalhos, projectos do curso ou voluntariado (o quê, onde, quando).\n"
                    "Ex.: Estágio na KPMG, 2023; trabalho final sobre auditoria. Se ainda não tem, escreva *nenhuma*."),
    ("competencias", "5/6 O que sabe fazer? Ex.: Excel, apresentações, Python, atendimento"),
    ("linguas_extras", "6/6 Línguas e extras: certificados, carta de condução, actividades "
                       "(ex.: associação de estudantes, desporto). Se nada, escreva *nenhum*."),
]
# People who already work: jobs first, then education; experience first.
CV_QUESTIONS_WORKER = [
    CV_QUESTIONS[0],
    CV_QUESTIONS[1],
    ("experiencia", "3/6 Experiência: empregos e funções (cargo, empresa, anos), do mais recente.\n"
                    "Ex.: Contabilista, Mcel, 2019-2024; Assistente, BCI, 2016-2019"),
    ("formacao", "4/6 Formação: curso, escola/universidade e ano de conclusão.\n"
                 "Ex.: Licenciatura em Contabilidade, UEM, 2015"),
    ("competencias", "5/6 O que sabe fazer? Ex.: Excel, Primavera, gestão de equipas, vendas"),
    ("linguas_extras", "6/6 Línguas e extras: certificados, carta de condução "
                       "(ex.: inglês fluente, carta de condução). Se nada, escreva *nenhum*."),
]
QUESTION_SETS = {"student": CV_QUESTIONS, "worker": CV_QUESTIONS_WORKER}
# Optional follow-ups after the experience answer (not counted in "6
# perguntas"): a result, and for workers an earlier job. More facts, fuller CV.
FOLLOW_UPS = {
    "resultados": {
        "worker": ("Um resultado concreto nesse trabalho, com números se puder?\n"
                   "Ex.: reduzi o tempo dos relatórios de 2 dias para 2 horas"),
        "student": ("Um resultado concreto nisso, com números se puder?\n"
                    "Ex.: nota 17 no trabalho final; organizei uma feira com 200 visitantes"),
    },
    "anterior": {
        "worker": ("Teve outro emprego antes deste? Cargo, empresa e anos.\n"
                   "Ex.: Assistente, BCI, 2016-2019"),
    },
}
# Tests turn this off to keep the plain 6-question path; on in production.
ASK_FOLLOW_UPS = True
NO_MORE = Vocab("nao", "nao tive", "nao tenho", "nenhum", "nenhuma", "so esse", "so este", "e o unico",
                "foi o unico", "primeiro emprego")
# Smart mode: name and contact are fixed; the AI writes every later question.
SMART_QUESTIONS = [(k, re.sub(r"^\d/\d ", "", body)) for k, body in CV_QUESTIONS[:2]]
MAX_AI_QUESTIONS = 8
# While payments are off (the pilot: everything free), "Criar CV" uses the AI
# interview, which gets more facts and so a fuller CV. AI_INTERVIEW_WHEN_FREE=0
# keeps the 6 fixed questions.
AI_INTERVIEW_WHEN_FREE = os.getenv("AI_INTERVIEW_WHEN_FREE", "1") == "1"
ENOUGH = Vocab("ja chega", "chega", "terminar", "termina", "acabar", "acabei", "e tudo", "so isso",
               "pronto", "ja esta")
SMART_YES = Vocab("sim", "quero", "quero o smart", "quero smart", "pagar", "activar", "ativar", "aceito")
SMART_NO = Vocab("agora nao", "nao", "nao quero", "depois", "mais tarde", "nao obrigado", "nao obrigada")
NOT_NOW = "Sem problema. O que quer fazer agora?"
SMART_ACTIVE = ("O modo Smart já está activo: as perguntas do CV são feitas à sua medida. Escreva *1* "
                "para se candidatar a uma vaga, *2* para criar o CV sem vaga, ou *5* para refinar o CV.")
SMART_ON = ("Modo Smart activado: as perguntas do CV são feitas à sua medida. Escreva *1* para se "
            "candidatar a uma vaga, *2* para criar o CV sem vaga, ou *5* para refinar o CV.")
NO_CHANGES = "Sem alterações ao CV. O que quer fazer agora?"
SMART_HINT = ("Dica: no modo *Smart* a IA faz perguntas à sua medida e o CV fica mais completo. "
              "Escreva *smart* para saber mais.")
# One-tap answers for questions where "nothing" is a common answer.
CV_QUESTION_BUTTONS = {"experiencia": "nenhuma", "linguas_extras": "nenhum"}
WORKER_QUESTION_BUTTONS = {"linguas_extras": "nenhum"}

ERROR_MSG = "Desculpe, houve um erro. Tente de novo daqui a pouco."
MIN_AD_CHARS = 60
NOT_AN_AD = ("Isto não parece um anúncio de vaga. Cole o texto completo do anúncio, com as funções "
             "e os requisitos, ou escreva *menu*.")
MAX_AD_CHARS = 4000
MAX_CV_CHARS = 6000
MAX_EDIT_CHARS = 500

# ---------- what students may type for each command ----------
# Matching ignores case, accents, punctuation and doubled letters, and allows
# a typo in longer words (see textmatch.py).
GREETINGS = Vocab("oi", "ola", "bom dia", "boa tarde", "boa noite", "boas", "hi", "hello",
                  "hey", "e ai", "start", "comecar", "ola bom dia", "ola boa tarde", "oi bom dia",
                  "boas tardes", "boas noites", "bons dias")
MENU_WORDS = Vocab("menu", "menu principal", "voltar", "voltar ao menu", "voltar pra menu",
                   "voltar para o menu", "voltar menu", "ver o menu", "voltar ao inicio", "ir ao menu", "ver menu", "inicio", "0",
                   "cancelar", "cancela")
DELETE_CMDS = Vocab("apagar", "apagar os meus dados", "apagar meus dados", "apagar dados",
                    "apaga os meus dados", "apaga meus dados", "apagar tudo", "apaga tudo",
                    "eliminar os meus dados", "eliminar dados", "remover os meus dados",
                    "remover dados", "eliminar meus dados", "apagar a minha conta", "apagar conta", "apagar todos os meus dados",
                    "apagar todos os dados", fuzzy_min=10)
# The website's Opções panel sends these; they work from any step, like the
# delete command, since no answer to a question would be worded like them.
RESTART_CMDS = Vocab("recomecar", "comecar de novo", "reiniciar", "recomecar do inicio", "recomecar tudo")
DOWNLOAD_CMDS = Vocab("descarregar o meu cv", "descarregar cv", "descarregar o cv", "baixar o meu cv",
                      "baixar cv", "baixar o cv", "receber o meu cv", "enviar o meu cv")
# What "recomeçar" stops: whatever was half done. The finished CV, its answers,
# the layout and payments stay.
IN_PROGRESS = ("more", "task_offer", "refine", "vpick", "vitems", "lvl", "tpl_back", "want")
YES = Vocab("sim", "s", "sm", "si", "yes", "ya", "yah", "claro", "confirmo", "sim apagar", "sim apaga",
            "sim confirmo", "sim pode apagar", "pode apagar", "sim pode", "claro que sim", "sim claro", "simsim")
OK = Vocab("ok", "okay", "okey", "oki", "okei", "ta bom", "esta bom", "ta bem", "esta bem",
           "blz", "beleza", "certo", "perfeito", "pode ser", "sim", "s", "yes", "ya", "yah",
           "envia", "enviar", "manda", "pode mandar", "pode enviar", "ok pode mandar", "ok pode enviar",
           "ok manda", "ok envia", "otimo", "esta otimo", "excelente", "show")
THANKS = Vocab("obrigado", "obrigada", "obg", "obgd", "brigado", "brigada", "muito obrigado",
               "muito obrigada", "mto obrigado", "mto obrigada", "muito obg", "mto obg", "valeu",
               "thanks", "thank you", "kanimambo", "khanimambo")
PDF_CMDS = Vocab("pdf", "em pdf", "o pdf", "versao pdf", "versao em pdf", "ficheiro pdf", "gerar pdf",
                 "quero o pdf", "quero pdf", "manda o pdf", "manda pdf", "envia o pdf", "envia pdf",
                 "ok envia o pdf", "ok manda o pdf")
WORD_CMDS = Vocab("word", "docx", "doc", "em word", "versao word", "versao em word", "ficheiro word",
                  "documento word", "word editavel", "versao editavel", "editavel", "editar no word",
                  "quero em word", "quero o word", "manda em word", "envia em word")
LAYOUT_CMDS = Vocab("modelo", "modelos", "mudar modelo", "mudar o modelo", "outro modelo",
                    "trocar modelo", "layout")
SAME_AD = Vocab("mesma", "a mesma", "mesma vaga", "a mesma vaga", "essa", "essa vaga", "essa mesma",
                "sim a mesma", "sim essa", "sim", "s")
MENU_OPTIONS = {
    "1": Vocab("1", "um", "uma", "opcao 1", "numero 1", "candidatar", "candidatar a uma vaga",
               "candidatar a vaga", "tenho uma vaga", "colar vaga", "colar uma vaga", "comparar",
               "comparar cv", "comparar com vaga", "comparar cv com uma vaga", "comparar com uma vaga",
               "vaga", "comparar o meu cv", "comparar meu cv"),
    "2": Vocab("2", "dois", "duas", "opcao 2", "numero 2", "criar cv", "criar o cv", "criar curriculo",
               "criar cv sem vaga", "sem vaga", "nao tenho vaga", "fazer cv", "fazer o cv",
               "fazer curriculo", "cv", "curriculo", "criar o meu cv", "criar meu cv", "fazer o meu cv",
               "fazer meu cv", "fazer um cv"),
    "3": Vocab("3", "tres", "opcao 3", "numero 3", "carta", "carta de apresentacao", "fazer carta"),
    "4": Vocab("4", "quatro", "opcao 4", "numero 4", "entrevista", "simular entrevista",
               "treinar entrevista", "treino", "treino de entrevista", "treinar para entrevista",
               "simular uma entrevista"),
    "5": Vocab("5", "cinco", "opcao 5", "numero 5", "refinar", "refinar cv", "refinar o cv",
               "refinar o meu cv", "aperfeicoar o cv", "rever o cv"),
}
# Checked in this order, so "comparar o meu cv" is option 2, not 1.
MENU_KEYWORDS = [
    ("5", ("refinar", "refina", "aperfeicoar")),
    ("1", ("comparar", "compara", "comparacao", "candidatar", "anuncio")),
    ("3", ("carta",)),
    ("4", ("entrevista", "treinar", "treino", "simular")),
    ("1", ("vaga",)),
    ("2", ("cv", "curriculo", "curriculum", "criar")),
]
NUMBER_WORDS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4}
# Steps where the student writes free text; commands that could be a real
# answer ("obrigado", "sim", "cv") are not interpreted there.
FREE_TEXT_STEPS = {"tpl_pick", "tpl_q", "vaga_ad", "vaga_pick", "vaga_level", "vaga_other", "cv_q", "cv_tasks", "cv_more", "refine", "ai_q", "gap_cv", "gap_ad", "letter_ad", "interview", "iv_pick", "cv_add", "cv_fill", "pay_code"}

LAYOUT_IDS = list(pdf.LAYOUTS)  # number shown to the user = position + 1
LAYOUT_PROMPT = "Escolha o modelo do CV:\n" + "\n".join(
    f"{i} {pdf.LAYOUTS[k]['name']} — {pdf.LAYOUTS[k]['desc']}" for i, k in enumerate(LAYOUT_IDS, 1)
) + "\nTodos funcionam em candidaturas online."
LAYOUT_NAMES = {k: Vocab(k, v["name"]) for k, v in pdf.LAYOUTS.items()}
# The website has the buttons: the names and what each is, without numbers.
LAYOUT_WEB = "Escolha o modelo do CV:\n" + "\n".join(
    f"*{pdf.LAYOUTS[k]['name']}*: {pdf.LAYOUTS[k]['desc']}" for k in LAYOUT_IDS) + "\nTodos funcionam em candidaturas online."

REVIEW_PROMPT = ("Responda *está bom* para receber o CV em Word (editável), ou peça uma mudança "
                 "(ex.: *mais curto*, *mais formal*, *destacar Excel*).")
TERMS_WORDS = {"termos", "termos e condicoes", "condicoes", "reembolso", "reembolsos", "devolucao",
               "contacto", "contactos", "contactar", "falar com uma pessoa", "falar com alguem",
               "privacidade", "politica de privacidade"}
TERMS_WORDS = {norm(w) for w in TERMS_WORDS}      # norm() also folds doubled letters
# Exact words only: "smart" is one letter from the greeting "start".
SMART_WORDS = {norm(w) for w in ("smart", "modo smart", "quero smart", "quero o smart", "smart mode",
                                  "modo inteligente")}
EDIT_CMDS = Vocab("editar", "editar cv", "editar o cv", "editar este cv", "melhorar o cv", "melhorar cv",
                  "mudar o cv", "alterar o cv", "alterar cv", "corrigir o cv")
NEW_CV_CMDS = Vocab("criar novo", "criar um novo", "novo cv", "cv novo", "comecar de novo")
EDIT_PROMPT = ("O que quer mudar ou acrescentar? Ex.: *acrescenta: fiz apresentações na faculdade*, "
               "*mais curto*. Quando estiver bom, responda *está bom*.")
DETAILS_TIP = ("Dica: o CV fica mais forte com o que fez como {title}: tarefas, projectos, "
               "resultados. Escreva, por exemplo: *acrescenta: criei relatórios semanais em Excel*.")


def _review_buttons(state):
    """For a CV made for a vacancy, 'Ver o que falta' replaces 'Mais formal'
    (WhatsApp shows at most 3 buttons); for a practical job, 'Mais simples'."""
    now = state.get("length", "medio")
    sizes = [btn(label, "medio" if k == "medio" else f"mais {k}") for k, (label, _) in LENGTHS.items() if k != now]
    third = btn("Mais simples", "mais simples") if state.get("interview") == "tpl" else REVIEW_BUTTONS[2]
    base = [REVIEW_BUTTONS[0]] + sizes + [third]
    top = next((s.split(":")[0].split("(")[0].strip() for s in (state.get("cv") or {}).get("skills", []) if s), "")
    more = ADD_BUTTONS + ([btn(f"Destacar {top}", f"destacar {top}")] if top and len(top) <= 30 else [])
    if state.get("for_job") and state.get("job_ad"):
        more.append(btn("Ver o que falta", "comparar"))
    return base + more



FOR_JOB_TIP = " Para ver o que ainda falta para a vaga, escreva *comparar*."


def _tpl_highlight(state):
    """Something of theirs to suggest highlighting: the carta, else the first task they ticked."""
    a = state.get("answers", {})
    if a.get("carta"):
        return "a carta de condução"
    first = a.get("tarefas", "").partition(": ")[2].split("; ")[0]
    return first[:1].lower() + first[1:] if first else ""


def _review_prompt(cv, for_job=False, state=None):
    """The review question, with a tip when a job has no tasks yet. For a
    practical job, examples from their own CV instead of 'destacar Excel'."""
    if state and state.get("interview") == "tpl":
        mine = _tpl_highlight(state)
        prompt = ("Responda *está bom* para receber o CV, ou peça uma mudança (ex.: *mais curto*"
                  + (f", *destacar {mine}*" if mine else "") + ").")
    else:
        prompt = REVIEW_PROMPT + (FOR_JOB_TIP if for_job else "")
    bare = next((e for e in cv.get("experience", []) if e.get("title") and not e.get("details")), None)
    if bare is None:
        return prompt
    return DETAILS_TIP.format(title=bare["title"]) + "\n\n" + prompt


# ---------- reply helpers ----------

def btn(label, send=None, wa=None):
    """A quick reply. `wa` is a shorter label for WhatsApp, whose buttons
    hold at most 20 characters (list rows 24)."""
    b = {"label": label, "send": send if send is not None else label}
    if wa:
        b["wa"] = wa
    return b


B_MENU = btn("Menu", "menu")
PROFILE_BUTTONS = [btn("Estudante / recém-formado", "estudante", wa="Estudante ou formado"), btn("Já trabalho", "ja trabalho")]
# Without a vacancy, a third way in: ready-made CVs for practical jobs (templates.py).
PROFILE_QUESTION_ALL = "Antes de começar: qual é o seu caso?"
B_TRADE = btn("Pedreiro, motorista…", "oficio")
MENU_BUTTONS = [btn("Candidatar a uma vaga", "1", wa="Candidatar a vaga"), btn("Criar CV sem vaga", "2"),
                btn("Escrever carta", "3"), btn("Treinar entrevista", "4"), btn("Refinar CV", "5"),
                btn("Motorista, pedreiro, doméstica…", "6", wa="CV pronto de ofício")]
REVIEW_BUTTONS = [dict(btn("Está bom", "ok"), primary=True), btn("Mais curto", "mais curto"), btn("Mais formal", "mais formal")]
# Length: three versions of the same facts. The review row shows the two it isn't now.
LENGTHS = {
    "curto": ("Mais curto", "Versão CURTA, meia página a uma página: resumo de 2 frases, no máximo 3 linhas por "
                            "emprego ou curso (as mais fortes), só as competências principais."),
    "medio": ("Médio", "Versão MÉDIA, uma página cheia: resumo de 3 frases, 3 a 5 linhas por emprego, frases "
                       "completas, todas as competências dadas."),
    "longo": ("Mais longo", "Versão LONGA, MAIS DE UMA PÁGINA (até duas): resumo de 5 a 6 frases (80 a 110 "
                            "palavras); usa TODOS os factos que a pessoa deu, nenhum fica de fora; em cada emprego, "
                            "estágio, curso ou projecto, 5 a 7 linhas de 15 a 25 palavras, cada tarefa, resultado ou "
                            "ferramenta numa frase completa que explica como, com quê e para quê; na formação, o que "
                            "estudou ou aprendeu que serve a função; competências agrupadas por tema, uma por linha "
                            "('Tema: o que sabe fazer e onde o usou'). Uma só voz em todo o CV (o resumo sem 'eu': "
                            "'Vendedor com…'). Não repitas o nome da empresa em cada linha: já está no título. "
                            "Mais longo é explicar melhor, nunca inventar: "
                            "sem tarefas, números, empresas, datas ou ferramentas novas."),
}
LENGTH_CMDS = {"mais curto": "curto", "curto": "curto", "encurtar": "curto", "medio": "medio", "tamanho medio": "medio",
               "mais longo": "longo", "longo": "longo", "mais comprido": "longo", "mais detalhado": "longo"}
LAYOUT_BUTTONS = [btn(pdf.LAYOUTS[k]["name"], str(i)) for i, k in enumerate(LAYOUT_IDS, 1)]


def text(body, buttons=None, **extra):
    reply = {"type": "text", "body": body}
    if buttons:
        reply["buttons"] = buttons
    reply.update(extra)
    return reply


MAX_CHOICES = 12


def choices(options, extra=True, single=False):
    """Website: tap several, then Confirmar, which sends the labels joined by
    ', ' plus anything typed in the box ('Excel, Word, atendimento'). Typing
    alone still works. Empty when there are no options."""
    opts = list(dict.fromkeys(o.strip() for o in options if o and o.strip()))[:MAX_CHOICES]
    if not opts:
        return {}
    out = {"pick": [{"label": o, "send": o, "shown": o} for o in opts], "pick_extra": extra, "pick_join": ", "}
    if single:
        out["pick_single"] = True
    return out


# Fixed choices for questions every CV has.
CITIES = ["Maputo", "Matola", "Beira", "Nampula", "Quelimane", "Tete", "Chimoio", "Xai-Xai", "Inhambane",
          "Pemba", "Lichinga", "Maxixe"]
SKILL_CHOICES = {
    "student": ["Excel", "Word", "PowerPoint", "Apresentações", "Trabalho em equipa", "Pesquisa",
                "Redes sociais", "Atendimento ao cliente", "Organização", "Python"],
    "worker": ["Excel", "Word", "Gestão de equipas", "Atendimento ao cliente", "Negociação", "Vendas",
               "Relatórios", "Organização", "Gestão de tempo", "Resolução de problemas"],
}
EDU_CHOICES = ["12ª classe", "Curso técnico-profissional", "Licenciatura", "Mestrado", "Em curso", "Concluída",
               "1º ano", "2º ano", "3º ano", "4º ano", "UEM", "UP", "ISCTEM", "UCM"]
EXP_CHOICES = {
    "student": ["Estágio", "Voluntariado", "Projecto do curso", "Trabalho final", "Part-time",
                "Associação de estudantes", "Este ano", "No ano passado", "Em curso"],
    # Areas, not job titles: no "Vendedor(a)" with its "(a)" going into the answer
    "worker": ["Vendas", "Administração", "Contabilidade", "Área técnica", "Condução", "Atendimento ao cliente",
               "Supervisão de equipas", "Menos de 1 ano", "1 a 2 anos", "3 a 5 anos", "Mais de 5 anos", "Até hoje"],
}
EXTRA_CHOICES = ["Português (nativo)", "Inglês", "Francês", "Changana", "Emakhuwa", "Sena",
                 "Carta de condução", "Primeiros socorros", "Voluntariado", "Desporto"]


TAP_HINT = ""   # the website says it in the text box while options show


def tappable(body, options, single=False, **kw):
    """A question with tap choices (several, or one with single=True)."""
    c = choices(options, single=single)
    return text(body + (TAP_HINT if c else ""), **kw, **c)


def _contact_reply(body):
    return tappable(body, CITIES, single=True)


def event(name):
    return {"type": "event", "name": name}


def cv_to_text(cv):
    """Plain-text CV, used for the chat preview and for gap analysis."""
    out = [f"*{cv['name']}*"] + ([cv["contact"]] if cv.get("contact") else [])
    if cv.get("summary"):
        out += ["", cv["summary"]]
    for title, key in pdf.sections(cv):          # education first for students
        if cv.get(key):
            out += ["", f"*{title}*"]
            for e in cv[key]:
                head = " - ".join(x for x in (e["title"], e["org"]) if x)
                out.append(f"{head} ({e['dates']})" if e.get("dates") else head)
                out += [f"• {d}" for d in e.get("details", [])]
    for title, lines in pdf.list_sections(cv):
        out += ["", f"*{title}*"] + lines
    if cv.get("extras"):
        out += ["", "*Outros*", ", ".join(cv["extras"])]
    return "\n".join(out)


# ---------- vacancy first: the CV is built for the ad ----------

LONG_PASTE = 200     # a message this long in the menu is a pasted ad, not a choice
VAGA_PROMPT = ("Cole aqui o texto do anúncio da vaga ou do estágio. Eu faço-lhe perguntas sobre o que "
               "a vaga pede e escrevo o CV para ela.")
VAGA_BUTTONS = [btn("Criar CV sem vaga", "2"), btn("Já tenho CV", "ja tenho cv")]
HAVE_CV = Vocab("ja tenho cv", "ja tenho um cv", "tenho cv", "tenho o meu cv", "colar cv", "colar o cv")
GAP_NOW = Vocab("comparar", "o que falta", "ver o que falta", "comparar com a vaga", "comparar com vaga")
REQ_EXAMPLE = "Ex.: uso no estágio desde 2023; aprendi num curso da UEM"
REQ_PREFIX = "onde usou "        # answer key: "onde usou Excel: no estágio da KPMG"
MAX_PICK = 5                     # only the requirements that matter most; the rest they add themselves
MAX_EVIDENCE = 3                 # "where did you use it?" questions, required skills only
MAX_OPTIONS = 5
PICK_NONE = Vocab("nenhuma", "nenhum", "nada", "nenhuma destas", "nao tenho nenhuma", "nao")
SKIP = Vocab("saltar", "passar", "pular", "nao sei", "nao tenho", "nao", "prefiro nao dizer",
             "nenhuma", "nenhum", "nada")
B_SKIP = btn("Saltar", "saltar")
OTHER_SKILLS = ("Que outras competências tem e quer no CV?\n"
                "Ex.: Word, atendimento ao cliente, carta de condução")
# Levels a person can pick. Rank: a CV may never show a higher one than picked.
LEVELS = {
    "basico": ("Básico", 1, Vocab("basico", "basica", "iniciante", "pouco", "elementar")),
    "intermedio": ("Intermédio", 2, Vocab("intermedio", "intermedia", "medio", "media", "razoavel")),
    "avancado": ("Avançado", 3, Vocab("avancado", "avancada", "experiente", "muito bom", "domino")),
    "fluente": ("Fluente", 3, Vocab("fluente", "fluentemente", "falo bem")),
    "nativo": ("Nativo", 4, Vocab("nativo", "nativa", "lingua materna", "materna")),
}
# Used when the ad reading gives no choices of its own (older data, tests).
SCALES = {"skill": ("basico", "intermedio", "avancado"),
          "language": ("basico", "intermedio", "fluente", "nativo")}
GROUPS = llm.REQ_GROUPS
_LEVEL_WORD = re.compile(r"\b(b[áa]sic[oa]|interm[ée]di[oa]|avan[çc]ad[oa]|fluente|nativ[oa])\b", re.I)


def _forget_job(state):
    for k in ("for_job", "job_reqs", "job_title", "vq", "vpick", "vitems", "picked", "unpicked", "lvl",
              "other_skills", "proof_done", "vq_total", "vq_n", "lvl_memory", "job_extra") + TPL_KEYS:
        state.pop(k, None)


def _vaga_start(state):
    if _cv_text_for_analysis(state):            # already has a CV: compare it
        state["step"] = "gap_ad"
        if state.get("job_ad"):
            return state, [text("Cole o anúncio da vaga, ou escreva *mesma* para a última vaga.",
                                [btn("Mesma vaga", "mesma")])]
        return state, [text("Cole aqui o texto do anúncio da vaga.")]
    state["step"] = "vaga_ad"
    return state, [text(VAGA_PROMPT, VAGA_BUTTONS), event("vaga_asked")]


def _vaga_paste(state, msg):
    if _cv_text_for_analysis(state):
        return _gap_ad(state, msg)
    return _vaga_ad(state, msg)


def _options_for(raw):
    """The tap choices for a requirement: the ad reading's own ('Categoria B',
    '1 a 2 anos'), or levels from an older 'scale'; none when a tick says it all."""
    opts = raw.get("options") if isinstance(raw, dict) else None
    if isinstance(opts, list):
        opts = [str(o).strip()[:24] for o in opts if str(o).strip()]
        return list(dict.fromkeys(opts))[:MAX_OPTIONS] if len(opts) >= 2 else []
    scale = raw.get("scale") if isinstance(raw, dict) else None
    return [LEVELS[k][0] for k in SCALES[scale]] if scale in SCALES else []


def _req_items(reqs, limit=MAX_PICK):
    """The skills that matter most for the vacancy: by importance, required
    first, at most `limit`; shown grouped (Formação, Informática, ...)."""
    items = []
    for pos, raw in enumerate(reqs):
        r = gap._as_item(raw)
        if r["type"] != gap.SKILL or not r["requirement"]:
            continue
        extra = raw if isinstance(raw, dict) else {}
        try:
            weight = int(extra.get("importance") or 3)
        except (TypeError, ValueError):
            weight = 3
        group = extra.get("group") if extra.get("group") in GROUPS else "Outros"
        items.append({"text": r["requirement"], "kind": r["kind"], "options": _options_for(raw),
                      "ad_level": str(extra.get("level") or "").strip(), "group": group,
                      "weight": weight, "pos": pos})
    items.sort(key=lambda r: (-r["weight"], r["kind"] != gap.REQUIRED, r["pos"]))
    top = items[:limit]
    top.sort(key=lambda r: (GROUPS.index(r["group"]), r["pos"]))     # grouped, ad order inside
    for r in top:
        del r["pos"]
    return top


def _pick_label(item, with_importance=True):
    tag = f" ({item['ad_level']})" if item["ad_level"] and item["ad_level"].lower() not in item["text"].lower() else ""
    imp = " · " + _importance(item) if with_importance else ""
    return item["text"] + tag + imp


def _importance(item):
    return gap.importance_label(item.get("weight", 3), item["kind"])


HONEST = "Só o que é verdade entra no CV; as suas outras competências vêm a seguir."
IMPORTANCE_KEY = "*essencial* é o centro da função"


def _self_score(state):
    """Compatibility from what they ticked and tapped (not yet a CV): every
    skill requirement of the ad, by importance. (pct, essentials they lack)."""
    have = {norm(r["text"]) for r in state.get("picked") or []}
    other = norm(state.get("other_skills") or "")
    rows, lacking = [], []
    for raw in state.get("job_reqs") or []:
        r = gap._as_item(raw)
        if r["type"] != gap.SKILL or not r["requirement"]:
            continue
        key = norm(r["requirement"])
        met = key in have or (len(key) > 3 and key in other)
        rows.append({**r, "status": gap.MATCHED if met else "missing"})
        if not met and r["kind"] == gap.REQUIRED and r["importance"] >= 5:
            lacking.append(r["requirement"])
    return gap.score(rows), lacking


def _score_line(state):
    pct, lacking = _self_score(state)
    if pct is None:
        return ""
    line = f"*Compatibilidade com a vaga: {pct}%*, pelo que marcou."
    if lacking:
        line += " Falta o essencial: " + "; ".join(lacking[:3]) + "."
    elif pct >= 70:
        line += " Bom perfil para esta vaga."
    return line + " Depois do CV, escreva *comparar* para ver o detalhe.\n\n"


def _pick_reply(state, head="", marked=()):
    """The tick list. A heading only for a group of two or more (Informática:
    Excel, Primavera), so a small phone isn't filled with one-item groups.
    `marked`: numbers ticked before, when they come back to change them."""
    items = state["vpick"]
    sizes = {g: sum(r["group"] == g for r in items) for g in {r["group"] for r in items}}
    headed = lambda r: len(sizes) > 1 and sizes[r["group"]] > 1
    lines, last = [], None
    for i, r in enumerate(items, 1):
        if headed(r) and r["group"] != last:
            lines.append(f"*{r['group']}*")
        last = r["group"]
        lines.append(f"{i} {_pick_label(r)}")
    before = f" Antes marcou: {' '.join(str(i) for i in marked)}." if marked else ""
    body = (f"{head}O mais importante para esta vaga ({IMPORTANCE_KEY}):\n" + "\n".join(lines)
            + f"\n\nResponda com os números do que tem mesmo (ex.: *1 3*), ou *nenhuma*.{before} {HONEST}")
    web = (f"{head}O mais importante para esta vaga ({IMPORTANCE_KEY}). "
           f"Toque no que tem mesmo e depois em *Confirmar*. {HONEST}")
    return text(body, [btn("Nenhuma", "nenhuma")], web_body=web,
                pick=[{"label": _pick_label(r, False), "tag": _importance(r), "send": str(i), "shown": r["text"],
                       **({"group": r["group"]} if headed(r) else {}),
                       **({"on": True} if i in marked else {})}
                      for i, r in enumerate(items, 1)])


def _vaga_pick(state, msg):
    items = state["vpick"]
    if msg in PICK_NONE:
        chosen = []
    elif re.fullmatch(r"[\d\s,;.e]+", norm(msg)) and re.search(r"[1-9]", msg):
        chosen = [int(d) - 1 for d in dict.fromkeys(re.findall(r"[1-9]", msg)) if int(d) <= len(items)]
        if not chosen:
            return state, [text(f"Escolha números de 1 a {len(items)}, ou *nenhuma*."), _pick_reply(state)]
    else:
        return state, [_pick_reply(state)]
    # After "mudar": a requirement answered before keeps its choice, so only new ones are asked.
    done = state.get("lvl_memory", {})
    state["picked"] = [dict(items[i], level=done.get(items[i]["text"], ""),
                            **({"level_asked": True} if items[i]["text"] in done else {})) for i in chosen]
    state["unpicked"] = [r["text"] for i, r in enumerate(items) if i not in chosen]
    state["vitems"] = state.pop("vpick")            # kept, so "mudar" can reopen the list
    state["vq_total"] = sum(1 for r in state["picked"] if r["options"] and not r.get("level_asked")) + 1  # + other skills
    state["vq_n"] = 0
    return _next_level(state)


CHANGE = Vocab("mudar", "mudar respostas", "mudar a lista", "corrigir", "enganei me", "enganei-me")
B_CHANGE = btn("Mudar o que marquei", "mudar", wa="Mudar")


def _vaga_change(state):
    """Back to the tick list, with what they ticked before still marked."""
    items = state.pop("vitems")
    picked = {r["text"] for r in state.get("picked") or []}
    marked = [i for i, r in enumerate(items, 1) if r["text"] in picked]
    for k in ("picked", "unpicked", "lvl", "vq_total", "vq_n", "other_skills"):
        state.pop(k, None)
    state.update(step="vaga_pick", vpick=items)
    return state, [_pick_reply(state, marked=marked)]


def _quick(state, body):
    """'2/3 …' on the quick questions after the ticks; the first says how many."""
    state["vq_n"] = state.get("vq_n", 0) + 1
    n, total = state["vq_n"], state.get("vq_total", 1)
    if total <= 1:
        return body
    intro = (f"Agora {total} perguntas rápidas sobre a vaga; depois, algumas sobre si. "
             "Enganou-se? Escreva *mudar*.\n") if n == 1 else ""
    return f"{intro}{n}/{total} {body}"


def _choice_question(item):
    """The question that fits the choices: a level, how long, which category,
    or 'concluída ou em curso?'."""
    opts, name = item["options"], item["text"]
    if _is_level_scale(opts):
        ask = f"Qual é o seu nível de *{name}*?"
    elif any(" ano" in f" {norm(o)}" for o in opts):
        ask = f"*{name}*: há quanto tempo?"
    elif any(norm(o).startswith("categoria") for o in opts):
        ask = f"*{name}*: que categoria?"
    elif len(opts) == 2:
        ask = f"*{name}*: {opts[0].lower()} ou {opts[1].lower()}?"
    else:
        ask = f"*{name}*: qual destas?"
    return ask + (f" A vaga pede: {item['ad_level']}." if item["ad_level"] else "")


def _is_level_scale(options):
    return all(_rank(o) for o in options)


def _choice_buttons(item):
    """The choices, plus Saltar when that still fits WhatsApp's three buttons."""
    opts = [btn(o, o) for o in item["options"]]
    return opts + [B_SKIP] if len(opts) <= 2 else opts


def _next_level(state):
    """One tap per picked requirement that has choices; then their other skills."""
    for i, item in enumerate(state["picked"]):
        if item["options"] and not item.get("level_asked"):
            state.update(step="vaga_level", lvl=i)
            return state, [text(_quick(state, _choice_question(item)), _choice_buttons(item))]
    state.pop("lvl", None)
    state["step"] = "vaga_other"
    return state, [_other_reply(state, _quick(state, OTHER_SKILLS)), event("vaga_picked")]




def _other_choices(state):
    """For 'other skills': the ad's skills that weren't in the tick list, then
    skills typical of this job that the ad doesn't name (from the same ad reading)."""
    shown = {norm(r["text"]) for r in state.get("vitems") or []}
    rest = [r["text"] for r in _req_items(state.get("job_reqs") or [], limit=99) if norm(r["text"]) not in shown]
    return rest + list(state.get("job_extra") or [])


def _other_reply(state, body):
    return tappable(body, _other_choices(state), buttons=[B_SKIP, B_CHANGE])


SHORT_TIME = re.compile(r"\b(dias?|semanas?|meses|mes|pouco tempo)\b")


def _match_option(msg, options):
    n = norm(msg)
    if SHORT_TIME.search(n):                          # "umas semanas", "6 meses": under a year
        under = [o for o in options if norm(o).startswith("menos")]
        if len(under) == 1:
            return under[0]
    for o in options:
        if norm(o) == n:
            return o
    if re.fullmatch(r"[1-9]", n) and int(n) <= len(options):
        return options[int(n) - 1]
    for key, (_, _, vocab) in LEVELS.items():       # "avancado", "fluente", with typos
        if msg in vocab or n == key:
            hits = [o for o in options if norm(o).startswith(key[:5])]
            if len(hits) == 1:
                return hits[0]
    hits = [o for o in options if len(n) >= 3 and (n in norm(o) or norm(o) in n)]
    return hits[0] if len(hits) == 1 else None


def _vaga_level(state, msg):
    if msg in CHANGE and state.get("vitems"):
        return _vaga_change(state)
    item = state["picked"][state["lvl"]]
    choice = _match_option(msg, item["options"])
    if choice is None and msg not in SKIP:
        return state, [text("Toque numa opção. Se preferir não dizer, escreva *saltar*; "
                            "para mudar o que marcou, *mudar*.", _choice_buttons(item))]
    item["level"] = choice or ""
    item["level_asked"] = True
    state.setdefault("lvl_memory", {})[item["text"]] = item["level"]
    return _next_level(state)


def _vaga_other(state, msg):
    if msg in CHANGE and state.get("vitems"):
        return _vaga_change(state)
    if msg not in SKIP and not answers.says_nothing(msg):
        if len(norm(msg)) < 2 or answers.gibberish(msg):
            return state, [_other_reply(state, "Não percebi. " + OTHER_SKILLS)]
        state["other_skills"] = msg[:MAX_EDIT_CHARS]
    state["step"] = "cv_profile"
    return state, [text(_score_line(state) + PROFILE_QUESTION, PROFILE_BUTTONS)]


def _with_choice(item):
    """'Excel (Intermédio)'; just the text when it already says it
    ('12ª classe concluída' + 'Concluída')."""
    level = item.get("level") or ""
    return item["text"] + (f" ({level})" if level and norm(level) not in norm(item["text"]) else "")


def _picked_text(state):
    """'Excel (Intermédio); Carta de condução (Categoria B)': what the person confirmed."""
    return "; ".join(_with_choice(r) for r in state.get("picked") or [])


def _skills_answer(state):
    parts = []
    if _picked_text(state):
        parts.append(_picked_text(state) + " (confirmadas pela pessoa)")
    if state.get("other_skills"):
        parts.append("Outras: " + state["other_skills"])
    return ". ".join(parts)


def _keep_honest(cv, state, also_said=""):
    """After the AI writes: drop a requirement the person didn't tick (unless
    their own words mention it) and lower any level above the one they
    picked. The AI is told the same; this makes sure."""
    if state.get("picked") is None and not state.get("tpl_unpicked"):
        return cv
    said = norm(" ".join([str(v) for v in state.get("answers", {}).values()]
                         + list(state.get("edits", [])) + [also_said, state.get("other_skills", "")]))
    missing = [norm(t) for t in state.get("unpicked", []) + state.get("tpl_unpicked", [])
               if norm(t) and norm(t) not in said]
    levels = [(norm(_LEVEL_WORD.sub("", r["text"])).strip(), _rank(r["level"]))
              for r in state.get("picked") or [] if r.get("level") and _rank(r["level"])]

    def fix(part):
        n = norm(part)
        if any(m == n or m in n for m in missing):
            return None
        for name, rank in levels:
            if name and name in n:
                part = _LEVEL_WORD.sub(lambda w: _level_word(rank) if _rank(w[1]) > rank else w[1], part)
        return part

    def fix_line(line):
        head, sep, rest = line.partition(": ")
        if sep and "," in rest:                              # "Informática: Excel, Word"
            kept = [p for p in (fix(x.strip()) for x in rest.split(",")) if p]
            return f"{head}: {', '.join(kept)}" if kept else None
        return fix(line)

    for key in ("skills", "languages"):
        if cv.get(key):
            cv[key] = [x for x in (fix_line(s) for s in cv[key]) if x]
    return cv


def _rank(word):
    n = norm(word or "")
    for k, (_, rank, _v) in LEVELS.items():
        if n.startswith(k[:5]):
            return rank
    return 0


def _level_word(rank):
    """The plain level word for a rank, as the CV writes it ('intermédio')."""
    return next(label.lower() for label, r, _ in LEVELS.values() if r == rank)


def _vaga_ad(state, msg):
    if msg in HAVE_CV:                       # before option 2: it contains the word "CV"
        state["step"] = "gap_cv"
        return state, [text("Cole aqui o texto do seu CV.", [B_MENU])]
    if len(msg) < MIN_AD_CHARS and (norm(msg) == "2" or _menu_option(msg) == "2"):
        return _menu_choice(state, "2")
    if len(msg) < MIN_AD_CHARS or answers.gibberish(msg):
        return state, [text("Isso parece curto para um anúncio. " + VAGA_PROMPT, VAGA_BUTTONS)]
    reqs = llm.extract_requirements(msg[:MAX_AD_CHARS])
    if reqs.get("is_job_ad") is False or not reqs.get("requirements"):
        return state, [text(NOT_AN_AD, VAGA_BUTTONS), event("ad_rejected")]
    title = (reqs.get("job_title") or "").strip()
    _forget_job(state)
    state.update(job_ad=msg[:MAX_AD_CHARS], job_reqs=reqs["requirements"], job_title=title,
                 for_job=True, answers={},
                 job_extra=[str(s).strip()[:40] for s in reqs.get("extra_skills") or [] if str(s).strip()][:8])
    head = f"Vaga: *{title}*.\n" if title else "Li o anúncio.\n"
    items = _req_items(reqs["requirements"])
    if not items:                                # nothing a CV can show: straight to the interview
        state["step"] = "cv_profile"
        return state, [text(head + PROFILE_QUESTION, PROFILE_BUTTONS), event("vaga_started")]
    state.update(step="vaga_pick", vpick=items)
    return state, [_pick_reply(state, head), event("vaga_started")]


def _job_context(state):
    """'Contabilista Júnior. Requisitos: Excel avançado (obrigatório); ...
    A pessoa confirmou: ... A pessoa disse que NÃO tem: ...' for the AI."""
    if not state.get("for_job") or not state.get("job_reqs"):
        return ""
    parts = []
    for r in (gap._as_item(x) for x in state["job_reqs"]):
        kind = "obrigatório" if r["kind"] == gap.REQUIRED else "vantagem"
        parts.append(f"{r['requirement']} ({kind})")
    out = f"{state.get('job_title') or 'Vaga'}. Requisitos: " + "; ".join(parts) + "."
    if state.get("picked") is not None:
        out += f" A pessoa confirmou: {_picked_text(state) or 'nenhum'}."
        if state.get("unpicked"):
            out += " A pessoa disse que NÃO tem: " + "; ".join(state["unpicked"]) + "."
    return out


def _proof_skills(state):
    """Ticked required skills worth a 'where did you use it?' question: tools
    and skills (not degrees, years or languages), at most MAX_EVIDENCE."""
    covered = {"Formação", "Experiência", "Línguas"}     # their own questions cover these
    return [r for r in state.get("picked") or []
            if r["kind"] == gap.REQUIRED and r.get("group") not in covered][:MAX_EVIDENCE]


def _proof_body(skill, question=None, example=None):
    q = question or f"Onde usou ou aprendeu *{skill}*? Um exemplo torna o CV mais forte."
    return f"{q}\nEx.: {example}" if example else f"{q}\n{REQ_EXAMPLE}"


def _vaga_questions(state):
    """The fixed interview for a vacancy: the essentials, then 'where did you
    use it?' for the ticked required skills, then languages and extras."""
    base = dict(QUESTION_SETS[_profile(state)])
    order = ["nome", "contacto"] + (["formacao", "experiencia"] if _profile(state) == "student"
                                    else ["experiencia", "formacao"])
    qs = [(k, re.sub(r"^\d/\d ", "", base[k])) for k in order]
    for r in _proof_skills(state):
        qs.append((REQ_PREFIX + r["text"], _proof_body(r["text"])))
    if state.get("picked") is None:             # the ad named no skills: ask the usual way
        qs.append(("competencias", re.sub(r"^\d/\d ", "", base["competencias"])))
    qs.append(("linguas_extras", re.sub(r"^\d/\d ", "", base["linguas_extras"])))
    return _numbered(qs)


def _numbered(qs):
    plain = [(k, re.sub(r"^\d+/\d+ ", "", body)) for k, body in qs]
    return [(k, f"{i}/{len(plain)} {body}") for i, (k, body) in enumerate(plain, 1)]


def _refresh_proof(state):
    """At the first 'where did you use it?' question: drop the ones their
    answers already cover, and have the AI write the rest for this person
    (one call; the plain questions stay if it fails)."""
    state["proof_done"] = True
    vq, q = state["vq"], state["q"]
    # what they told in their answers (not the ticks themselves, which only name the skill)
    told = norm(" ".join(str(v) for k, v in state["answers"].items() if k != "competencias"))
    keep, proof = [], []
    for k, body in vq[q:]:
        if k.startswith(REQ_PREFIX):
            skill = k[len(REQ_PREFIX):]
            name = norm(_LEVEL_WORD.sub("", skill)).strip()
            if name and name in told:               # they already said where: don't ask again
                continue
            proof.append(skill)
        keep.append((k, body))
    written = {}
    if proof:
        try:
            for item in llm.proof_questions(state["answers"], proof, profile=_profile(state),
                                            job=state.get("job_title", "")):
                written[norm(item["skill"])] = item
        except llm.LLMError:
            log.warning("proof questions failed; using the plain ones")
    rest = []
    for k, body in keep:
        if k.startswith(REQ_PREFIX):
            w = written.get(norm(k[len(REQ_PREFIX):]))
            if w:
                body = _proof_body(k[len(REQ_PREFIX):], w["question"].strip(), w.get("example", "").strip())
        rest.append((k, body))
    state["vq"] = _numbered(vq[:q] + rest)


# ---------- the website's live preview ----------

PREVIEW_STEPS = {"tpl_q", "vaga_level", "vaga_other", "cv_profile", "cv_q", "cv_tasks", "cv_more", "ai_q"}
PREVIEW_LABELS = {"formacao": "Formação", "experiencia": "Experiência", "tarefas": "Tarefas",
                  "resultados": "Resultados", "anterior": "Empregos anteriores",
                  "tarefas_anterior": "Tarefas (emprego anterior)", "certificados": "Cursos e certificados",
                  "linguas": "Línguas",
                  "linguas_extras": "Línguas e extras", "competencias": None}


def preview(state):
    """What the CV will hold so far, from the person's own answers (no AI):
    the website shows it as 'O seu CV até agora'. None outside the interview."""
    if not state or state.get("step") not in PREVIEW_STEPS:
        return None
    a = state.get("answers", {})
    cut = lambda v: (v[:140] + "…") if len(v) > 140 else v
    sections = []
    skills = [_with_choice(r) for r in state.get("picked") or []]
    if state.get("other_skills"):
        skills.append(state["other_skills"])
    for k, v in a.items():
        if k.startswith(REQ_PREFIX):
            skills.append(f"{k[len(REQ_PREFIX):]}: {v}")
    told = a.get("competencias", "")
    ticks = _skills_answer(state) if state.get("for_job") else ""
    if ticks and told.startswith(ticks):              # the ticks are listed above: add only what's new
        told = told[len(ticks):].lstrip("; ")
    if told:
        skills.append(told)
    for k, v in a.items():
        if k in ("nome", "contacto") or k.startswith(REQ_PREFIX) or k == "competencias":
            continue
        label = {**PREVIEW_LABELS, **_tpl_labels(state)}.get(k, k.replace("_", " ").capitalize())
        if label:
            sections.append({"title": label, "lines": [cut(str(v))]})
    if skills:
        sections.insert(0, {"title": "Competências", "lines": [cut(s) for s in skills]})
    if not sections and not a.get("nome"):
        return None
    return {"type": "preview", "name": a.get("nome", ""), "contact": a.get("contacto", ""),
            "job": state.get("job_title", "") if state.get("for_job") else "", "sections": sections}


def _cv_text_for_analysis(state):
    if state.get("cv"):
        return cv_to_text(state["cv"])
    return state.get("cv_raw", "")


def _menu_reply(body=MENU, web_body=MENU_WEB):
    return text(body, MENU_BUTTONS, web_body=web_body)


def _go_menu(state):
    state["step"] = "menu"
    return state, [_menu_reply()]


# Steps where nothing is half done: "recomeçar" needs no warning there.
RESTING_STEPS = {None, "menu", "cv_review", "cv_layout"}


def status(state):
    """For the website's Menu panel: is there a CV to download, and is
    something half done (so Recomeçar asks first)?"""
    state = state or {}
    return {"has_cv": bool(state.get("cv")), "busy": state.get("step") not in RESTING_STEPS}


def _restart(state):
    for k in IN_PROGRESS:
        state.pop(k, None)
    kept = " O seu CV pronto continua guardado." if state.get("cv") else ""
    state, replies = _go_menu(state)
    return state, [text(f"Recomeçámos.{kept}")] + replies + [event("restart")]


def _profile(state):
    return state.get("profile") if state.get("profile") in QUESTION_SETS else "student"


def _questions(state):
    if state.get("interview") == "ai":
        return SMART_QUESTIONS
    if state.get("interview") == "vaga" and state.get("vq"):
        return state["vq"]
    return QUESTION_SETS[_profile(state)]


# The example in a question: "Ex.: …" up to the line end, ". Se …" or ")".
_EXAMPLE = re.compile(r"([Ee]x\.: )(.+?)(?=\. Se |\)|$)", re.M)


def _example(body):
    m = _EXAMPLE.search(body)
    return m[2] if m else ""


def _question(state, q):
    key, body = _questions(state)[q]
    fitted = state.get("examples", {}).get(key)
    if fitted:   # fitted to the person's field, e.g. "Python, SQL" for a data engineer
        body = _EXAMPLE.sub(lambda m: m[1] + fitted, body, count=1)
    if key.startswith(REQ_PREFIX):
        return text(body, [B_SKIP])
    if key == "contacto":
        return _contact_reply(body)
    buttons = WORKER_QUESTION_BUTTONS if _profile(state) == "worker" else CV_QUESTION_BUTTONS
    extra = buttons.get(key)
    opts = {"competencias": SKILL_CHOICES[_profile(state)], "formacao": EDU_CHOICES,
            "experiencia": EXP_CHOICES[_profile(state)], "linguas_extras": EXTRA_CHOICES}.get(key, [])
    return tappable(body, opts, buttons=[btn(extra.capitalize(), extra)] if extra else None)


def _with_order(cv, state):
    """Students' CVs show education first; workers' show experience first."""
    cv["education_first"] = _profile(state) == "student"
    return cv


def _menu_option(msg):
    """'1', '1.', 'um', 'criar cv', '1 Criar CV' -> '1'."""
    n = norm(msg)
    m = re.match(r"^([1-6])\b", n) or re.fullmatch(r"(?:opcao|numero|n)\s*([1-6])", n)
    if m:
        return m.group(1)
    for key, vocab in MENU_OPTIONS.items():
        if msg in vocab:
            return key
    # Only five choices here, so a keyword is enough: "kero uma carta", "quero treinar".
    words = n.split()
    if NEGATIONS & set(words):
        return None
    for key, keywords in MENU_KEYWORDS:
        if any(same_word(k, w) for k in keywords for w in words):
            return key
    return None


# ---------- entry point ----------

def handle(state, message):
    state, replies = _handle(state, message)
    notice = state.pop("paid_notice", False) if state else False   # set by app.process on confirmation
    if notice == "smart":
        replies = [text("✅ Pagamento confirmado: o modo Smart está activo. Escreva *1* para um CV para "
                        "uma vaga, *2* para um CV sem vaga, ou *5* para refinar o que já tem.")] + replies
    elif notice:
        replies = [text("✅ Pagamento confirmado. Obrigado!")] + replies
    return state, replies


def _handle(state, message):
    original = state or {}
    state = copy.deepcopy(original)
    msg = (message or "").strip()
    step = state.get("step")

    # Global commands work from any step.
    if msg in DELETE_CMDS:
        state["step"] = "confirm_delete"
        return state, [text("Isto apaga o seu CV e respostas. Confirma? Responda *SIM* ou *menu*.",
                            [btn("Sim, apagar", "sim"), btn("Cancelar", "menu")])]
    if step == "confirm_delete":
        if msg in YES:
            return None, [text("Os seus dados foram apagados. Escreva *oi* para recomeçar.",
                               [btn("Começar", "oi")]),
                          event("data_deleted")]
        return _go_menu(state)
    if msg in RESTART_CMDS:
        return _restart(state)
    if msg in DOWNLOAD_CMDS:
        state["step"] = "menu"           # leaves a half-done step: the file is what they asked for
        return _request_cv(state, state.get("last_format") or "docx")
    if norm(msg) in TERMS_WORDS and step not in FREE_TEXT_STEPS:
        return state, [text(legal.chat_summary(), [B_MENU]), event("terms_asked")]
    if norm(msg) in SMART_WORDS and step not in FREE_TEXT_STEPS:
        return _smart_offer(state)
    if not step and (len(msg) >= LONG_PASTE or (_menu_option(msg) and msg not in GREETINGS)):
        state["step"] = step = "menu"       # the web page's first buttons, or an ad pasted first
    elif not step or msg in GREETINGS or msg in MENU_WORDS:
        return _go_menu(state)
    if step not in FREE_TEXT_STEPS:
        if msg in THANKS:
            state["step"] = "menu"
            return state, [_menu_reply("De nada! Boa sorte. Escreva *menu* quando precisar.",
                                       "De nada! Boa sorte. Precisa de mais alguma coisa?")]
        if msg in LAYOUT_CMDS and state.get("cv"):
            return _ask_layout(state)
        if msg in EDIT_CMDS:
            return _edit_cv(state)
        if msg in WORD_CMDS:
            return _request_cv(state, "docx")
        if msg in PDF_CMDS:
            return _request_cv(state, "pdf")

    if not msg:
        return state, [text("Escreva a sua resposta em texto, ou *menu*.")]
    try:
        if step == "menu":
            return _menu_choice(state, msg)
        if step == "cv_profile":
            return _cv_profile(state, msg)
        if step == "pay_code":
            return _pay_code(state, msg)
        if step == "smart_offer":
            if msg in SMART_YES:
                return _pay_wall(state, payments.SMART)
            state["step"] = "menu"
            if msg in SMART_NO:
                return state, [_menu_reply(NOT_NOW, NOT_NOW)]
            return _menu_choice(state, msg)
        if step == "tpl_pick":
            return _tpl_pick(state, msg)
        if step == "tpl_q":
            return _tpl_answer(state, msg)
        if step == "cv_q":
            return _cv_answer(state, msg)
        if step == "cv_tasks":
            return _cv_tasks(state, msg)
        if step == "refine":
            return _refine_answer(state, msg)
        if step == "ai_q":
            return _ai_answer(state, msg)
        if step == "cv_more":
            return _cv_more(state, msg)
        if step == "vaga_ad":
            return _vaga_ad(state, msg)
        if step == "vaga_pick":
            return _vaga_pick(state, msg)
        if step == "vaga_level":
            return _vaga_level(state, msg)
        if step == "vaga_other":
            return _vaga_other(state, msg)
        if step == "cv_review":
            return _cv_review(state, msg)
        if step == "cv_layout":
            return _cv_layout(state, msg)
        if step == "gap_cv":
            return _gap_cv(state, msg)
        if step == "gap_ad":
            return _gap_ad(state, msg)
        if step == "letter_ad":
            return _letter(state, msg)
        if step == "interview":
            return _interview_answer(state, msg)
        if step == "iv_pick":
            return _interview_pick(state, msg)
        if step == "cv_add":
            return _add_answer(state, msg)
        if step == "cv_fill":
            return _fill_answer(state, msg)
    except llm.LLMError:
        return original, [text(ERROR_MSG, [B_MENU], retry=True), event("llm_error")]
    return _go_menu(state)


def _menu_choice(state, msg):
    choice = _menu_option(msg)
    if msg in NEW_CV_CMDS:
        choice = "new"
    if choice == "2" and state.get("cv"):
        return state, [text("Já tem um CV. Quer editar este ou criar um novo?",
                            [btn("Editar este CV", "editar"), btn("Criar um novo", "criar novo")])]
    if choice in ("2", "new"):
        _forget_job(state)
        state.update(step="cv_profile", answers={})
        return state, [text(PROFILE_QUESTION_ALL, PROFILE_BUTTONS + [B_TRADE])]
    if choice == "1":
        return _vaga_start(state)
    if choice == "6" or msg in TRADE_WORDS:               # ready-made CVs for practical jobs
        _forget_job(state)
        state["answers"] = {}
        return _tpl_list(state)
    if choice == "3":
        if not _cv_text_for_analysis(state):
            state["step"] = "menu"
            return state, [text("Primeiro preciso do seu CV. Escreva *2* para o criar.",
                                [btn("Criar CV", "2"), B_MENU])]
        if _locked(state):
            return _pay_wall(state)
        state["step"] = "letter_ad"
        if state.get("job_ad"):
            return state, [text("Cole o anúncio da vaga, ou escreva *mesma* para usar a última vaga.",
                                [btn("Mesma vaga", "mesma")])]
        return state, [text("Cole aqui o texto do anúncio da vaga.")]
    if choice == "4":
        if _locked(state):
            return _pay_wall(state)
        if "mesma" in norm(msg) and state.get("job_ad"):     # "Treinar entrevista" right after a vacancy
            return _interview_start(state, ad=state["job_ad"])
        return _interview_choose(state)
    if choice == "5":
        return _refine_start(state) if _smart(state) else _smart_offer(state)
    if msg in OK and state.get("cv"):
        return _request_cv(state)
    if len(msg) >= LONG_PASTE:          # an ad pasted straight into the menu
        return _vaga_paste(state, msg)
    return state, [_menu_reply("Não percebi. Responda 1, 2, 3, 4 ou 5, ou escreva *menu*.",
                               "Não percebi. Escolha uma opção:")]


# ---------- 1. CV builder ----------

def _cv_profile(state, msg):
    if not state.get("for_job"):
        if msg in TRADE_WORDS:
            return _tpl_list(state)
        key = None if msg.strip().isdigit() else templates.find(msg)    # "1"/"2" are the buttons
        if key:
            return _tpl_start(state, key, templates.form(key, msg))
    for k in TPL_KEYS:
        state.pop(k, None)
    if msg in WORKER_WORDS:
        profile = "worker"
    elif msg in STUDENT_WORDS:
        profile = "student"
    else:
        if state.get("for_job"):
            return state, [text("Toque num botão, ou escreva *estudante* ou *já trabalho*.", PROFILE_BUTTONS)]
        return state, [text("Toque num botão, ou escreva *estudante*, *já trabalho* ou o seu trabalho "
                            "(ex.: *motorista*).", PROFILE_BUTTONS + [B_TRADE])]
    ai = state.get("smart") or (AI_INTERVIEW_WHEN_FREE and not payments.enabled())
    mode = "ai" if ai else ("vaga" if state.get("for_job") else "fixed")
    state.update(profile=profile, step="cv_q", q=0, answers={}, interview=mode)
    if state.get("for_job") and _skills_answer(state):
        state["answers"]["competencias"] = _skills_answer(state)
    if mode == "vaga":
        state["vq"] = _vaga_questions(state)
    state.pop("more", None)
    state.pop("examples", None)
    for k in ("earlier_n", "tasks1_done", "tasks2_done", "tasks1_role"):
        state.pop(k, None)
    state.pop("ai", None)
    replies = [_question(state, 0), event(f"profile_{profile}")]
    if payments.enabled() and not state.get("smart"):
        replies.insert(0, text(SMART_HINT))
    return state, replies


# ---------- ready-made CVs for practical jobs ----------

TPL_KEYS = ("tpl", "ti", "tpl_unpicked", "tpl_g", "tpl_ticked", "tpl_back")
TPL_TASKS = 3                      # the tick list's place in _tpl_questions
TRADE_WORDS = Vocab("oficio", "trabalho pratico", "trabalho manual", "pedreiro motorista")
NO_WORK = Vocab("ainda nao trabalhei", "nunca trabalhei", "sem experiencia", "nao tenho experiencia",
                "ainda nao", "nao trabalhei")
OTHER_JOB = Vocab("outro", "outra", "outro trabalho", "nenhum destes", "nenhuma destas", "nao esta na lista")
REFERENCES = "Referências disponíveis a pedido"      # never asked: no third person's details stored
B_OTHER_JOB = btn("Outro trabalho", "outro")


def _tpl_list(state):
    state["step"] = "tpl_pick"
    names = [templates.TEMPLATES[k]["name"] for k in templates.ORDER]
    body = ("Para que trabalho é o CV?\n" + "\n".join(f"{i} {n}" for i, n in enumerate(names, 1))
            + "\n\nEscreva o número ou o nome. Outro trabalho? Escreva *outro*.")
    web = "Para que trabalho é o CV? Toque num, ou escreva o nome. Não está na lista? *Outro trabalho* está no fim."
    # WhatsApp lists hold 10 rows: there all the jobs are numbered in the text.
    return state, [text(body, [B_OTHER_JOB], web_body=web,
                        web_buttons=[btn(n, str(i)) for i, n in enumerate(names, 1)] + [B_OTHER_JOB])]


def _tpl_pick(state, msg):
    key = templates.find(msg)
    if key:
        return _tpl_start(state, key, templates.form(key, msg))
    if msg in OTHER_JOB:
        state["step"] = "cv_profile"
        return _cv_profile(state, "ja trabalho")
    return state, [text("Não encontrei esse trabalho na lista. Escreva o número, ou *outro* para o CV normal.",
                        [B_OTHER_JOB])]


def _tpl_title(state):
    """The job as they'd say it: the form they typed ('Pedreira'), else both ('Pedreiro(a)')."""
    tpl = templates.TEMPLATES[state["tpl"]]
    return tpl[state["tpl_g"]] if state.get("tpl_g") else tpl["name"]


def _tpl_job(state):
    """'Segurança / Guarda' -> 'segurança', for 'Onde trabalhou como …?'."""
    return _tpl_title(state).split(" / ")[0].lower()


def _tpl_questions(state):
    """(key, kind, question, choices): text, tick (several) or choice (one)."""
    tpl = templates.TEMPLATES[state["tpl"]]
    job = _tpl_job(state)
    return ([
        ("nome", "text", "Qual é o seu nome completo?", None),
        ("contacto", "text", "Contacto para o CV: telefone e cidade.\nEx.: 84 123 4567, Maputo", None),
        ("experiencia", "text", f"Onde trabalhou como {job} e quanto tempo? Do mais recente.\n"
                                f"Ex.: {tpl['work_ex']}. Se ainda não trabalhou, escreva *nenhum*.", None),
        ("tarefas", "tick", (f"O que sabe fazer como {job}?" if _tpl_no_job(state) else f"O que faz como {job}?"),
         tpl["items"]),
        ("formacao", "choice", "Até onde estudou?", templates.SCHOOLING),
        ("certificados", "text", f"Tem algum curso ou certificado?\nEx.: {tpl['cert_ex']}. "
                                 "Se não, toque em *Não*.", None),
    ] + [(k, "choice", q, opts) for k, _label, q, opts in tpl["extras"]]
      + [("qualidades", "tick", f"Que qualidades tem como {job}? Só as que são mesmo suas.", templates.QUALITIES),
         ("disponibilidade", "tick", "Que disponibilidade tem para trabalhar?", templates.AVAILABILITY),
         ("linguas", "tick", "Que línguas fala?", templates.LANGUAGES)])


def _tpl_no_job(state):
    """They answered 'Ainda não trabalhei' (past that question, no job kept)."""
    return state.get("ti", 0) > 2 and not state.get("answers", {}).get("experiencia")


def _tpl_labels(state):
    tpl = templates.TEMPLATES.get(state.get("tpl"))
    return {k: label for k, label, _q, _o in tpl["extras"]} if tpl else {}


def _tpl_facts(state):
    """What the AI gets: the answers, the extras under their labels."""
    labels = {**_tpl_labels(state), "formacao": "Escolaridade", "certificados": "Cursos e certificados",
              "linguas": "Línguas", "qualidades": "Qualidades pessoais", "disponibilidade": "Disponibilidade"}
    out = {labels.get(k, k): v for k, v in state["answers"].items()}
    if not state["answers"].get("experiencia"):        # "ainda não trabalhei": no job to invent
        out["Experiência profissional"] = (f"Ainda não trabalhou como {_tpl_title(state)}: 'experience' vazio; "
                                           "as tarefas são o que sabe fazer.")
    return out


def _tpl_start(state, key, g=None):
    _forget_job(state)
    for k in ("more", "examples", "ai", "earlier_n", "tasks1_done", "tasks2_done", "task_offer"):
        state.pop(k, None)
    state.update(step="tpl_q", tpl=key, ti=0, answers={}, profile="worker", interview="tpl", tpl_g=g)
    first = _tpl_question(state)
    first["body"] = (f"As tarefas de {_tpl_job(state)} já estão escritas: só tem de tocar no que faz. "
                     f"São {len(_tpl_questions(state))} perguntas rápidas.\n\n" + first["body"])
    return state, [first, event(f"template_{key}")]


def _tpl_question(state):
    qs = _tpl_questions(state)
    key, kind, body, opts = qs[state["ti"]]
    last = " (a última)" if state["ti"] == len(qs) - 1 else ""
    head = f"{state['ti'] + 1}/{len(qs)}{last} {body}"
    if kind == "choice":
        return text(head, [btn(o, o) for o in opts] + [B_SKIP])
    if kind == "tick":
        tasks = key == "tarefas"
        lines = "\n".join(f"{i} {o}" for i, o in enumerate(opts, 1))
        more = (templates.TEMPLATES[state["tpl"]]["own_ex"] if tasks else
                {"linguas": "francês", "qualidades": "paciência", "disponibilidade": "só de manhã"}.get(key, "outra"))
        marked = state.get("tpl_ticked", []) if tasks else []
        before = f" Antes marcou: {' '.join(map(str, marked))}." if marked else ""
        honest = " Só o que é verdade entra no CV." if tasks else ""
        body_wa = f"{head}\n{lines}\n\nResponda com os números e junte outras (ex.: *1 3, {more}*).{before}{honest}"
        verb = {"tarefas": "no que sabe fazer mesmo" if _tpl_no_job(state) else "no que faz mesmo",
                "linguas": "no que fala mesmo"}.get(key, "nas que se aplicam")
        web = (f"{head} Toque {verb}. "
               f"{'Outras tarefas' if tasks else 'Outra'}? Escreva na caixa antes de *Confirmar*.{honest}")
        none = btn("Nenhuma", "nenhuma") if tasks else B_SKIP
        return text(body_wa, [none], web_body=web, pick_extra=True,
                    pick=[{"label": o, "send": str(i), "shown": o, **({"on": True} if i in marked else {})}
                          for i, o in enumerate(opts, 1)])
    if key == "experiencia":
        return text(head, [btn("Ainda não trabalhei", "nenhum", wa="Ainda não trabalhei")])
    if key == "certificados":
        return tappable(head, templates.CERTS, buttons=[btn("Não", "nao")])
    if key == "contacto":
        return _contact_reply(head)
    return text(head)


PLACES = ["Boane", "Marracuene", "Manhiça", "Namaacha", "Chókwè", "Chibuto", "Mocuba", "Gurúè", "Nacala",
          "Angoche", "Cuamba", "Montepuez", "Dondo", "Manica", "Gondola", "Massinga", "Vilankulo", "Moatize",
          "Ilha de Moçambique", "Songo"]


def _kept_city(msg):
    """'Maputo' alone: say it was kept, so they don't type it again."""
    words = msg.strip(" .").split()
    known = norm(msg.strip(" .")) in {norm(c) for c in CITIES + PLACES}
    if re.search(r"\d|@", msg) or not (known or (1 <= len(words) <= 2 and all(w[:1].isupper() for w in words))):
        return ""
    return (f"Guardei *{msg.strip()}*. Falta o telefone ou email, para as empresas o contactarem.\n"
            "Ex.: 84 123 4567")


def _with_earlier_contact(state, msg):
    """'Maputo' was refused (no phone), then '842217064': the CV gets both."""
    part = state.pop("contact_part", "")
    if part and norm(part) not in norm(msg):
        return f"{msg}, {part}"
    return msg


def _tpl_with_change_hint(state, reply):
    """Right after the ticks, say once how to change them."""
    if state["ti"] == TPL_TASKS + 1 and not state.get("tpl_back"):
        reply["body"] += "\nEnganou-se nas tarefas? Escreva *mudar*."
    return reply


def _tpl_answer(state, msg):
    tpl = templates.TEMPLATES[state["tpl"]]
    qs = _tpl_questions(state)
    if msg in CHANGE and state["ti"] > TPL_TASKS:        # back to the ticks, then on from here
        state["tpl_back"] = state["ti"]
        state["ti"] = TPL_TASKS
        return state, [_tpl_question(state)]
    key, kind, body, opts = qs[state["ti"]]
    a = state["answers"]
    if kind == "text":
        nothing = msg in SKIP or msg in NO_MORE or msg in NO_WORK or answers.says_nothing(msg)
        if not (key in ("experiencia", "certificados") and nothing):
            raw = msg
            if key == "contacto":
                msg = _with_earlier_contact(state, msg)
            issue = answers.problem(key if key in ("nome", "contacto") else "extras", msg)
            if issue and key == "contacto" and _kept_city(raw):
                state["contact_part"] = raw[:60]                # "Maputo": kept for the phone that follows
                issue = _kept_city(raw)
            if issue:
                q = _tpl_question(state)
                return state, _rejected(issue if key in ("nome", "contacto") else f"{issue}\n\n{q['body']}",
                                        q.get("buttons"))
            a[key] = msg[:1500]
    elif kind == "tick":
        picked, own = ([], "") if msg in SKIP else _picked_tasks(msg, opts)
        if not picked and own and answers.problem("tarefas", own, allow_nothing=False):
            q = _tpl_question(state)
            return state, _rejected("Não percebi. Responda com os números (ex.: *1 3*), ou toque no botão.",
                                    q.get("buttons"))
        done = picked + ([own[:MAX_EDIT_CHARS]] if own else [])
        if key == "tarefas":
            state["tpl_unpicked"] = [o for o in opts if o not in picked]
            state["tpl_ticked"] = [i for i, o in enumerate(opts, 1) if o in picked]
            a.pop("tarefas", None)
            if done:
                a["tarefas"] = f"Tarefas e competências como {_tpl_title(state)} (confirmadas pela pessoa): " + "; ".join(done)
        elif done:
            a[key] = ", ".join(done)
    else:
        choice = _match_option(msg, opts)
        if choice is None and msg.strip().isdigit():        # "12" for "12ª classe"
            hits = [o for o in opts if re.search(rf"\b{msg.strip()}ª", o)]
            choice = hits[0] if len(hits) == 1 else None
        if choice is None and msg not in SKIP:
            return state, [text("Toque numa opção, ou em *Saltar*.", _tpl_question(state)["buttons"])]
        if choice:
            a[key] = choice
    state["ti"] = state.pop("tpl_back", None) or state["ti"] + 1
    if state["ti"] < len(qs):
        return state, [_tpl_with_change_hint(state, _tpl_question(state))]
    return _draft(state)


NO_TASKS = Vocab("nenhuma", "nenhum", "nada", "nenhuma destas", "nao", "nao fiz")
ALL_TASKS = Vocab("todas", "todas elas", "fiz todas")
TASKS_PROMPT = ("Como {role}, fez alguma destas?\n{options}\n\n"
                "Responda com os números (ex.: *1 3*) e acrescente o que mais fez. "
                "Se nenhuma, escreva *nenhuma*.")
_TASK_NUMBERS = re.compile(r"^\s*((?:[1-9]\s*(?:,|;|e\b|\s)\s*)*[1-9])(?!\d)[\s,;.:-]*(.*)$", re.S)


# Answers that say what field the person is in: after the first of them, the
# later questions get examples from that field.
CONTEXT_KEYS = ("formacao", "experiencia", "competencias")


def _rejected(body, buttons=None):
    return [text(body, buttons), event("answer_rejected")]


def _cv_answer(state, msg):
    q = state["q"]
    key = _questions(state)[q][0]
    if key.startswith(REQ_PREFIX) and (answers.says_nothing(msg) or msg in NO_MORE or msg in SKIP):
        return _next_question(state)            # optional: the skill stays, without an example
    raw = msg
    if key == "contacto":
        msg = _with_earlier_contact(state, msg)
    issue = answers.problem(key, msg)
    if issue and key == "contacto" and _kept_city(raw):
        state["contact_part"] = raw[:60]        # a city alone, kept for the phone that follows
        issue = _kept_city(raw)
    if issue:
        question = _question(state, q)
        if key in ("nome", "contacto"):          # the hint already says what to write
            return state, _rejected(issue, question.get("buttons"))
        return state, _rejected(f"{issue}\n\n{question['body']}", question.get("buttons"))
    state["answers"][key] = msg[:1500]
    offer = _tailor(state, q, key, msg)
    if offer:
        state["task_offer"] = offer
        state["step"] = "cv_tasks"
        return state, [_tasks_reply(offer)]
    if key == "experiencia":
        return _after_experience(state)
    return _next_question(state)


def _tailor(state, q, key, msg):
    """After a course or job answer: fit the later questions' examples to the
    person's field and, after the experience answer, suggest tasks to confirm.
    Returns the task offer, or None. If the AI fails, the generic examples stay
    and the questions go on."""
    if not _smart(state):
        return None
    want_tasks = key == "experiencia" and msg not in NO_TASKS
    have = state.setdefault("examples", {})
    later = {k: _example(body) for k, body in _questions(state)[q + 1:]
             if k in llm.EXAMPLE_KEYS and k not in have and _example(body)}
    if key not in CONTEXT_KEYS or not (want_tasks or later):
        return None
    facts = "\n".join(f"{k}: {v}" for k, v in state["answers"].items() if k in CONTEXT_KEYS)
    have.update(dict.fromkeys(later))    # asked once: None keeps the generic example
    try:
        help_ = llm.suggest_tasks(facts, profile=_profile(state), want_tasks=want_tasks, examples=later)
    except llm.LLMError:
        return None
    have.update(help_.get("examples", {}))
    if want_tasks and help_["role"] and help_["tasks"]:
        return {"role": help_["role"], "tasks": help_["tasks"]}
    return None


def _picked_tasks(msg, tasks):
    """(tasks the person picked, what they wrote themselves) from '1 3, criei X'."""
    if msg in NO_TASKS:
        return [], ""
    if msg in ALL_TASKS:
        return list(tasks), ""
    if re.fullmatch(r"[\d\s,;.]+", msg):          # "13" or "1,3": each digit is a pick
        msg = " ".join(re.findall(r"\d", msg))
    m = _TASK_NUMBERS.match(msg)
    if not m:
        return [], msg.strip()
    picked = [tasks[int(d) - 1] for d in dict.fromkeys(re.findall(r"[1-9]", m[1])) if int(d) <= len(tasks)]
    return picked, m[2].strip()


# A year or a span of years: "2023", "2019-2024", "2021 a hoje".
_YEARS = re.compile(r"\b(?:19|20)\d{2}(?:\s*(?:-|–|a|até)\s*(?:(?:19|20)\d{2}|hoje|agora|actual|atual|presente)\b)?")
MAX_EARLIER = 3          # "Teve outro emprego antes?" then "Mais algum?" up to three times


def _split_jobs(exp):
    """The jobs in one answer, however they were written: with ';', one per
    line, or joined by 'e' with their years ('… 2019-2024 e assistente no BCI
    2016-2019')."""
    parts = [p.strip(" .,") for p in re.split(r"[;\n]+", exp or "") if p.strip(" .,")]
    if len(parts) == 1:
        spans = list(_YEARS.finditer(parts[0]))
        if len(spans) >= 2:
            cut, start = [], 0
            for m in spans:
                cut.append(parts[0][start:m.end()])
                start = m.end()
            cut[-1] += parts[0][start:]
            parts = [re.sub(r"^\s*(?:e|,)\s+", "", p).strip(" .,") for p in cut]
    return parts


def _job_name(job):
    """'Contabilista, Mcel, 2019-2024' -> 'Contabilista, Mcel'."""
    return re.sub(r"\s+", " ", _YEARS.sub("", job)).strip(" .,()-–") or job


def _second_job(state):
    a = state["answers"]
    jobs = _split_jobs(a.get("experiencia", ""))
    if len(jobs) >= 2:
        return jobs[1]
    earlier = _split_jobs(a.get("anterior", ""))
    return earlier[0] if earlier else ""


_MONTHS = {"janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro",
           "outubro", "novembro", "dezembro", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set",
           "out", "nov", "dez"}
_TIME_WORDS = {"a", "de", "do", "da", "desde", "ate", "em", "e", "ao", "hoje", "agora", "actual", "atual",
               "presente", "ano", "anos", "mes", "meses", "semanas", "durante", "cerca", "mais", "menos"}


def _other_job(state, job):
    """Is this a job other than the one whose tasks they just confirmed? Not
    if it names the same employer ('Na Vodacom, de 2022 a 2023') or is only
    dates and a city ('Março a Outubro de 2023, Maputo')."""
    role = state.get("tasks1_role", "")
    org = re.split(r"\s(?:na|no|nos|nas|em|da|do)\s", f" {role} ", maxsplit=1)
    org = norm(org[1]).strip() if len(org) > 1 else ""
    if org and org in norm(job):
        return False
    # The question was about that same job ("Na loja TMcel, quais eram as suas tarefas?"): the
    # answer lists its tasks, it isn't another job.
    asked = norm(((state.get("ai") or {}).get("pending") or {}).get("question", ""))
    org_words = [w for w in org.split() if len(w) > 3 and w not in ("loja", "empresa")]
    if org_words and all(w in asked for w in org_words):
        return False
    # A job names a place or a time ("Caixa no Shoprite", "Repositor, Maputo, 2020"); a plain
    # list of tasks ("Atender clientes, Usar CRM") does neither.
    if not re.search(r"\d|\s(?:na|no|nos|nas|em|pela|pelo)\s", f" {job} ", re.I) and job.count(",") >= 1 \
            and len(job.split(",")[0].split()) >= 2:
        return False
    core = job.rsplit(",", 1)[0] if "," in job else job      # "…, Maputo": the city is not a job
    return any(w not in _MONTHS and w not in _TIME_WORDS and not w.isdigit()
               for w in re.findall(r"[a-z0-9]+", norm(core)))


def _tasks_reply(offer):
    """'Como X, fez alguma destas?' The website taps them (sends '1 3', plus
    anything typed in the box)."""
    options = "\n".join(f"{i} {task}" for i, task in enumerate(offer["tasks"], 1))
    return text(TASKS_PROMPT.format(role=offer["role"], options=options), [btn("Nenhuma", "nenhuma")],
                web_body=f"Como {offer['role']}, fez alguma destas? Toque nas que fez, escreva outras na "
                         "caixa se quiser, e depois em *Confirmar*.",
                pick=[{"label": task, "send": str(i), "shown": task} for i, task in enumerate(offer["tasks"], 1)],
                pick_extra=True)


def _second_tasks(state, job=None):
    """Tasks to confirm for the job before the latest, so it isn't a bare
    title in the CV. Once, with Smart; None if there is nothing to offer.
    `job`: in the AI interview, the new answer (a follow-up about the same
    job is not a second job)."""
    if not _smart(state) or state.get("tasks2_done") or not state.get("tasks1_done"):
        return None
    job = _second_job(state) if job is None else job
    if not job or not _other_job(state, job):
        return None
    state["tasks2_done"] = True
    facts = "\n".join(f"{k}: {v}" for k, v in state["answers"].items() if k in CONTEXT_KEYS + ("anterior",))
    try:
        help_ = llm.suggest_tasks(facts, profile=_profile(state), want_tasks=True, examples={}, job=job)
    except llm.LLMError:
        return None
    if not (help_["role"] and help_["tasks"]):
        return None
    state["task_offer"] = {"role": help_["role"], "tasks": help_["tasks"], "earlier": True}
    state["step"] = "cv_tasks"
    return state, [_tasks_reply(state["task_offer"])]


def _then_next(state):
    return _second_tasks(state) or _next_question(state)


def _after_experience(state):
    """After the experience answer (and the tasks step): the follow-ups, then
    the next question. Only in the fixed interview; the AI interview asks its own."""
    if state.get("interview") == "ai" or not ASK_FOLLOW_UPS:
        return _then_next(state)
    exp = state["answers"].get("experiencia", "")
    if not exp or answers.says_nothing(exp):
        return _next_question(state)
    profile = _profile(state)
    more = [k for k, by in FOLLOW_UPS.items() if profile in by]
    if len(_split_jobs(exp)) >= 2:       # already listed more than one job
        more = [k for k in more if k != "anterior"]
    state["more"] = more
    return _more_question(state)


def _more_body(state, key):
    body = FOLLOW_UPS[key][_profile(state)]
    if key == "anterior" and state.get("earlier_n"):
        return "Mais algum antes desse? Cargo, empresa e anos. Se não, toque em *Não*."
    jobs = _split_jobs(state["answers"].get("experiencia", ""))
    if key == "resultados" and len(jobs) >= 2:      # which job: they listed several
        where = f"em *{_job_name(jobs[0])}*"
        body = body.replace("nesse trabalho", where).replace("nisso", where)
    return body


def _more_question(state):
    if not state.get("more"):
        state.pop("more", None)
        return _then_next(state)
    key = state["more"][0]
    state["step"] = "cv_more"
    button = btn("Não", "nao") if key == "anterior" else B_SKIP
    return state, [text(_more_body(state, key), [button])]


def _cv_more(state, msg):
    key = state["more"][0]
    if msg in SKIP or msg in NO_MORE:
        state["more"].pop(0)
        return _more_question(state)
    issue = answers.problem(key, msg, allow_nothing=False)
    if issue:
        tail = " Se não tiver, toque em *Saltar*." if key == "resultados" else " Se não, escreva *não*."
        return state, _rejected(issue.split(" Se não tiver")[0] + tail + "\n\n"
                                + _more_body(state, key),
                                [btn("Não", "nao") if key == "anterior" else B_SKIP])
    if key == "anterior":               # one more each time, until "não" or three
        earlier = state["answers"].get("anterior")
        state["answers"]["anterior"] = f"{earlier}; {msg[:500]}" if earlier else msg[:1500]
        state["earlier_n"] = state.get("earlier_n", 0) + 1
        if state["earlier_n"] < MAX_EARLIER:
            return _more_question(state)
    else:
        state["answers"][key] = msg[:1500]
    state["more"].pop(0)
    return _more_question(state)


def _cv_tasks(state, msg):
    offer = state.get("task_offer") or {"role": "", "tasks": []}
    picked, own = _picked_tasks(msg, offer["tasks"])
    if not picked and own and answers.problem("tarefas", own, allow_nothing=False):
        return state, _rejected("Não percebi. Responda com os números das tarefas que fez "
                                "(ex.: *1 3*), escreva as suas, ou *nenhuma*.", [btn("Nenhuma", "nenhuma")])
    state.pop("task_offer", None)
    done = picked + ([own[:MAX_EDIT_CHARS]] if own else [])
    key = "tarefas_anterior" if offer.get("earlier") else "tarefas"
    if done:
        state["answers"][key] = f"Tarefas que fez como {offer['role']}: " + "; ".join(done)
    if not offer.get("earlier"):
        state["tasks1_done"] = True                   # the latest job's turn is over
        state["tasks1_role"] = offer["role"]
    if offer.get("earlier"):
        return _next_question(state)
    return _after_experience(state)


def _next_question(state):
    q = state["q"]
    state["step"] = "cv_q"
    nxt = _questions(state)[q + 1][0] if q + 1 < len(_questions(state)) else ""
    if nxt.startswith(REQ_PREFIX) and state.get("interview") == "vaga" and not state.get("proof_done"):
        _refresh_proof(state)                   # drops what they already told, writes the rest for them
    if q + 1 < len(_questions(state)):
        state["q"] = q + 1
        return state, [_question(state, q + 1)]
    if state.get("interview") == "ai":
        return _ai_next(state)
    return _draft(state)


def _draft(state):
    # Last answer: q stays put until the draft succeeds, so a retry works.
    tpl = templates.TEMPLATES.get(state.get("tpl")) if state.get("interview") == "tpl" else None
    facts = _tpl_facts(state) if tpl else state["answers"]
    cv = _with_order(_keep_honest(llm.draft_cv(facts, profile=_profile(state), job=_job_context(state),
                                               trade=_tpl_title(state) if tpl else ""), state), state)
    if tpl and REFERENCES not in cv.get("extras", []):
        cv["extras"] = list(cv.get("extras") or []) + [REFERENCES]
    state["cv"] = cv
    state["edits"] = []
    gaps = _gaps(state, cv) if FILL_GAPS else []
    if gaps:
        state.update(step="cv_fill", fill=gaps, fill_i=0)
        state, replies = _fill_ask(state)
        if state["step"] == "cv_fill":
            replies[0]["body"] = ("O CV está quase pronto, mas ainda tem espaço. Umas perguntas rápidas para o "
                                  "completar; pode saltar qualquer uma.\n\n" + replies[0]["body"])
            replies.append(event("cv_fill"))
        return state, replies
    return _show_draft(state)


def _show_draft(state):
    cv = state["cv"]
    if FILL_GAPS and state.get("interview") != "tpl" and pdf.is_thin(cv):   # still half a page: one fuller pass
        try:
            cv = state["cv"] = _with_order(_keep_honest(llm.revise_cv(
                cv, LENGTHS["medio"][1], state.get("answers", {}), profile=_profile(state)), state), state)
        except llm.LLMError:
            pass
    state["step"] = "cv_review"
    return state, [text(cv_to_text(cv), fold=True), text(_review_prompt(cv, bool(state.get("for_job")), state), _review_buttons(state)),
                   event("cv_completed")]


# ---------- Filling the gaps a first draft shows ----------

FILL_GAPS = os.environ.get("CV_FILL_GAPS", "1") != "0"   # quick taps for what the first draft lacks
MAX_GAPS = 4
MIN_DETAILS = 5
SCHOOLS = ["UEM", "UP (Universidade Pedagógica)", "ISCTEM", "UCM", "USTM", "A Politécnica", "ISUTC", "UniZambeze",
           "Escola secundária", "Instituto industrial"]
FILL_LANGS = ["Português (nativo)", "Inglês (básico)", "Inglês (intermédio)", "Inglês (fluente)", "Francês (básico)",
              "Changana", "Ronga", "Emakhuwa", "Sena", "Ndau"]


def _since_options():
    year = time.localtime().tm_year
    return [f"Desde {y}" for y in range(year, year - 7, -1)] + [f"Antes de {year - 6}"]


def _gaps(state, cv):
    """Quick questions for what a CV usually has and this one lacks: when the
    latest job started, where the course was done, languages, and more tasks
    for a job with few lines. Each is asked with taps; none is required."""
    gaps = []
    exp = (cv.get("experience") or [{}])[0] if cv.get("experience") else None
    if exp and exp.get("title") and not re.search(r"\d{4}", exp.get("dates") or ""):
        where = f" na {exp['org']}" if exp.get("org") else ""
        gaps.append({"key": "datas", "q": f"Em que anos trabalhou como {exp['title']}{where}? "
                                           "Toque ou escreva (ex.: 2019-2023).",
                     "options": _since_options(), "single": True})
    edu = (cv.get("education") or [{}])[0] if cv.get("education") else None
    if (edu and edu.get("title") and state.get("interview") != "tpl"
            and (not edu.get("org") or not re.search(r"\d{4}", edu.get("dates") or ""))):
        gaps.append({"key": "escola", "q": f"Onde fez {edu['title']}, e em que ano terminou (ou termina)? "
                                           "Toque na escola e escreva o ano.",
                     "options": SCHOOLS, "single": True})
    if not cv.get("languages"):
        gaps.append({"key": "linguas", "q": "Que línguas fala?", "options": FILL_LANGS, "single": False})
    if exp and exp.get("title") and len(exp.get("details") or []) < MIN_DETAILS and _smart(state):
        gaps.append({"key": "tarefas", "q": "", "options": [], "single": False})   # built when asked (one AI call)
    return gaps[:MAX_GAPS]


def _fill_question(state):
    gap = state["fill"][state["fill_i"]]
    if gap["key"] == "tarefas" and not gap["options"]:
        exp = state["cv"]["experience"][0]
        role = f"{exp['title']} na {exp['org']}" if exp.get("org") else exp["title"]
        try:
            help_ = llm.suggest_tasks(_ai_facts(state) or str(state.get("answers", "")), profile=_profile(state),
                                      want_tasks=True, examples={}, job=role)
        except llm.LLMError:
            help_ = {"tasks": []}
        have = {norm(d) for d in exp.get("details") or []}
        gap["options"] = [t for t in help_.get("tasks", []) if norm(t) not in have][:6]
        gap["q"] = f"Como {role}, que mais fazia? Toque no que fez mesmo."
        if not gap["options"]:                 # nothing to offer: skip it
            return None
    buttons = [B_SKIP]
    if gap["key"] == "tarefas":
        return text(gap["q"], buttons, pick=[{"label": t, "send": str(i), "shown": t}
                                             for i, t in enumerate(gap["options"], 1)], pick_extra=True)
    return tappable(gap["q"], gap["options"], single=gap["single"], buttons=buttons)


def _fill_ask(state):
    """The next gap question that has something to ask; then the CV."""
    while state["fill_i"] < len(state["fill"]):
        q = _fill_question(state)
        if q:
            return state, [q]
        state["fill_i"] += 1
    state.pop("fill", None)
    state.pop("fill_i", None)
    return _show_draft(state)


def _fill_answer(state, msg):
    """Answers go straight into the CV (no AI rewrite) and into the answers,
    so later edits and the validator count them as the person's own facts."""
    gap = state["fill"][state["fill_i"]]
    cv, a = state["cv"], state.setdefault("answers", {})
    picks = gap["key"] == "tarefas" and bool(_TASK_NUMBERS.match(msg))     # "1 3": taps, not gibberish
    if msg not in SKIP and not answers.says_nothing(msg) and (picks or not answers.gibberish(msg)):
        text_ = msg.strip()[:200]
        if gap["key"] == "datas":
            exp = cv["experience"][0]
            m = re.search(r"desde\s+((?:19|20)\d{2})", norm(text_))
            exp["dates"] = f"{m[1]} – presente" if m else text_
            a["datas_do_emprego"] = f"{exp['title']} {exp.get('org', '')}: {exp['dates']}"
        elif gap["key"] == "escola":
            edu = cv["education"][0]
            years = re.findall(r"(?:19|20)\d{2}", text_)
            place = re.sub(r"(?:19|20)\d{2}|,", " ", text_).strip()
            if place:
                edu["org"] = " ".join(place.split())
            if years:
                edu["dates"] = years[-1]
            a["onde_estudou"] = f"{edu['title']}: {text_}"
        elif gap["key"] == "linguas":
            cv["languages"] = _split_items(text_)
            a["linguas"] = text_
        elif gap["key"] == "tarefas":
            picked, own = _picked_tasks(text_, gap["options"])
            new = picked + ([own] if own else [])
            exp = cv["experience"][0]
            exp["details"] = list(exp.get("details") or []) + [t for t in new if t]
            if new:
                a["mais_tarefas"] = "; ".join(new)
    state["fill_i"] += 1
    return _fill_ask(state)


B_ENOUGH = btn("Já chega", "já chega")


def _ai_facts(state):
    return "\n".join(f"{k}: {v}" for k, v in state["answers"].items() if k not in ("nome", "contacto"))


MAX_CLARIFY = 2   # after this many "didn't get that", take the answer as it is


def _ai_next(state):
    """Smart mode: ask the AI for the next question, or draft when it has enough."""
    ai = state.setdefault("ai", {"n": 0})
    if ai["n"] >= MAX_AI_QUESTIONS:
        return _draft(state)
    nxt = ai.pop("next", None) or llm.next_question(
        _ai_facts(state), profile=_profile(state), asked=ai["n"], max_questions=MAX_AI_QUESTIONS,
        job=_job_context(state))
    if nxt["done"] and ai["n"] > 0:
        return _draft(state)
    if nxt["done"] or not nxt.get("question"):   # never draft from a name alone
        nxt = {"topic": "experiencia",
               "question": re.sub(r"^\d+/\d+ ", "", dict(QUESTION_SETS[_profile(state)])["experiencia"])}
    ai["pending"] = {"topic": nxt["topic"], "question": nxt["question"], "options": nxt.get("options", [])}
    ai["clarified"] = 0
    state["step"] = "ai_q"
    # A count, so nobody thinks they're nearly done: "até 8", since the AI may finish sooner.
    intro = f"Agora até {MAX_AI_QUESTIONS} perguntas sobre si.\n" if ai["n"] == 0 else ""
    return state, [tappable(f"{intro}{ai['n'] + 1}/{MAX_AI_QUESTIONS} {nxt['question']}",
                            nxt.get("options", []), buttons=_ai_buttons(ai))]


def _ai_buttons(ai):
    return [B_ENOUGH] if ai["n"] >= 3 else None


def _ai_answer(state, msg):
    ai = state["ai"]
    if msg in ENOUGH and ai["n"] > 0:
        ai.pop("pending", None)
        return _draft(state)
    pending = ai.get("pending") or {"topic": "extras", "question": ""}
    issue = answers.problem(pending["topic"], msg)
    if issue:     # instant check: mashing, "ok", a question back
        return state, _rejected(f"{issue}\n\n{pending['question']}", _ai_buttons(ai))
    # One call judges this answer and writes the next question.
    nxt = llm.next_question(_ai_facts(state), profile=_profile(state), asked=ai["n"] + 1,
                            max_questions=MAX_AI_QUESTIONS, last_question=pending["question"],
                            last_answer=msg[:1500], job=_job_context(state))
    if not nxt["answer_ok"] and ai.get("clarified", 0) < MAX_CLARIFY:
        ai["clarified"] = ai.get("clarified", 0) + 1
        body = nxt["clarify"] or f"{answers.NOT_UNDERSTOOD}\n\n{pending['question']}"
        return state, _rejected(body, _ai_buttons(ai))
    ai.pop("pending", None)
    topic = pending["topic"]
    earlier = state["answers"].get(topic)
    state["answers"][topic] = f"{earlier}; {msg[:1500]}" if earlier else msg[:1500]
    ai["n"] += 1
    if nxt["answer_ok"]:
        ai["next"] = nxt          # already written: no second call
    if topic == "experiencia" and state.get("tasks1_done"):
        jobs = _split_jobs(msg)
        second = _second_tasks(state, jobs[0] if jobs else "")
        if second:
            return second
    elif topic == "experiencia":
        offer = _tailor(state, len(_questions(state)), "experiencia", msg)
        if offer:
            state["task_offer"] = offer
            state["step"] = "cv_tasks"
            return state, [_tasks_reply(offer)]
    return _ai_next(state)


SKIP = Vocab("saltar", "salta", "passar", "passo", "nenhum", "nenhuma", "nada", "nao tenho", "nao sei")
B_SKIP = btn("Saltar", "saltar")


def _refine_question(state):
    r = state["refine"]
    n, i = len(r["questions"]), r["i"]
    return text(f"{i + 1}/{n} {r['questions'][i]}", [B_SKIP])


def _refine_start(state):
    """Lena asks what would make the finished CV stronger; answers go into it."""
    if not state.get("cv"):
        state["step"] = "menu"
        return state, [text("Primeiro preciso do seu CV. Escreva *2* para o criar.",
                            [btn("Criar CV", "2"), B_MENU])]
    questions = llm.refine_questions(cv_to_text(state["cv"]), profile=_profile(state))
    if not questions:
        state["step"] = "cv_review"
        return state, [text("O seu CV já está completo. " + EDIT_PROMPT, REVIEW_BUTTONS)]
    state.update(step="refine", refine={"questions": questions, "i": 0, "answers": []})
    n = len(questions)
    intro = text(f"Vamos refinar o seu CV: {n} pergunta{'s' if n > 1 else ''} rápida{'s' if n > 1 else ''}. "
                 "Escreva *saltar* para passar uma.")
    return state, [intro, _refine_question(state), event("refine_started")]


def _refine_answer(state, msg):
    r = state["refine"]
    issue = None if msg in SKIP else answers.problem("refine", msg)
    if issue:
        return state, _rejected(issue.replace("*nenhum*", "*saltar*") + "\n\n"
                                + _refine_question(state)["body"], [B_SKIP])
    if msg not in SKIP:
        r["answers"].append(f"{r['questions'][r['i']]} → {msg[:MAX_EDIT_CHARS]}")
    r["i"] += 1
    if r["i"] < len(r["questions"]):
        return state, [_refine_question(state)]
    if not r["answers"]:
        state.pop("refine")
        state["step"] = "menu"
        return state, [_menu_reply(NO_CHANGES, NO_CHANGES)]
    # On an AI error the global handler keeps the earlier state: resending the
    # last answer retries.
    instruction = "Acrescenta ao CV estes factos dados pelo utilizador: " + " | ".join(r["answers"])
    edits = state.get("edits", [])
    state["cv"] = _with_order(_keep_honest(llm.revise_cv(state["cv"], instruction, state.get("answers", {}),
                                                         earlier_edits=edits, profile=_profile(state)),
                                           state, also_said=instruction), state)
    state["edits"] = edits + [instruction]
    state.pop("refine")
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"]), fold=True), text(_review_prompt(state["cv"], bool(state.get("for_job")), state), _review_buttons(state)),
                   event("cv_refined")]


def _edit_cv(state):
    """Reopen the finished CV for changes (after the gap report, or from the menu)."""
    if not state.get("cv"):
        state["step"] = "menu"
        return state, [text("Ainda não tem um CV criado aqui. Escreva *2* para o criar.",
                            [btn("Criar CV", "2"), B_MENU])]
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"]), fold=True), text(EDIT_PROMPT, _review_buttons(state)),
                   event("cv_reopened")]


# ---------- Adding to a finished CV ----------

ADD_BUTTONS = [btn("+ Competências", "adicionar competencias"), btn("+ Formação", "adicionar formacao"),
               btn("+ Outro", "adicionar outro")]
ADD_CMDS = {"adicionar competencias": "competencias", "adicionar competencia": "competencias",
            "acrescentar competencias": "competencias", "adicionar formacao": "formacao",
            "acrescentar formacao": "formacao", "adicionar outro": "outro", "acrescentar outro": "outro"}
B_CANCEL_ADD = btn("Cancelar", "nao acrescentar")   # "cancelar" alone goes to the menu
ADD_OTHER = {   # kind: (button, question, choices, CV section for the AI)
    "experiencia": ("Experiência", "Que experiência quer acrescentar? Função, empresa ou lugar, datas e o que fazia.\n"
                    "Ex.: Vendedora, loja Vodacom Maputo, 2023, atendia clientes e vendia recargas",
                    ["Estágio", "Voluntariado", "Part-time", "Até hoje", "Menos de 1 ano", "1 a 2 anos"], "Experiência"),
    "linguas": ("Língua", "Que línguas fala, e a que nível?",
                ["Português (nativo)", "Inglês (básico)", "Inglês (intermédio)", "Inglês (fluente)", "Francês (básico)",
                 "Changana (nativo)", "Emakhuwa (nativo)", "Sena (nativo)", "Ronga (nativo)"], None),
    "certificado": ("Certificado", "Que certificado ou curso curto quer acrescentar? Nome, onde e ano.\n"
                    "Ex.: Curso de Excel, INEFP, 2024", templates.CERTS, "Formação (certificados e cursos)"),
    "actividade": ("Actividade", "Que actividade quer acrescentar? Ex.: Associação de estudantes, futebol, igreja",
                   ["Voluntariado", "Associação de estudantes", "Desporto", "Igreja", "Música", "Clube de debate"], "Outros"),
}


LONGER_AGAIN = ("Ainda cabe numa página: está curto demais. Desenvolve mais cada frase com os factos que já "
                "estão no CV e nas respostas (como, com quê, para quê, para quem), até passar de uma página. "
                "Nunca inventes nada.")


def _longer(state):
    """'Mais longo' must pass one page. Measured on the real layout: one more
    pass if it doesn't; if the facts still don't reach, say what to add."""
    layout = _layout_of(state)
    if pdf.page_count(state["cv"], layout) == 1:
        state["cv"] = _with_order(_keep_honest(llm.revise_cv(state["cv"], LONGER_AGAIN, state.get("answers", {}),
                                                             earlier_edits=state.get("edits", []),
                                                             profile=_profile(state)), state), state)
        state["cv"]["two_pages"] = True
    pages = pdf.page_count(state["cv"], layout)
    note = ""
    if pages == 1:
        note = ("Com o que me contou, o CV ainda cabe numa página: não acrescento nada que não tenha dito. "
                "Para ficar mais longo, acrescente competências, formação ou outras experiências (botões *+*). ")
    elif pages:
        note = f"O CV tem agora {pages} páginas. "
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"]), fold=True),
                   text(note + _review_prompt(state["cv"], bool(state.get("for_job")), state), _review_buttons(state)),
                   event("cv_edited")]


def _add_start(state, kind):
    """'+ Competências', '+ Formação', '+ Outro' on the finished CV."""
    state.update(step="cv_add", add_kind=kind)
    cv = state.get("cv") or {}
    if kind == "competencias":
        have = {norm(s.split(":")[0].split("(")[0]) for s in cv.get("skills", [])}
        from_job = [r["text"] for r in _req_items(state.get("job_reqs") or [], limit=99)]
        opts = [o for o in from_job + list(state.get("job_extra") or []) + SKILL_CHOICES[_profile(state)]
                if norm(o) not in have and not any(norm(o) in h or h in norm(o) for h in have if len(h) > 3)]
        return state, [tappable("Que competências quer acrescentar? Só as que tem mesmo.", opts,
                                buttons=[B_CANCEL_ADD])]
    if kind == "formacao":
        return state, [tappable("Que formação quer acrescentar? Curso, escola ou universidade e ano.\n"
                                "Ex.: Licenciatura em Contabilidade, UEM, 2024", EDU_CHOICES, buttons=[B_CANCEL_ADD])]
    if kind == "outro":
        return state, [text("O que quer acrescentar?", [btn(v[0], f"adicionar {k}") for k, v in ADD_OTHER.items()]
                            + [B_CANCEL_ADD])]
    label, question, opts, _ = ADD_OTHER[kind]
    return state, [tappable(question, opts, buttons=[B_CANCEL_ADD])]


def _split_items(msg):
    return [p.strip(" .") for p in re.split(r"[,;\n]| e (?=[A-ZÁÉÍÓÚ])", msg) if len(p.strip(" .")) >= 2]


def _add_answer(state, msg):
    kind = state.get("add_kind")
    n = norm(msg)
    if n.startswith("adicionar ") and n[len("adicionar "):] in ADD_OTHER:
        return _add_start(state, n[len("adicionar "):])
    if n in ("nao acrescentar", "nada") or msg in SKIP or kind not in ("competencias", "formacao", *ADD_OTHER):
        state.pop("add_kind", None)
        state["step"] = "cv_review"
        return state, [text(_review_prompt(state["cv"], bool(state.get("for_job")), state), _review_buttons(state))]
    if len(n) < 2 or answers.gibberish(msg):
        return _add_start(state, kind)
    cv = state["cv"]
    if kind in ("competencias", "linguas"):          # plain lists: added as said, no AI
        key = "skills" if kind == "competencias" else "languages"
        have = {norm(x) for x in cv.get(key, [])}
        new = [x[:60] for x in _split_items(msg) if norm(x) not in have]
        cv[key] = list(cv.get(key, [])) + new
        what = ", ".join(new) or "nada de novo"
    else:
        section = "Formação" if kind == "formacao" else ADD_OTHER[kind][3]
        instruction = f"Acrescenta à secção {section}, sem mudar o resto: {msg[:MAX_EDIT_CHARS]}"
        edits = state.get("edits", [])
        state["cv"] = _with_order(_keep_honest(llm.revise_cv(cv, instruction, state.get("answers", {}),
                                                             earlier_edits=edits, profile=_profile(state)),
                                               state, also_said=msg), state)
        state["edits"] = edits + [instruction]
        what = msg[:60]
    state.pop("add_kind", None)
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"]), fold=True),
                   text(f"Acrescentado: {what}. Quer acrescentar mais alguma coisa? "
                        + _review_prompt(state["cv"], bool(state.get("for_job")), state), _review_buttons(state)),
                   event("cv_added")]


def _cv_review(state, msg):
    if msg in OK:
        return _request_cv(state)
    if norm(msg) in ADD_CMDS:
        return _add_start(state, ADD_CMDS[norm(msg)])
    if state.get("job_ad") and msg in GAP_NOW:
        return _gap_report(state, state["job_ad"], state.get("job_reqs"), state.get("job_title", ""))
    if norm(msg) in {"1", "2", "3", "4"}:
        return _menu_choice(state, msg)
    if len(norm(msg)) < 4 or answers.gibberish(msg):
        return state, [text(REVIEW_PROMPT, REVIEW_BUTTONS)]
    size = LENGTH_CMDS.get(norm(msg))
    instruction = LENGTHS[size][1] if size else msg[:MAX_EDIT_CHARS]
    # Earlier requests count as user-given facts, so later edits keep them.
    # A length is not a fact: "curto" then "longo" must not pull both ways.
    edits = state.get("edits", [])
    state["cv"] = _with_order(_keep_honest(llm.revise_cv(state["cv"], instruction, state.get("answers", {}),
                                                         earlier_edits=edits, profile=_profile(state)),
                                           state, also_said="" if size else instruction), state)
    if size:
        state["length"] = size
        state["cv"]["two_pages"] = size == "longo"
        if size == "longo":
            return _longer(state)
    else:
        state["edits"] = edits + [instruction]
        if state.get("length") == "longo":
            state["cv"]["two_pages"] = True
    state["step"] = "cv_review"
    return state, [text(cv_to_text(state["cv"]), fold=True),
                   text(_review_prompt(state["cv"], bool(state.get("for_job")), state), _review_buttons(state)), event("cv_edited")]


def _ask_layout(state):
    state["step"] = "cv_layout"
    return state, [text(LAYOUT_PROMPT, LAYOUT_BUTTONS, web_body=LAYOUT_WEB)]


def _parse_layout(msg):
    n = norm(msg)
    number = int(n) if n.isdigit() else NUMBER_WORDS.get(n)
    if number and 1 <= number <= len(LAYOUT_IDS):
        return LAYOUT_IDS[number - 1]
    for key, vocab in LAYOUT_NAMES.items():
        if msg in vocab:
            return key
    return None


def _request_cv(state, fmt="docx"):
    """Send the CV as Word (the default) or PDF. The first time, ask for a
    layout and remember which format was asked for."""
    if not state.get("cv"):
        state["step"] = "menu"
        return state, [text("Primeiro preciso do seu CV. Escreva *2* para o criar.",
                            [btn("Criar CV", "2"), B_MENU])]
    if _locked(state):
        return _pay_wall(state)
    if state.get("layout") in pdf.LAYOUTS:
        return _send_cv(state, fmt)
    state["want"] = fmt
    return _ask_layout(state)


def _send_cv(state, fmt):
    if _locked(state):
        return _pay_wall(state)
    return _send_pdf(state) if fmt == "pdf" else _send_word(state)


# ---------- payment (manual M-Pesa / e-Mola, see payments.py) ----------

def _locked(state):
    """The Word/PDF files, cover letter and interview practice are paid,
    when payments are on and this student hasn't paid yet."""
    return payments.enabled() and not state.get("paid")


def _smart(state):
    """The AI helpers (questions written for the person, tasks to confirm,
    Refinar CV) are for Smart; everything is on when payments are off."""
    return not payments.enabled() or bool(state.get("smart"))


def _pay_wall(state, plan=payments.PACKAGE):
    if state.get("pay_status") == "pending":
        state["step"] = "menu"
        return state, [text(f"O seu pagamento (referência *{state.get('pay_ref')}*) está a ser confirmado. "
                            "Depois de confirmado, escreva *menu*.", [B_MENU])]
    # A new reference for each purchase (an upgrade after the package is a second one).
    if state.get("pay_status") == "confirmed" or state.get("pay_plan", payments.PACKAGE) != plan:
        state.pop("pay_ref", None)
        state.pop("pay_status", None)
    ref = state.setdefault("pay_ref", payments.new_ref())
    state["pay_plan"] = plan
    body = payments.instructions(ref, plan, has_package=bool(state.get("paid")))
    if state.get("pay_status") == "rejected":
        body = (f"Não conseguimos confirmar o código {state.get('pay_code', '')}. "
                "Verifique o SMS e envie o código certo.\n\n" + body)
    state["step"] = "pay_code"
    replies = [text(body, [B_MENU])]
    asked = "smart_asked" if plan == payments.SMART else "pay_asked"
    if not state.get(asked):
        state[asked] = True
        replies.append(event("smart_payment_asked" if plan == payments.SMART else "payment_asked"))
    return state, replies


def _smart_offer(state):
    """'smart' typed, or an AI helper asked for without Smart. First say what
    Smart is; the payment reference comes only after "Quero o Smart"."""
    if state.get("smart"):
        state["step"] = "menu"
        return state, [_menu_reply(SMART_ACTIVE, SMART_ACTIVE)]
    if not payments.enabled():     # pilot without payments: Smart is free to try
        state.update(smart=True, step="menu")
        return state, [_menu_reply(SMART_ON, SMART_ON), event("smart_on")]
    if state.get("step") == "smart_offer" or (
            state.get("pay_plan") == payments.SMART and state.get("pay_status") == "pending"):
        return _pay_wall(state, payments.SMART)       # "smart" again = yes; or already paying
    state["step"] = "smart_offer"
    return state, [text(payments.smart_offer(has_package=bool(state.get("paid"))),
                        [btn("Quero o Smart", "smart"), btn("Agora não", "agora nao")]),
                   event("smart_offered")]


def _pay_code(state, msg):
    code = payments.clean_code(msg)
    if not code:
        return state, [text("Isso não parece um código de transação. Copie o código do SMS do "
                            "M-Pesa ou e-Mola (ex.: 9C24ABCDEF), ou escreva *menu*.", [B_MENU])]
    plan = state.get("pay_plan", payments.PACKAGE)
    state.update(step="menu", pay_status="pending", pay_code=code)
    return state, [
        {"type": "payment", "ref": state["pay_ref"], "code": code, "plan": plan,
         "amount": payments.price(plan, has_package=bool(state.get("paid")))},
        text(f"Obrigado! Recebemos o código {code} (referência {state['pay_ref']}). Vamos confirmar "
             "o pagamento; depois escreva *menu*.", [B_MENU]),
        event("payment_submitted"),
    ]


def _cv_layout(state, msg):
    choice = _parse_layout(msg)
    if choice is None and msg in OK:
        choice = pdf.DEFAULT_LAYOUT
    if choice:
        state["layout"] = choice
        # The format asked for before the layout question; after "modelo",
        # the one the student last received.
        fmt = state.pop("want", None) or state.get("last_format", "docx")
        new_state, replies = _send_cv(state, fmt)
        return new_state, replies + [event(f"layout_{choice}")]
    if len(norm(msg)) >= 4:  # e.g. "mais curto" after a too-long warning
        return _cv_review(state, msg)
    return state, [text(LAYOUT_PROMPT, LAYOUT_BUTTONS, web_body=LAYOUT_WEB)]


def _layout_of(state):
    return state.get("layout") if state.get("layout") in pdf.LAYOUTS else pdf.DEFAULT_LAYOUT


def _send_word(state):
    """The default: the CV as an editable Word file, in the chosen layout's style."""
    layout = _layout_of(state)
    state["step"] = "menu"
    state["last_format"] = "docx"
    name = pdf.LAYOUTS[layout]["name"]
    return state, [
        {"type": "document", "bytes": word.render_docx(state["cv"], layout),
         "filename": word.filename(state["cv"])},
        text(f"Aqui está o seu CV em Word (modelo {name}). Pode editá-lo no Word, WPS Office ou "
             "Google Docs. Para enviar a empresas, peça também o *PDF*.",
             [btn("PDF", "pdf"), btn("Mudar modelo", "modelo"), btn("Comparar com vaga", "1"), B_MENU]),
        event("docx_sent"),
    ]


def _send_pdf(state):
    layout = _layout_of(state)
    name = pdf.LAYOUTS[layout]["name"]
    try:
        data = pdf.render_pdf(state["cv"], layout)
    except pdf.TooLong:
        state["want"] = "pdf"
        if layout != "compacto":
            state["step"] = "cv_layout"
            n = LAYOUT_IDS.index("compacto") + 1
            return state, [text(f"O CV não cabe numa página no modelo {name}. Escreva *{n}* para o "
                                "modelo Compacto, ou *mais curto* e eu encurto-o.",
                                [btn("Compacto", str(n)), btn("Mais curto", "mais curto")])]
        state["step"] = "cv_review"
        return state, [text("O CV não cabe numa página. Escreva *mais curto* e eu encurto-o.",
                            [btn("Mais curto", "mais curto")])]
    state["step"] = "menu"
    state["last_format"] = "pdf"
    return state, [
        {"type": "document", "bytes": data, "filename": pdf.filename(state["cv"])},
        text(f"Aqui está o seu CV em PDF (modelo {name}), pronto a enviar a empresas. "
             "Escreva *word* para a versão editável, *modelo* para mudar o modelo, ou *menu*.",
             [btn("Word (editável)", "word"), btn("Mudar modelo", "modelo"),
              btn("Comparar com vaga", "1"), B_MENU]),
        event("pdf_sent"),
    ]


# ---------- 2. Gap analysis ----------

def _gap_cv(state, msg):
    if norm(msg) == "2":
        return _menu_choice(state, "2")
    if len(msg) < MIN_AD_CHARS or answers.gibberish(msg):
        return state, [text("Isso não parece um CV. Cole o texto completo do CV, ou escreva *2* para o criar.",
                            [btn("Criar CV", "2"), B_MENU])]
    state["cv_raw"] = msg[:MAX_CV_CHARS]
    state["step"] = "gap_ad"
    return state, [text("Obrigado. Agora cole o texto do anúncio da vaga.")]


def _gap_ad(state, msg):
    if state.get("job_ad") and msg in SAME_AD:
        return _gap_report(state, state["job_ad"], state.get("job_reqs"), state.get("job_title", ""))
    if len(msg) < MIN_AD_CHARS or answers.gibberish(msg):
        return state, [text("O anúncio parece curto demais. Cole o texto completo da vaga.")]
    return _gap_report(state, msg[:MAX_AD_CHARS])


def _gap_report(state, ad, reqs=None, title=""):
    if not reqs:
        out = llm.extract_requirements(ad)
        if out.get("is_job_ad") is False or not out.get("requirements"):
            return state, [text(NOT_AN_AD, [B_MENU]), event("ad_rejected")]
        reqs, title = out["requirements"], out.get("job_title", "")
        state.update(job_reqs=reqs, job_title=title)
    state["job_ad"] = ad
    catalogue = gap.load_courses()
    report = gap.analyse(reqs, _cv_text_for_analysis(state), catalogue, judge=llm.judge_requirements)
    state["step"] = "menu"
    body = gap.format_report(report, catalogue, title)
    if state.get("cv"):
        after = text("Escreva *editar* para melhorar o CV, *3* para uma carta para esta vaga, "
                     "*4* para treinar a entrevista, ou *menu*.",
                     [btn("Melhorar o CV", "editar"), btn("Escrever carta", "3"),
                      btn("Treinar entrevista", "4 mesma"), B_MENU])
    else:   # a pasted CV: nothing to edit here
        after = text("Escreva *3* para uma carta para esta vaga, *4* para treinar a entrevista, ou *menu*.",
                     [btn("Escrever carta", "3"), btn("Treinar entrevista", "4 mesma"), B_MENU])
    return state, [text(body), after, event("gap_report")]


# ---------- 3. Cover letter ----------

def _letter(state, msg):
    if msg in SAME_AD and state.get("job_ad"):
        ad = state["job_ad"]
    elif len(msg) < MIN_AD_CHARS:
        buttons = [btn("Mesma vaga", "mesma")] if state.get("job_ad") else None
        return state, [text("Cole o texto completo do anúncio da vaga.", buttons)]
    else:
        ad = state["job_ad"] = msg[:MAX_AD_CHARS]
    letter = llm.cover_letter(_cv_text_for_analysis(state), ad, profile=_profile(state))
    state["step"] = "menu"
    return state, [text(letter),
                   text("Reveja e ajuste antes de enviar. Escreva *menu* para voltar.",
                        [btn("Treinar entrevista", "4 mesma"), B_MENU]),
                   event("cover_letter")]


# ---------- 4. Mock interview ----------

B_STOP = btn("Parar treino", "menu")


IV_ROLES = ["Estágio", "Vendas", "Atendimento ao cliente", "Contabilidade", "Administração", "Informática",
            "Motorista", "Professor(a)", "Enfermagem", "Logística"]
IV_PICK = "Para que entrevista quer treinar? Assim as perguntas são as dessa vaga e do seu CV."
IV_ROLE = ("Para que função ou área é a entrevista? E a empresa, se souber.\n"
           "Ex.: Estágio em contabilidade no BCI")
MAX_IV_CONTEXT = 3500


def _cv_job(state):
    """The job the CV is about: the ready-made one, else the latest job."""
    if state.get("interview") == "tpl" and state.get("tpl") in templates.TEMPLATES:
        return _tpl_title(state)
    exp = (state.get("cv") or {}).get("experience") or []
    return exp[0].get("title", "") if exp else ""


def _interview_choose(state):
    """Before practising: which interview? The last vacancy, another, or a role."""
    buttons = []
    if state.get("job_ad"):
        title = (state.get("job_title") or "a última vaga")[:20]
        buttons.append(btn(f"Vaga: {title}", "mesma"))
    job = _cv_job(state)
    if job:
        buttons.append(btn(f"{job[:22]} (o meu CV)", "o meu cv"))
    buttons += [btn("Colar outra vaga" if state.get("job_ad") else "Colar uma vaga", "outra vaga"),
                btn("Sem vaga: uma função", "funcao")]
    state["step"] = "iv_pick"
    return state, [text(IV_PICK + " Pode também colar o anúncio aqui.", buttons)]


def _interview_pick(state, msg):
    n = norm(msg)
    if msg in SAME_AD and state.get("job_ad"):
        return _interview_start(state, ad=state["job_ad"])
    if n == "o meu cv" and _cv_job(state):
        return _interview_start(state, role=_cv_job(state))
    if n in ("outra vaga", "outra", "colar outra vaga", "colar uma vaga"):
        return state, [text("Cole aqui o texto do anúncio da vaga.", [btn("Sem vaga: uma função", "funcao")])]
    if n in ("funcao", "sem vaga", "sem vaga uma funcao", "geral"):
        roles = ([_cv_job(state)] if _cv_job(state) else []) + IV_ROLES
        return state, [text(IV_ROLE, **choices(roles, single=True))]
    if len(msg) >= MIN_AD_CHARS and not answers.gibberish(msg):      # a pasted ad
        return _interview_start(state, ad=msg[:MAX_AD_CHARS])
    if len(n) >= 3 and not answers.gibberish(msg):                   # a role ("estágio em contabilidade")
        return _interview_start(state, role=msg[:200])
    return _interview_choose(state)


def _interview_context(state, ad="", role=""):
    """What the practice knows: the vacancy (or the role they typed), its
    requirements by importance, and the CV."""
    parts = [f"Perfil: {'com experiência profissional' if _profile(state) == 'worker' else 'estudante ou recém-formado'}."]
    if ad:
        same = ad == state.get("job_ad")
        if same and state.get("job_reqs"):
            reqs = sorted((gap._as_item(r) for r in state["job_reqs"]), key=lambda r: -r["importance"])
            parts.append(f"Vaga: {state.get('job_title') or ''}. Requisitos por importância: " + "; ".join(
                f"{r['requirement']} ({gap.importance_label(r['importance'], r['kind'])})" for r in reqs) + ".")
        parts.append("Anúncio:\n" + ad[:1800])
    elif role:
        parts.append(f"Entrevista para: {role} (sem anúncio).")
    cv = _cv_text_for_analysis(state)
    parts.append("CV da pessoa:\n" + cv[:1500] if cv else "Ainda não há CV: pergunta sobre a formação e experiência em geral.")
    return "\n".join(parts)[:MAX_IV_CONTEXT]


def _interview_start(state, ad="", role=""):
    context = _interview_context(state, ad, role)
    out = llm.interview_questions(context, profile=_profile(state))
    questions = out["questions"]
    if not questions:
        raise llm.LLMError("no questions")
    target = out["role"] or role or state.get("job_title") or "a sua entrevista"
    if out["company"]:
        target += f" na {out['company']}"
    state.update(step="interview", iq=0, questions=questions, iv_ctx=context, iv_target=target)
    return state, [text(f"Treino para: *{target}*. {len(questions)} perguntas, como as faria o recrutador; "
                        f"responda como na entrevista.\n\nPergunta 1/{len(questions)}: {questions[0]}", [B_STOP]),
                   event("interview_started")]


def _interview_answer(state, msg):
    qs, i = state["questions"], state["iq"]
    feedback = llm.interview_feedback(qs[i], msg, state.get("iv_ctx", ""))
    i += 1
    if i < len(qs):
        state["iq"] = i
        return state, [text(feedback), text(f"Pergunta {i + 1}/{len(qs)}: {qs[i]}", [B_STOP])]
    target = state.get("iv_target", "")
    state["step"] = "menu"
    for k in ("questions", "iq", "iv_ctx", "iv_target"):
        state.pop(k, None)
    return state, [text(feedback),
                   text(f"Fim do treino{' para ' + target if target else ''}. Escreva *4* para outro treino ou *menu*.",
                        [btn("Novo treino", "4"), B_MENU]),
                   event("interview_completed")]
