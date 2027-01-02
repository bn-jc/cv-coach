"""Anthropic API wrapper for the CV assistant (brand name in brand.py).

Every function returns plain Python data. All model calls go through `_call`,
so tests can replace that one function.

Rule for every prompt: never invent experience, dates, employers, schools or
certificates. If the user did not give it, leave it out.
"""
import contextvars
import json
import logging
import os
import re
import time
from contextlib import contextmanager

import anthropic

import brand
from gap import normalize
from textmatch import allowed_typos, norm, osa

MODEL = os.getenv("CV_COACH_MODEL", "claude-opus-5-5")

_client = None

BASE_RULES = (
    f"És {brand.ROLE}. Ajudas pessoas em Moçambique a conseguir emprego ou estágio: "
    "sobretudo estudantes e recém-formados, mas também quem já trabalha. "
    "Escreve em português de Moçambique, claro e simples. "
    "REGRA ABSOLUTA: nunca inventes experiência, datas, empregadores, escolas, "
    "cursos, certificados ou números. Usa só o que o utilizador escreveu. "
    "Se faltar informação, omite-a em vez de a inventar. "
    "Num CV, nunca escrevas notas, explicações ou perguntas à pessoa: só o conteúdo do CV. "
    "O utilizador pode escrever com erros de ortografia ou sem acentos "
    "(ex.: 'lisensiatura', 'contabelidade', 'ezel', 'ingles'): percebe o que quis dizer "
    "e escreve sempre a forma correcta, sem mudar os factos. Nomes de empresas e "
    "escolas: corrige só erros evidentes (ex.: 'vodacon' -> 'Vodacom')."
)


class LLMError(Exception):
    pass


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


# US$ per million tokens (input, output), from Anthropic's price list. Used
# only for the cost estimate in /stats; check current prices when you change
# CV_COACH_MODEL. Thinking tokens are billed as output and are included.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-4-8": (5.00, 25.00),  # possible server-side fallback model
    "claude-sonnet-5": (2.00, 10.00),
}

# Usage records for the current request. app.process() collects them with
# track_usage() and stores them; outside that, nothing is recorded.
_usage = contextvars.ContextVar("llm_usage", default=None)


@contextmanager
def track_usage():
    records = []
    token = _usage.set(records)
    try:
        yield records
    finally:
        _usage.reset(token)


def estimate_cost(model, input_tokens, output_tokens):
    price = PRICES.get(model)
    if not price:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


def _record(kind, started, resp=None, error=None):
    records = _usage.get()
    if records is None:
        return
    usage = getattr(resp, "usage", None)
    model = getattr(resp, "model", None) or MODEL
    tokens_in = (getattr(usage, "input_tokens", 0) or 0) if usage else 0
    tokens_out = (getattr(usage, "output_tokens", 0) or 0) if usage else 0
    records.append({
        "kind": kind, "model": model, "error": error,
        "input_tokens": tokens_in, "output_tokens": tokens_out,
        "cost_usd": estimate_cost(model, tokens_in, tokens_out) if usage else None,
        "ms": int((time.monotonic() - started) * 1000),
    })


def _call(system, user, schema=None, max_tokens=4000, kind="other"):
    """One model call. Returns parsed JSON if `schema` is given, else text.
    `kind` names the step (e.g. 'draft_cv') for the usage numbers in /stats."""
    output_config = {"effort": "low"}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    started = time.monotonic()
    try:
        resp = _get_client().beta.messages.create(
            model=MODEL,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config=output_config,
            # On a safety decline, let the API retry on its recommended model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIError as e:
        _record(kind, started, error=type(e).__name__)
        raise LLMError(str(e)) from e
    if resp.stop_reason == "refusal":
        _record(kind, started, resp, error="refusal")
        raise LLMError("refusal")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not schema:
        _record(kind, started, resp)
        return text
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        _record(kind, started, resp, error="invalid_json")
        raise LLMError("invalid JSON from model") from e
    _record(kind, started, resp)
    return parsed


# ---------- CV ----------

_ENTRY = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "org": {"type": "string"},
        "dates": {"type": "string"},
        "details": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "org", "dates", "details"],
    "additionalProperties": False,
}

CV_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "contact": {"type": "string"},
        "summary": {"type": "string"},
        "experience": {"type": "array", "items": _ENTRY},
        "education": {"type": "array", "items": _ENTRY},
        "projects": {"type": "array", "items": _ENTRY},
        "skills": {"type": "array", "items": {"type": "string"}},
        "certifications": {"type": "array", "items": {"type": "string"}},
        "languages": {"type": "array", "items": {"type": "string"}},
        "extras": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "contact", "summary", "experience", "education", "projects",
                 "skills", "certifications", "languages", "extras"],
    "additionalProperties": False,
}


def _numbers(text):
    return set(re.findall(r"\d+", text))


_ONGOING = r"(?:presente|actual|atual|hoje|agora|now|present)"


def _durations(text, this_year=None):
    """Year counts the user's own dates give: '2019-2026' allows 7, and
    '2019 - presente' allows the years up to now. Lets the CV say '7 anos
    de experiência' without that counting as an invented number."""
    this_year = this_year or time.localtime().tm_year
    found = set()
    for a, b in re.findall(rf"((?:19|20)\d\d)\s*(?:-|–|—|a|até|ate|to)\s*((?:19|20)\d\d|{_ONGOING})",
                           text.lower()):
        end = int(b) if b.isdigit() else this_year
        if end > int(a):
            found.add(str(end - int(a)))
    return found


_LINK_WORDS = {"de", "da", "do", "das", "dos", "e", "em", "para", "of", "and", "the"}


def ground_cv(cv, source):
    """Remove what the model may have invented: employers or schools the user
    never mentioned, and dates or numbers that are not in the user's text."""
    src_norm = normalize(source)
    src_words = set(norm(source).split())  # doubled letters collapsed: "bcii" -> "bci"
    src_nums = _numbers(source) | _durations(source)

    def seen(word):
        # Exact, or a close spelling the model corrected ("vodacon" -> "vodacom").
        if re.search(rf"\b{re.escape(word)}\b", src_norm):
            return True
        word = norm(word)
        if word in src_words:
            return True
        k = allowed_typos(word)
        return k > 0 and any(abs(len(w) - len(word)) <= k and osa(w, word) <= k for w in src_words)

    def known(org):
        words = [w for w in normalize(org).split() if len(w) > 2]
        if not words or any(seen(w) for w in words):
            return True
        # The student wrote the acronym and the model wrote the name out:
        # "UP" -> "Universidade Pedagógica", "UEM" -> "Universidade Eduardo Mondlane".
        initials = "".join(w[0] for w in normalize(org).split() if w not in _LINK_WORDS)
        if len(initials) < 2:
            return False
        # Longer acronyms are not always exact initials: ISCTEM.
        slack = 1 if len(initials) >= 4 else 0
        return any(abs(len(w) - len(initials)) <= slack and osa(w, initials) <= slack for w in src_words)

    def clean(line):
        return line if _numbers(line) <= src_nums else ""

    for key in ("experience", "education", "projects"):
        kept = []
        for e in cv.get(key, []):
            if not known(e.get("org", "")):
                continue
            e["dates"] = clean(e.get("dates", ""))
            e["details"] = [d for d in e.get("details", []) if clean(d)]
            kept.append(e)
        cv[key] = kept
    sentences = re.split(r"(?<=[.!?])\s+", cv.get("summary", ""))
    cv["summary"] = " ".join(x for x in sentences if clean(x))
    for key in ("skills", "certifications", "languages", "extras"):
        cv[key] = [x for x in cv.get(key, []) if clean(x)]
    return cv


# Words that say nothing about what the person did ("Desempenho da função de
# Data Engineer na Vodacom" only repeats the job title and employer).
_FILLER = set("""
a o as os um uma de do da dos das em no na nos nas e com para por como ao
desempenho desempenhar desempenhei exercicio exercer exerci exercendo funcao funcoes
cargo responsavel responsabilidades trabalho trabalhei trabalhar atuacao actuacao atuar
actuar empresa posicao papel servico servicos actividades atividades
""".split())


def drop_filler(cv):
    """Remove experience bullets that only restate the job title or employer."""
    for e in cv.get("experience", []):
        own = set(normalize(f"{e.get('title', '')} {e.get('org', '')}").split())
        e["details"] = [d for d in e.get("details", [])
                        if set(normalize(d).split()) - _FILLER - own]
    return cv


def mark_expected(cv, this_year=None):
    """A course that ends this year or later is still under way: '2027'
    becomes 'Conclusão prevista: 2027' instead of looking finished."""
    this_year = this_year or time.localtime().tm_year
    for e in cv.get("education", []):
        year = (e.get("dates") or "").strip()
        if re.fullmatch(r"\d{4}", year) and int(year) >= this_year:
            e["dates"] = f"Conclusão prevista: {year}"
    return cv


def format_phones(cv):
    """Group Mozambican mobile numbers so they read easily: 849902174 ->
    84 990 2174 (same digits, only spaces added; +258 kept)."""
    cv["contact"] = re.sub(r"(?<![\d+])(\+?258\s?)?(8[2-7])(\d{3})(\d{4})(?!\d)",
                           lambda m: f"{'+258 ' if m[1] else ''}{m[2]} {m[3]} {m[4]}",
                           cv.get("contact", ""))
    return cv


# A note to the person ("Nota: retirei…", "diga-me…") is not CV content: it
# would be printed in the file that goes to employers.
_NOTE = re.compile(r"^\s*(nota|obs|observa[cç][aã]o|aten[cç][aã]o)\s*[:\-]|\bdiga-me\b|\bretirei\b|"
                   r"n[aã]o foram ditas|\bpara o alongar\b|\bsem inventar\b|\bcom os factos que deu\b", re.I)
_CARTA = re.compile(r"\bcarta de condu[cç][aã]o\b", re.I)


def tidy_sections(cv):
    """Notes to the person out of every list; a driving licence under
    certifications, not skills; a 'Línguas: …' skill line out when the
    languages have their own section."""
    for key in ("skills", "certifications", "languages", "extras"):
        cv[key] = [x for x in cv.get(key) or [] if not _NOTE.search(str(x))]
    for e in (cv.get("experience") or []) + (cv.get("education") or []) + (cv.get("projects") or []):
        e["details"] = [d for d in e.get("details") or [] if not _NOTE.search(str(d))]
    if _NOTE.search(cv.get("summary") or ""):
        cv["summary"] = " ".join(s for s in re.split(r"(?<=[.!?])\s+", cv["summary"]) if not _NOTE.search(s))
    cartas = [s for s in cv.get("skills") or [] if _CARTA.search(s) and len(s) < 60]
    if cartas:
        cv["skills"] = [s for s in cv["skills"] if s not in cartas]
        have = " ".join(cv.get("certifications") or []).lower()
        cv["certifications"] = list(cv.get("certifications") or []) + [c for c in cartas if c.lower() not in have]
    if cv.get("languages"):
        cv["skills"] = [s for s in cv.get("skills") or [] if not re.match(r"\s*l[íi]nguas?\s*:", s, re.I)]
    return cv


def _clean_cv(cv, facts):
    return tidy_sections(format_phones(mark_expected(drop_filler(ground_cv(cv, facts)))))


def _facts(answers):
    return "\n".join(f"{k}: {v}" for k, v in answers.items())


# Who the student is: "student" (students and recent graduates, the default)
# or "worker" (already works). Each changes what the CV makes the most of.
PROFILE_CV = {
    "student": ("O utilizador é estudante ou recém-formado: valoriza o curso, o ano ou a conclusão, "
                "o trabalho final e os projectos do curso (em 'details' da formação), e os estágios, "
                "trabalhos e voluntariado (em 'experience'). Actividades estudantis vão em 'extras'. "
                "Se ainda está a estudar, mostra-o (ex.: 'em curso', '3º ano') só se o utilizador o disse. "),
    "worker": ("O utilizador já trabalha: valoriza a experiência profissional (funções, empresas e "
               "resultados que ele deu), do emprego mais recente para o mais antigo; a formação "
               "vem depois, curta. "),
}
PROFILE_LETTER = {
    "student": ("O candidato é estudante ou recém-formado: apoia-te na formação, projectos, estágios "
                "e vontade de aprender, sem pedir desculpa pela pouca experiência. "),
    "worker": ("O candidato já tem experiência profissional: apoia-te nas funções e resultados que "
               "estão no CV e liga-os aos requisitos da vaga. "),
}
PROFILE_INTERVIEW = {
    "student": "para um estudante ou recém-formado",
    "worker": "para alguém com experiência profissional",
}


def _profile(p):
    return p if p in PROFILE_CV else "student"


DETAILS_RULE = ("Em 'details' da experiência, escreve só tarefas, projectos ou resultados dados "
                "pelo utilizador. Nunca escrevas uma frase que só repete o cargo ou a empresa "
                "(ex.: 'Desempenho da função de Contabilista na Mcel'); sem factos, deixa 'details' vazio. ")
# A full CV from the facts given: short answers still make full sentences.
FULL_RULE = ("Escreve um CV cheio, nunca uma lista seca: 'summary' com 3 a 4 frases (50 a 80 palavras): quem é, "
             "a experiência ou formação, o que faz melhor e o que traz à função. Em 'details' de cada emprego, "
             "estágio ou curso com tarefas dadas, cada tarefa numa frase completa de 12 a 20 palavras que explica "
             "como, com quê e para quê, a partir do que a pessoa disse (ex.: 'Corrigi erros' -> 'Corrigi erros "
             "reportados pelos utilizadores, analisando a causa e testando a correcção antes de a publicar'). "
             "Competências agrupadas por tema, uma por linha ('Tema: a, b, c'). Cheio é explicar melhor, nunca "
             "inventar: sem tarefas, números, empresas, datas ou ferramentas que a pessoa não deu. ")
# Structure that uses every fact the person gave, without adding any.
LAYOUT_RULE = ("Usa todos os factos dados. Resultados com números vão no emprego ou estágio a que "
               "pertencem, em 'details'. Projectos (pessoais, do curso ou do emprego) com "
               "detalhe vão em 'projects' (título, onde, quando, o que fez). Certificados e cursos "
               "certificados vão em 'certifications', não em 'extras'. Com 6 ou mais competências de "
               "tipos diferentes, agrupa-as em 'skills', uma linha por grupo no formato 'Grupo: a, b, c' "
               "(ex.: 'Linguagens: Python, SQL', 'Cloud: AWS'), sem acrescentar nenhuma. Não traduzas "
               "cargos, nomes de empresas nem tecnologias, e usa no resumo o mesmo cargo escrito na "
               "experiência. ")


# ---------- Validation: the AI checks the CV it wrote ----------

log = logging.getLogger("cv_coach.llm")
VALIDATE_CV = os.environ.get("CV_VALIDATION", "1") != "0"
ISSUE_KINDS = ["inventado", "nota_a_pessoa", "duplicado", "seccao_errada", "voz_misturada", "nivel_acima",
               "requisito_nao_confirmado"]
VALIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "issues": {"type": "array", "items": {
            "type": "object",
            "properties": {"problem": {"type": "string", "enum": ISSUE_KINDS}, "text": {"type": "string"}},
            "required": ["problem", "text"], "additionalProperties": False}},
        "cv": CV_SCHEMA,
    },
    "required": ["issues", "cv"],
    "additionalProperties": False,
}


def validate_cv(cv, facts, request="", job="", trade=""):
    """A second look, by the AI, at the CV it just wrote: everything in it
    must come from the person's data. Returns (cv, issue kinds). Without
    issues the CV is returned unchanged; with issues, the corrected one,
    cleaned again. If the check itself fails, the CV stands as it was."""
    if not VALIDATE_CV:
        return cv, []
    content = {k: v for k, v in cv.items() if k in CV_SCHEMA["properties"]}
    system = BASE_RULES + (
        " És o revisor. Verifica o CV contra os dados da pessoa, frase a frase, e aponta em 'issues': "
        "inventado (tarefa, resultado, número, empresa, escola, data, ferramenta, lugar ou certificado que "
        "não está nos dados; explicar melhor uma tarefa dada NÃO é inventar); nota_a_pessoa (notas, "
        "explicações ou pedidos à pessoa dentro do CV); duplicado (o mesmo facto repetido, ex.: a língua em "
        "competências e em línguas); seccao_errada (ex.: carta de condução em competências); voz_misturada "
        "('eu' numa parte e terceira pessoa noutra); nivel_acima (um nível maior do que a pessoa deu); "
        "requisito_nao_confirmado (um requisito da vaga que a pessoa não confirmou). Em 'text', a frase "
        "com o problema. Em 'cv', o CV corrigido: tira ou corrige só o que apontaste e deixa o resto "
        "igual, palavra por palavra. Sem problemas: 'issues' vazio e 'cv' igual ao recebido. "
        + (f"Vaga (a pessoa confirmou só o que está nos dados): {job} " if job else "")
        + (f"Trabalho prático: {trade}; as tarefas vêm de uma lista que a pessoa marcou. " if trade else "")
    )
    user = (f"Dados da pessoa:\n{facts}\n\n"
            + (f"Último pedido (um pedido de estilo; só é facto o que a pessoa escreveu nele): {request}\n\n"
               if request else "")
            + f"CV (JSON):\n{json.dumps(content, ensure_ascii=False)}")
    try:
        out = _call(system, user, VALIDATE_SCHEMA, max_tokens=4000, kind="validate_cv")
    except LLMError:
        log.warning("CV validation failed; keeping the CV as written")
        return cv, []
    if not isinstance(out, dict):
        return cv, []
    issues = [i for i in out.get("issues") or [] if isinstance(i, dict) and i.get("problem") in ISSUE_KINDS]
    kinds = sorted({i["problem"] for i in issues})
    if not issues or not isinstance(out.get("cv"), dict) or not out["cv"].get("name"):
        return cv, kinds
    log.info("CV validation fixed: %s", ", ".join(kinds))      # kinds only: no CV text in the logs
    fixed = _clean_cv(out["cv"], facts + ("\n" + request if request else ""))
    return {**cv, **{k: fixed[k] for k in fixed if k in CV_SCHEMA["properties"]}}, kinds


def draft_cv(answers, profile="student", job="", trade=""):
    """answers: dict of question key -> user's text. Returns a CV dict. With
    `job` (the vacancy's title and requirements), the CV is aimed at it."""
    facts = _facts(answers)
    for_job = (
        f"O CV é para esta vaga: {job} Dá destaque aos factos que respondem aos requisitos: no resumo, "
        "e pondo primeiro as competências pedidas. Nunca digas que a pessoa tem um requisito que ela "
        "não confirmou nos dados, e nunca ponhas um que disse não ter. Usa exactamente o nível que "
        "a pessoa escolheu (ex.: 'Excel (intermédio)'), nunca um maior. " if job else "")
    system = BASE_RULES + (
        " Cria um CV de uma página, adequado a sistemas ATS: frases claras, "
        "verbos de ação, sem tabelas. "
        + PROFILE_CV[_profile(profile)] +
        "Em 'dates' usa só datas dadas pelo utilizador; se não houver, deixa vazio. "
        "Se o utilizador não tem experiência, 'experience' fica vazio. "
        "Podes dizer quantos anos de experiência tem, calculados só a partir das datas que deu. "
        + DETAILS_RULE + LAYOUT_RULE + for_job + (TRADE_RULE.format(trade=trade) if trade else FULL_RULE)
    )
    cv = _clean_cv(_call(system, f"Dados do utilizador:\n{facts}", CV_SCHEMA, kind="draft_cv"), facts)
    return validate_cv(cv, facts, job=job, trade=trade)[0]


# Ready-made CVs for practical jobs (templates.py): the person ticked tasks from a list.
TRADE_RULE = (
    "O CV é para um trabalho prático: {trade}. Linguagem simples e concreta, sem palavras de escritório, "
    "mas um CV completo e cheio, nunca uma lista seca de palavras. "
    "'summary': 3 a 4 frases: o trabalho que procura; os anos de experiência (só a partir das datas dadas) "
    "ou, se ainda não trabalhou nesta função, que procura o primeiro emprego; dois ou três pontos fortes "
    "tirados das tarefas confirmadas e das qualidades que a pessoa escolheu; e a disponibilidade, se a deu. "
    "Se trabalhou: em 'details' de cada emprego, cada tarefa confirmada vira uma frase completa de 10 a 18 "
    "palavras, na primeira pessoa, que explica como e para quê a faz (ex.: 'Transportar pessoas' -> "
    "'Transporto passageiros com conforto e segurança, cumprindo os horários e os percursos combinados'). "
    "Se ainda não trabalhou nesta função: 'experience' fica VAZIO (nunca um emprego sem empresa nem datas); "
    "as tarefas confirmadas vão em 'skills', uma por linha no formato 'Tema: frase de 8 a 14 palavras' "
    "(ex.: 'Condução: segura e pontual, também em longas distâncias e com carga'). "
    "Se trabalhou, 'skills' tem as tarefas como competências curtas diferentes das frases dos empregos "
    "(ex.: 'Assentamento de blocos', 'Leitura de plantas simples'). Em ambos os casos junta a 'skills' as "
    "qualidades escolhidas (ex.: 'Pontualidade', 'Honestidade'). "
    "Elaborar é explicar melhor o que a pessoa confirmou; nunca acrescentes tarefas, empresas, números, "
    "veículos ou lugares que ela não deu. "
    "A escolaridade vai em 'education'; carta de condução (com o que a categoria permite conduzir, ex.: "
    "'Carta de condução - Categoria C: veículos pesados de mercadorias') e cursos em 'certifications'. "
    "Em 'extras': a disponibilidade numa linha ('Disponibilidade: imediata, turnos, viagens'), o regime e "
    "outras escolhas dadas. Não escrevas referências. ")


def revise_cv(cv, instruction, answers, earlier_edits=(), profile="student"):
    """Apply a user's edit request ('mais curto', 'mais formal', ...)."""
    facts = _facts(answers)
    cv = {k: v for k, v in cv.items() if k in CV_SCHEMA["properties"]}   # only CV content
    if earlier_edits:
        facts += "\nPedidos anteriores do utilizador: " + " | ".join(earlier_edits)
    system = BASE_RULES + (
        " Revê o CV segundo o pedido do utilizador. Mantém os factos; "
        "podes reescrever, encurtar ou reorganizar, mas não acrescentes factos "
        "que não estejam nos dados originais. Se o pedido trouxer factos novos "
        "escritos pelo utilizador, podes usá-los. " + PROFILE_CV[_profile(profile)] + DETAILS_RULE
        + LAYOUT_RULE
    )
    user = (f"Dados originais:\n{facts}\n\nCV atual (JSON):\n"
            f"{json.dumps(cv, ensure_ascii=False)}\n\nPedido: {instruction}")
    out = _clean_cv(_call(system, user, CV_SCHEMA, kind="revise_cv"), facts + "\n" + instruction)
    return validate_cv(out, facts, request=instruction)[0]


# ---------- Tasks to confirm ----------

# Questions whose example Lena can fit to the person (the rest stay generic).
EXAMPLE_KEYS = ("formacao", "experiencia", "competencias", "linguas_extras")

TASKS_SCHEMA = {
    "type": "object",
    "properties": {
        "role": {"type": "string"},
        "tasks": {"type": "array", "items": {"type": "string"}},
        "examples": {
            "type": "object",
            "properties": {k: {"type": "string"} for k in EXAMPLE_KEYS},
            "required": list(EXAMPLE_KEYS),
            "additionalProperties": False,
        },
    },
    "required": ["role", "tasks", "examples"],
    "additionalProperties": False,
}
MAX_TASKS = 5
MAX_EXAMPLE_CHARS = 90


def suggest_tasks(facts, profile="student", want_tasks=True, examples=None, job=""):
    """One call that fits the rest of the CV questions to the person.

    facts: what they have said so far (course, jobs). Returns {"role", "tasks",
    "examples"}: typical tasks for the latest role for them to confirm (only
    if want_tasks; nothing goes into the CV unless they pick it), and for each
    key of `examples` ({key: generic example}) an example that fits their field,
    e.g. "Python, SQL, Spark" for a data engineer instead of "Excel, vendas".
    """
    examples = examples or {}
    wanted = "\n".join(f"- {k}: {v}" for k, v in examples.items()) or "(nenhum)"
    system = BASE_RULES + (
        " Ajudas a personalizar as perguntas de um CV para esta pessoa. "
        + ((f"Tarefas: para esta experiência dela: «{job[:200]}» (não a mais recente), sugere"
            if job else "Tarefas: escolhe a experiência mais recente (emprego, estágio, projecto ou voluntariado) "
           "e sugere")
           + " 5 tarefas ou realizações típicas dessa função, que ela vai confirmar ou não: "
           "são perguntas, não afirmações. Cada tarefa começa por um verbo no pretérito perfeito, "
           "na 1.ª pessoa (ex.: 'Criei', 'Atendi'), máx. 8 palavras, sem números, percentagens, "
           "nomes de clientes nem empresas. Varia os tipos de tarefa. 'role': cargo e organização, "
           "curto (ex.: 'Data Engineer na Vodacom'). Sem experiência: 'role' e 'tasks' vazios. "
           if want_tasks else "Não sugiras tarefas: 'role' e 'tasks' vazios. ")
        + "Exemplos: para cada pergunta pedida, escreve um exemplo curto (máx. 60 caracteres) no "
        "mesmo formato do exemplo genérico, mas da área e do nível desta pessoa (ex.: para um "
        "engenheiro de dados, competências 'Python, SQL, Spark, AWS Glue'). São só inspiração: não "
        "copies o nome, a empresa nem a escola dela. Para perguntas não pedidas, string vazia."
    )
    user = f"Dados da pessoa:\n{facts}\n\nExemplos a adaptar (pergunta: exemplo genérico):\n{wanted}"
    out = _call(system, user, TASKS_SCHEMA, max_tokens=800, kind="suggest_tasks")
    if not isinstance(out, dict):
        return {"role": "", "tasks": [], "examples": {}}
    tasks = [t.strip() for t in out.get("tasks", []) if isinstance(t, str) and t.strip()] if want_tasks else []
    fitted = {}
    for k in examples:
        ex = (out.get("examples") or {}).get(k)
        if isinstance(ex, str):
            ex = " ".join(ex.replace("*", "").split()).strip(" .")
            if 3 <= len(ex) <= MAX_EXAMPLE_CHARS:
                fitted[k] = ex
    return {"role": str(out.get("role", "")).strip(), "tasks": tasks[:MAX_TASKS], "examples": fitted}


# ---------- Smart mode: the AI writes the interview ----------

TOPICS = ("experiencia", "formacao", "competencias", "linguas", "resultados", "projectos",
          "certificados", "extras")
NEXT_Q_SCHEMA = {
    "type": "object",
    "properties": {
        "answer_ok": {"type": "boolean"},
        "clarify": {"type": "string"},
        "done": {"type": "boolean"},
        "topic": {"type": "string", "enum": list(TOPICS)},
        "question": {"type": "string"},
        "options": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer_ok", "clarify", "done", "topic", "question", "options"],
    "additionalProperties": False,
}


def next_question(facts, profile="student", asked=0, max_questions=8, last_question="", last_answer="",
                  job=""):
    """Smart mode: judge the last answer, then write the next CV question for
    this person. Returns {"answer_ok", "clarify", "done", "topic", "question"}:
    when the last answer doesn't answer its question, answer_ok is False and
    clarify says what is missing (the caller asks again and stores nothing)."""
    judge = (
        "Primeiro avalia a última resposta em relação à última pergunta. 'answer_ok': false só se "
        "ela não responde (sem sentido, fora do tema, uma pergunta de volta, ou falta o essencial, "
        "ex.: um emprego sem o nome da empresa nem a função); respostas curtas mas válidas e 'não "
        "tenho' são ok. Se false, 'clarify': máx. 25 palavras, simpático, diz o que falta e repete "
        "a pergunta de forma mais simples, com um exemplo; e 'done' false e 'question' vazia. "
        "Se ok, 'clarify' vazio e continua, contando com essa resposta. "
        if last_question else "Ainda não há resposta a avaliar: 'answer_ok' true, 'clarify' vazio. ")
    for_job = (
        f"A pessoa candidata-se a esta vaga: {job} Pergunta primeiro onde usou ou aprendeu os requisitos "
        "que confirmou, um de cada vez, obrigatórios primeiro, pedindo um exemplo concreto, sem deixar o "
        "básico (experiência, formação). Não perguntes pelos requisitos que disse não ter. Se a pessoa "
        "ainda não escolheu, pergunta pelos requisitos obrigatórios, e se não tiver um, passa ao seguinte. "
        if job else "")
    system = BASE_RULES + (
        " Estás a entrevistar a pessoa para escrever o CV dela, uma pergunta de cada vez. " + for_job
        + PROFILE_CV[_profile(profile)] +
        "Já tens o nome e o contacto. Cobre, por esta ordem de prioridade: experiência (empregos; "
        "para estudantes, estágios, projectos do curso e voluntariado), formação, competências, "
        "línguas; depois aprofunda o que tornaria o CV mais forte para a área dela: tarefas, "
        "resultados com números, projectos, certificados. Não voltes a perguntar o que ela já "
        "disse, a não ser para pedir detalhe. "
        "A pergunta: uma coisa só, máx. 30 palavras, simples, nomeia o emprego ou curso quando for "
        "sobre ele, e termina com um exemplo curto da área dela depois de 'Ex.:'. "
        "Nunca perguntes idade, estado civil, religião, documentos de identificação ou morada. "
        "'topic': o tema da pergunta. "
        "'options': 3 a 8 respostas curtas (máx. 30 caracteres) que a pessoa pode tocar, várias de uma "
        "vez, para responder: ferramentas, línguas, níveis, tarefas típicas, tipos de projecto, duração "
        "(ex.: 'Menos de 1 ano', '1 a 2 anos', 'Até hoje'; nunca anos soltos, que tocados juntos ficam "
        "ambíguos), cidades; sem '(a)' nas palavras; da área dela e da vaga. São escolhas que ela confirma, "
        "nunca factos sobre ela: nomes de empresas, escolas ou cursos só se ela já os disse. Vazio quando "
        "só ela pode escrever a resposta (ex.: o nome da empresa, um resultado com números) ou "
        "quando 'question' está vazia. "
        f"'done': true quando já houver o suficiente para um bom CV de uma página (já fizeste "
        f"{asked} de no máximo {max_questions} perguntas); nesse caso 'question' fica vazia. "
        + judge
    )
    user = f"O que a pessoa disse até agora:\n{facts or '(nada ainda)'}"
    if last_question:
        user += f"\n\nÚltima pergunta: {last_question}\nÚltima resposta: {last_answer}"
    out = _call(system, user, NEXT_Q_SCHEMA, max_tokens=400, kind="next_question")
    if not isinstance(out, dict):
        raise LLMError("bad next_question reply")
    topic = out.get("topic") if out.get("topic") in TOPICS else "extras"
    question = " ".join(str(out.get("question", "")).split())
    ok = out.get("answer_ok", True) is not False
    return {"answer_ok": ok, "clarify": " ".join(str(out.get("clarify", "")).split()),
            "done": ok and (bool(out.get("done")) or not question), "topic": topic, "question": question,
            "options": [" ".join(str(o).split())[:40] for o in out.get("options") or [] if str(o).strip()][:8]}


# ---------- Refining a finished CV ----------

REFINE_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["questions"],
    "additionalProperties": False,
}
MAX_REFINE_QUESTIONS = 3


def refine_questions(cv_text, profile="student"):
    """Up to 3 short questions about what would make this CV stronger and
    only the person can tell (results, tasks, tools, languages, projects)."""
    system = BASE_RULES + (
        " Lê o CV e faz no máximo 3 perguntas ao utilizador sobre o que o tornaria mais forte "
        "e só ele pode dizer: resultados com números, tarefas de um emprego ou estágio sem "
        "detalhes, ferramentas, línguas e nível, projectos, certificados. "
        + PROFILE_CV[_profile(profile)] +
        "Cada pergunta: máx. 20 palavras, concreta, nomeia o emprego ou curso quando for sobre "
        "ele, e termina com um exemplo curto depois de 'Ex.:'. Uma coisa por pergunta. "
        "Não perguntes o que o CV já mostra. Nunca perguntes idade, estado civil, religião, "
        "documentos de identificação ou morada. Se o CV já estiver completo, devolve lista vazia."
    )
    out = _call(system, f"CV:\n{cv_text}", REFINE_SCHEMA, max_tokens=600, kind="refine_questions")
    if not isinstance(out, dict):
        return []
    qs = [q.strip() for q in out.get("questions", []) if isinstance(q, str) and q.strip()]
    return qs[:MAX_REFINE_QUESTIONS]


# ---------- Job ad ----------

# How the tick list groups a vacancy's skills, in this order.
REQ_GROUPS = ("Formação", "Experiência", "Informática", "Línguas", "Competências", "Outros")

REQ_SCHEMA = {
    "type": "object",
    "properties": {
        "is_job_ad": {"type": "boolean"},
        "job_title": {"type": "string"},
        "extra_skills": {"type": "array", "items": {"type": "string"}},
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": ["required", "advantage"]},
                    "type": {"type": "string", "enum": ["skill", "condition"]},
                    "level": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "group": {"type": "string", "enum": list(REQ_GROUPS)},
                    "importance": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                },
                "required": ["text", "kind", "type", "level", "options", "group", "importance"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["is_job_ad", "job_title", "requirements", "extra_skills"],
    "additionalProperties": False,
}


def extract_requirements(job_ad):
    system = BASE_RULES + (
        " Extrai do anúncio de emprego os requisitos do candidato. Cada requisito curto "
        "(máx. 8 palavras), em português, um por linha do anúncio (não dividas uma linha "
        "em vários). No máximo 12. Ignora funções, benefícios, notas e instruções de candidatura, "
        "exceto uma preferência por residentes, que é uma condição. "
        "'kind': advantage se o anúncio diz vantagem, preferência, desejável ou similar; "
        "senão required. "
        "'type': skill para o que um CV pode mostrar (formação, experiência, competências, "
        "línguas, informática, comunicação, carta de condução); condition para o que um CV "
        "não mostra nem um curso resolve (ter computador ou telemóvel, disponibilidade de "
        "horário, viagens ou tipo de contrato, local de residência, idade, documentos). "
        "'level': o nível que o anúncio pede, em poucas palavras (ex.: 'avançado', 'fluente', "
        "'3 anos'), ou vazio se não diz. "
        "'options': para um requisito skill, 2 a 5 respostas curtas (máx. 20 caracteres cada), da "
        "menor para a maior, que a pessoa toca para dizer o que tem, adequadas a esse requisito: "
        "ferramenta ou técnica: Básico, Intermédio, Avançado; língua: Básico, Intermédio, Fluente, "
        "Nativo; experiência: Menos de 1 ano, 1 a 2 anos, 3 a 5 anos, Mais de 5 anos; carta de "
        "condução: as categorias (ex.: Categoria A, Categoria B, Categoria C); formação: Concluída, "
        "Em curso. Vazio quando marcar que tem já diz tudo, e para condições. "
        "'importance': 1 a 5, quanto o requisito pesa para fazer esta função e para quem selecciona "
        "os candidatos (5: essencial, o centro da função; 3: útil; 1: acessório ou genérico, como "
        "'pontualidade' ou 'boa apresentação'). "
        "'group': Formação (cursos, classes, graus, certificados), Experiência (anos ou áreas de "
        "trabalho), Informática (programas, sistemas, ferramentas digitais), Línguas, Competências "
        "(comunicação, liderança, técnicas da profissão), Outros (carta de condução, condições). "
        "'extra_skills': até 8 competências curtas (máx. 4 palavras) típicas desta função que o anúncio "
        "não pede, para a pessoa tocar se as tiver (ex.: para vendas: 'Atendimento ao cliente', "
        "'CRM', 'Apresentações'). "
        "'is_job_ad': false se o texto não for um anúncio de emprego, estágio ou bolsa (ex.: um CV, "
        "uma conversa, texto sem sentido); nesse caso 'requirements' vazio."
    )
    return _call(system, f"Anúncio:\n{job_ad}", REQ_SCHEMA, max_tokens=2000, kind="extract_requirements")


PROOF_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {"skill": {"type": "string"}, "question": {"type": "string"},
                       "example": {"type": "string"}},
        "required": ["skill", "question", "example"], "additionalProperties": False}}},
    "required": ["questions"],
    "additionalProperties": False,
}


def proof_questions(facts, skills, profile="student", job=""):
    """One short question per skill the person ticked: where they used or
    learnt it, tied to what they already told us, with an example in their
    context. One call for all of them."""
    system = BASE_RULES + (
        " A pessoa candidata-se a uma vaga e confirmou que tem estas competências. Para cada uma, "
        "escreve uma pergunta curta (máx. 18 palavras), no tratamento 'você', a pedir onde a usou ou "
        "aprendeu e um exemplo concreto, ligada ao que a pessoa já contou (curso, estágio, emprego). "
        "Em 'example', um exemplo curto de resposta (máx. 14 palavras) no contexto dela, sem números "
        "nem nomes que ela não disse. Uma entrada por competência, pela mesma ordem, com 'skill' "
        "igual ao nome dado. " + PROFILE_CV.get(profile, "")
        + (f"Vaga: {job}" if job else "")
    )
    user = f"Dados da pessoa:\n{_facts(facts)}\n\nCompetências:\n" + "\n".join(skills)
    out = _call(system, user, PROOF_SCHEMA, max_tokens=1200, kind="proof_questions")
    return [q for q in out.get("questions", []) if q.get("skill") and q.get("question")]


JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "status": {"type": "string", "enum": ["matched", "partial", "missing"]},
                    "reason": {"type": "string"},
                    "tip": {"type": "string"},
                    "course_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["requirement", "status", "reason", "tip", "course_ids"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


def judge_requirements(requirements, cv_text, catalogue):
    """For each requirement: matched / partial / missing, a short reason, a CV
    tip and course ids. Course ids are checked against the catalogue by the caller."""
    courses = "\n".join(f"{c['id']}: {c['title']} [{', '.join(c['skills'])}]" for c in catalogue)
    reqs = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(requirements))
    system = BASE_RULES + (
        " Compara cada requisito da vaga com o CV. "
        "matched = o CV mostra claramente o requisito (aceita sinónimos, equivalentes em inglês, "
        "formação superior à pedida e competências claramente superiores: um programador ou "
        "engenheiro de dados cumpre 'informática' e 'internet'; uma ferramenta concreta como "
        "Office só conta se aparecer ou for evidente). "
        "partial = o CV mostra algo relacionado mas mais fraco (nível, anos ou área diferente). "
        "Para comunicação, negociação, vendas ou organização, conta como partial uma experiência "
        "que as use (atendimento, vendas, apresentações, liderança de grupo, voluntariado). "
        "missing = o CV não mostra nada. Não assumas competências que o CV não menciona. "
        "'reason': máx. 10 palavras, em português, vazio se matched. "
        "'tip': se partial ou missing, máx. 14 palavras, em português, a dizer ao candidato "
        "como mostrar o requisito no CV caso o tenha, começando por 'Se' (ex.: 'Se já usou "
        "Excel, acrescente-o às competências.'). Nunca afirmes que o candidato o tem. "
        "Vazio se matched. "
        "'course_ids': só para partial/missing, só ids da lista de cursos, e só se o curso "
        "ensina mesmo esse requisito; senão lista vazia. Nunca inventes ids. "
        "Graus académicos e cartas de condução não se resolvem com cursos: lista vazia. "
        "Devolve os resultados pela mesma ordem dos requisitos."
    )
    user = f"Requisitos:\n{reqs}\n\nCV:\n{cv_text}\n\nCursos disponíveis:\n{courses}"
    return _call(system, user, JUDGE_SCHEMA, max_tokens=3000, kind="judge_requirements")["results"]


# ---------- Cover letter ----------

def cover_letter(cv_text, job_ad, profile="student"):
    system = BASE_RULES + (
        " Escreve uma carta de apresentação curta (máx. 180 palavras) para a vaga, "
        "baseada só no CV. " + PROFILE_LETTER[_profile(profile)] +
        "Sem cabeçalho de morada. Termina com o nome do candidato."
    )
    return _call(system, f"CV:\n{cv_text}\n\nVaga:\n{job_ad}", max_tokens=2000, kind="cover_letter")


# ---------- Mock interview ----------

Q_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["questions"],
    "additionalProperties": False,
}


IV_SCHEMA = {
    "type": "object",
    "properties": {"role": {"type": "string"}, "company": {"type": "string"},
                   "questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["role", "company", "questions"],
    "additionalProperties": False,
}


def interview_questions(context, profile="student"):
    """Questions for THIS interview: the role, the company, what the vacancy
    asks and what the CV says. Returns {"role", "company", "questions"}."""
    system = BASE_RULES + (
        " Vais treinar a pessoa para uma entrevista concreta, " f"{PROFILE_INTERVIEW[_profile(profile)]}. "
        "Cria 4 perguntas curtas (máx. 25 palavras cada), como as faria o recrutador desta vaga em "
        "Moçambique, por esta ordem: 1) porquê esta função e esta empresa (nomeia-as se souberes); "
        "2) sobre o requisito mais importante da vaga, pedindo um exemplo; 3) sobre uma experiência ou "
        "projecto concreto do CV dela, nomeando-o; 4) uma pergunta difícil típica desta função (ex.: um "
        "cliente difícil, um prazo falhado, uma fraqueza). Sem vaga, usa a função ou área dada e o CV. "
        "'role': a função (curta); 'company': a empresa, ou vazio se o contexto não a diz. "
        "Nunca inventes factos sobre a pessoa."
    )
    out = _call(system, f"Contexto:\n{context}", IV_SCHEMA, max_tokens=1000, kind="interview_questions")
    if not isinstance(out, dict):
        raise LLMError("bad interview_questions reply")
    return {"role": " ".join(str(out.get("role", "")).split())[:80],
            "company": " ".join(str(out.get("company", "")).split())[:80],
            "questions": [q for q in out.get("questions", []) if str(q).strip()][:4]}


def interview_feedback(question, answer, context=""):
    """Feedback on one answer, knowing the vacancy and the CV: what this
    recruiter wants to hear, and a better answer built only from facts the
    person gave."""
    system = BASE_RULES + (
        " Dá feedback, no tratamento 'você', sobre uma resposta de entrevista para a vaga do contexto, "
        "em no máximo 4 frases curtas: um ponto forte; o que este recrutador queria ouvir e faltou "
        "(ligado aos requisitos da vaga); e um exemplo de resposta melhor, usando só factos da resposta "
        "ou do CV (ex.: uma experiência ou um resultado que ela tem e não mencionou). Nunca inventes "
        "números, empresas ou experiências."
    )
    user = (f"Contexto:\n{context}\n\n" if context else "") + f"Pergunta: {question}\nResposta: {answer}"
    return _call(system, user, max_tokens=800, kind="interview_feedback")
