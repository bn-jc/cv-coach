"""Anthropic API wrapper for CV Coach.

Every function returns plain Python data. All model calls go through `_call`,
so tests can replace that one function.

Rule for every prompt: never invent experience, dates, employers, schools or
certificates. If the user did not give it, leave it out.
"""
import json
import os
import re

import anthropic

from gap import normalize
from textmatch import allowed_typos, norm, osa

MODEL = os.getenv("CV_COACH_MODEL", "claude-opus-5-5")

_client = None

BASE_RULES = (
    "És o CV Coach, um assistente que ajuda jovens em Moçambique a procurar emprego. "
    "Escreve em português de Moçambique, claro e simples. "
    "REGRA ABSOLUTA: nunca inventes experiência, datas, empregadores, escolas, "
    "cursos, certificados ou números. Usa só o que o utilizador escreveu. "
    "Se faltar informação, omite-a em vez de a inventar."
)


class LLMError(Exception):
    pass


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _call(system, user, schema=None, max_tokens=4000):
    """One model call. Returns parsed JSON if `schema` is given, else text."""
    output_config = {"effort": "low"}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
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
        raise LLMError(str(e)) from e
    if resp.stop_reason == "refusal":
        raise LLMError("refusal")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not schema:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError("invalid JSON from model") from e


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
        "skills": {"type": "array", "items": {"type": "string"}},
        "languages": {"type": "array", "items": {"type": "string"}},
        "extras": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "contact", "summary", "experience", "education",
                 "skills", "languages", "extras"],
    "additionalProperties": False,
}


def _numbers(text):
    return set(re.findall(r"\d+", text))


def ground_cv(cv, source):
    """Remove what the model may have invented: employers or schools the user
    never mentioned, and dates or numbers that are not in the user's text."""
    src_norm = normalize(source)
    src_words = set(norm(source).split())  # doubled letters collapsed: "bcii" -> "bci"
    src_nums = _numbers(source)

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
        return not words or any(seen(w) for w in words)

    def clean(line):
        return line if _numbers(line) <= src_nums else ""

    for key in ("experience", "education"):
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
    for key in ("skills", "languages", "extras"):
        cv[key] = [x for x in cv.get(key, []) if clean(x)]
    return cv


def _facts(answers):
    return "\n".join(f"{k}: {v}" for k, v in answers.items())


def draft_cv(answers):
    """answers: dict of question key -> user's text. Returns a CV dict."""
    facts = _facts(answers)
    system = BASE_RULES + (
        " Cria um CV de uma página, adequado a sistemas ATS: frases curtas, "
        "verbos de ação, sem tabelas. 'summary' tem no máximo 2 frases. "
        "Em 'dates' usa só datas dadas pelo utilizador; se não houver, deixa vazio. "
        "Se o utilizador não tem experiência, 'experience' fica vazio."
    )
    return ground_cv(_call(system, f"Dados do utilizador:\n{facts}", CV_SCHEMA), facts)


def revise_cv(cv, instruction, answers, earlier_edits=()):
    """Apply a user's edit request ('mais curto', 'mais formal', ...)."""
    facts = _facts(answers)
    if earlier_edits:
        facts += "\nPedidos anteriores do utilizador: " + " | ".join(earlier_edits)
    system = BASE_RULES + (
        " Revê o CV segundo o pedido do utilizador. Mantém os factos; "
        "podes reescrever, encurtar ou reorganizar, mas não acrescentes factos "
        "que não estejam nos dados originais. Se o pedido trouxer factos novos "
        "escritos pelo utilizador, podes usá-los."
    )
    user = (f"Dados originais:\n{facts}\n\nCV atual (JSON):\n"
            f"{json.dumps(cv, ensure_ascii=False)}\n\nPedido: {instruction}")
    return ground_cv(_call(system, user, CV_SCHEMA), facts + "\n" + instruction)


# ---------- Job ad ----------

REQ_SCHEMA = {
    "type": "object",
    "properties": {
        "job_title": {"type": "string"},
        "requirements": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["job_title", "requirements"],
    "additionalProperties": False,
}


def extract_requirements(job_ad):
    system = BASE_RULES + (
        " Extrai do anúncio de emprego os requisitos (competências, formação, "
        "experiência, línguas, carta de condução, etc.). Cada requisito curto "
        "(máx. 8 palavras), em português. No máximo 12 requisitos."
    )
    return _call(system, f"Anúncio:\n{job_ad}", REQ_SCHEMA, max_tokens=2000)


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
                    "course_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["requirement", "status", "reason", "course_ids"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


def judge_requirements(requirements, cv_text, catalogue):
    """For each requirement: matched / partial / missing, a short reason and
    course ids. Course ids are checked against the catalogue by the caller."""
    courses = "\n".join(f"{c['id']}: {c['title']} [{', '.join(c['skills'])}]" for c in catalogue)
    reqs = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(requirements))
    system = BASE_RULES + (
        " Compara cada requisito da vaga com o CV. "
        "matched = o CV mostra claramente o requisito (aceita sinónimos e equivalentes em inglês). "
        "partial = o CV mostra algo relacionado mas mais fraco (nível, anos ou área diferente). "
        "missing = o CV não mostra nada. Não assumas competências que o CV não menciona. "
        "'reason': máx. 10 palavras, em português, vazio se matched. "
        "'course_ids': só para partial/missing, só ids da lista de cursos, e só se o curso "
        "ensina mesmo esse requisito; senão lista vazia. Nunca inventes ids. "
        "Graus académicos e cartas de condução não se resolvem com cursos: lista vazia. "
        "Devolve os resultados pela mesma ordem dos requisitos."
    )
    user = f"Requisitos:\n{reqs}\n\nCV:\n{cv_text}\n\nCursos disponíveis:\n{courses}"
    return _call(system, user, JUDGE_SCHEMA, max_tokens=3000)["results"]


# ---------- Cover letter ----------

def cover_letter(cv_text, job_ad):
    system = BASE_RULES + (
        " Escreve uma carta de apresentação curta (máx. 180 palavras) para a vaga, "
        "baseada só no CV. Sem cabeçalho de morada. Termina com o nome do candidato."
    )
    return _call(system, f"CV:\n{cv_text}\n\nVaga:\n{job_ad}", max_tokens=2000)


# ---------- Mock interview ----------

Q_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
    "required": ["questions"],
    "additionalProperties": False,
}


def interview_questions(context):
    system = BASE_RULES + (
        " Cria 3 perguntas de entrevista de emprego, curtas, típicas em Moçambique, "
        "adequadas ao contexto dado."
    )
    out = _call(system, f"Contexto:\n{context}", Q_SCHEMA, max_tokens=1000)
    return out["questions"][:3]


def interview_feedback(question, answer):
    system = BASE_RULES + (
        " Dá feedback a uma resposta de entrevista em no máximo 3 frases: "
        "um ponto forte, uma melhoria e um exemplo de frase melhor."
    )
    return _call(system, f"Pergunta: {question}\nResposta: {answer}", max_tokens=800)
