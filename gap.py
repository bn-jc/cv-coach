"""Compare job requirements with a CV and suggest courses.

Courses come ONLY from courses.json. If no course in the catalogue fits a gap,
the report says so instead of suggesting something else.
"""
import json
import logging
import re
from pathlib import Path

from textmatch import normalize, same_word  # noqa: F401 (normalize is used by llm.py too)

log = logging.getLogger("cv_coach.gap")

COURSES_PATH = Path(__file__).with_name("courses.json")

MATCHED, PARTIAL, MISSING = "matched", "partial", "missing"

# Words that carry no skill meaning in job ads (accents already stripped).
STOPWORDS = set("""
a o as os um uma uns umas de do da dos das em no na nos nas e ou com sem para por
pelo pela ao aos se que como mais menos muito boa bom bons boas otimo otima
minimo minima minimos anos ano experiencia experiencias conhecimento conhecimentos
capacidade capacidades nivel dominio pratica preferencialmente desejavel obrigatorio
area areas trabalho trabalhar habilidade habilidades competencia competencias
the and or of in on with for to at least years year experience knowledge skills
skill good ability level working preferred required plus
""".split())



def keywords(text):
    """(normalized, original) pairs for the meaningful words of `text`."""
    out = []
    for orig in re.findall(r"[\w+#]+", text):
        norm = normalize(orig)
        if norm and norm not in STOPWORDS and len(norm) > 1:
            out.append((norm, orig))
    return out


def _has_phrase(haystack_norm, phrase_norm):
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase_norm)}(?![a-z0-9])", haystack_norm) is not None


def load_courses(path=COURSES_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _in_text(word_norm, text_norm, text_words):
    """The word is in the text, exactly or misspelled ('lisensiatura')."""
    return _has_phrase(text_norm, word_norm) or any(same_word(word_norm, w) for w in text_words)


def judge_by_keywords(requirement, cv_text):
    """Rule-based judge: share of the requirement's keywords found in the CV.
    Misspelled words count ('Lisensiatura' in the CV matches 'Licenciatura')."""
    cv_norm = normalize(cv_text)
    cv_words = set(cv_norm.split())
    words = keywords(requirement)
    if not words:
        return MISSING, ""
    missing = [orig for norm, orig in words if not _in_text(norm, cv_norm, cv_words)]
    if not missing:
        return MATCHED, ""
    if len(missing) < len(words):
        return PARTIAL, "falta: " + ", ".join(missing)
    return MISSING, ""


MAX_COURSES_PER_GAP = 2


def _preference(course):
    """Free first, then Portuguese, then local providers."""
    return (course["cost"] != "free", course["language"] != "pt", not course.get("local"))


# Requirements a short course cannot fill (degrees, licences).
NO_COURSE_WORDS = {"licenciatura", "licenciado", "licenciada", "bacharelato", "bacharel",
                   "mestrado", "doutoramento", "grau", "carta", "degree", "bachelor", "master"}


def _needs_no_course(req_norm):
    """A degree or licence, even misspelled ('lisenciatura')."""
    return any(same_word(n, w) for w in req_norm.split() for n in NO_COURSE_WORDS)


def courses_for(requirement, catalogue, limit=MAX_COURSES_PER_GAP):
    """Courses whose skill tags appear in the requirement text, best first.
    Among equally preferred courses, the one with the longest matching tag wins
    ("Excel avançado" picks an advanced Excel course over a basic one)."""
    req_norm = normalize(requirement)
    if _needs_no_course(req_norm):
        return []
    hits = []
    for c in catalogue:
        matched = [len(t) for t in map(normalize, c["skills"]) if _has_phrase(req_norm, t)]
        if matched:
            hits.append((_preference(c), -max(matched), c["id"]))
    hits.sort(key=lambda h: h[:2])
    return [cid for _, _, cid in hits[:limit]]


REQUIRED, ADVANTAGE = "required", "advantage"
SKILL, CONDITION = "skill", "condition"


def importance(req):
    """1 to 5, from the ad reading (5: the centre of the job); 3 when unknown."""
    try:
        w = int(req.get("importance") or 3) if isinstance(req, dict) else 3
    except (TypeError, ValueError):
        w = 3
    return min(max(w, 1), 5)


def importance_label(weight, kind=REQUIRED):
    """What the client sees: essencial (5), importante (3-4), útil (1-2).
    An advantage is never essential, whatever the weight."""
    if kind == ADVANTAGE:
        return "vantagem"
    return "essencial" if weight >= 5 else "importante" if weight >= 3 else "útil"


def _as_item(req):
    """A requirement from the LLM ({text, kind, type, importance}) or a plain
    string (older callers, tests): plain strings are required skills."""
    if isinstance(req, dict):
        kind = req.get("kind") if req.get("kind") in (REQUIRED, ADVANTAGE) else REQUIRED
        rtype = req.get("type") if req.get("type") in (SKILL, CONDITION) else SKILL
        return {"requirement": str(req.get("text", "")).strip(), "kind": kind, "type": rtype,
                "importance": importance(req)}
    return {"requirement": str(req).strip(), "kind": REQUIRED, "type": SKILL, "importance": 3}


def score(rows):
    """Compatibility, 0-100: each skill requirement counts by its importance
    (advantages at half); met = 1, in part = 0.5. rows: {importance, kind,
    status}. None when there is nothing to score."""
    total = got = 0.0
    for r in rows:
        if r.get("type", SKILL) != SKILL:
            continue
        w = r.get("importance", 3) * (0.5 if r.get("kind") == ADVANTAGE else 1)
        total += w
        got += w * {MATCHED: 1, PARTIAL: 0.5}.get(r.get("status"), 0)
    return round(100 * got / total) if total else None


def _keyword_result(req, cv_text, catalogue):
    status, reason = judge_by_keywords(req, cv_text)
    courses = courses_for(req, catalogue) if status != MATCHED else []
    return {"status": status, "reason": reason, "tip": "", "courses": courses}


def _judged(skills, cv_text, catalogue, judge):
    """Judge results for the skill requirements, or None to use keywords."""
    if judge is None or not skills:
        return None
    try:
        results = judge(skills, cv_text, catalogue)
    except Exception:
        log.exception("LLM judge failed; using keyword judge")
        return None
    if len(results) != len(skills):
        log.warning("LLM judge returned %d results for %d requirements; using keyword judge",
                    len(results), len(skills))
        return None
    return results


def _from_judge(req, res, cv_text, catalogue, known_ids):
    status = res.get("status")
    if status not in (MATCHED, PARTIAL, MISSING):
        return _keyword_result(req, cv_text, catalogue)
    if status == MATCHED:
        return {"status": MATCHED, "reason": "", "tip": "", "courses": []}
    # Catalogue-only rule: drop any id the model made up.
    courses = [cid for cid in res.get("course_ids", []) if cid in known_ids][:MAX_COURSES_PER_GAP]
    if _needs_no_course(normalize(req)):
        courses = []
    if not courses:
        courses = courses_for(req, catalogue)
    return {"status": status, "reason": (res.get("reason") or "").strip(),
            "tip": (res.get("tip") or "").strip(), "courses": list(dict.fromkeys(courses))}


def analyse(requirements, cv_text, catalogue, judge=None):
    """Build the gap report.

    Requirements are {text, kind, type} dicts from llm.extract_requirements or
    plain strings. Conditions (owning a laptop, contract type, where one lives)
    are not judged: a CV can't show them and no course fills them.
    judge(requirements, cv_text, catalogue) is the LLM judge (llm.judge_requirements);
    if it is missing, fails, or returns something unusable, the keyword judge is used.
    Courses are always restricted to ids that exist in the catalogue.
    """
    items = [i for i in map(_as_item, requirements) if i["requirement"]]
    skills = [i["requirement"] for i in items if i["type"] == SKILL]
    results = _judged(skills, cv_text, catalogue, judge)
    known_ids = {c["id"] for c in catalogue}
    report, n = [], 0
    for item in items:
        if item["type"] == CONDITION:
            report.append({**item, "status": CONDITION, "reason": "", "tip": "", "courses": []})
            continue
        req = item["requirement"]
        if results is None:
            out = _keyword_result(req, cv_text, catalogue)
        else:
            out = _from_judge(req, results[n], cv_text, catalogue, known_ids)
        n += 1
        report.append({**item, **out})
    return report


ICON = {MATCHED: "✅", PARTIAL: "🟡", MISSING: "❌"}
COST = {"free": "grátis", "paid_aid": "pago, há apoio financeiro", "paid": "pago",
        "unknown": "preço a confirmar"}


MAX_COURSES_SHOWN = 3


def _local_course_for(gaps, catalogue):
    """The best Mozambican course for any of the gaps, checked links first."""
    local = [c for c in catalogue if c.get("local")]
    for pool in ([c for c in local if c.get("verified")], [c for c in local if not c.get("verified")]):
        for r in gaps:
            hit = courses_for(r["requirement"], pool, limit=1)
            if hit:
                return hit[0]
    return None


def _with_local(shown, gaps, by_id, catalogue):
    """Keep at most MAX_COURSES_SHOWN courses, at least one of them local when
    any local course fits a gap."""
    top = shown[:MAX_COURSES_SHOWN]
    if any(by_id[cid].get("local") for cid in top):
        return top
    pick = next((cid for cid in shown if by_id[cid].get("local")), None) or _local_course_for(gaps, catalogue)
    if not pick:
        return top
    return (top[:MAX_COURSES_SHOWN - 1] if len(top) == MAX_COURSES_SHOWN else top) + [pick]


def _courses_in_order(gaps, by_id):
    """Each gap's best course first, then the second choices: with only a few
    slots, more gaps get a course."""
    shown = []
    for rank in range(MAX_COURSES_PER_GAP):
        for r in gaps:
            if rank < len(r["courses"]):
                cid = r["courses"][rank]
                if cid in by_id and cid not in shown:
                    shown.append(cid)
    return shown


def _line(r):
    reason = f": {r['reason']}" if r["reason"] and r["status"] == PARTIAL else ""
    tag = f" · {importance_label(r.get('importance', 3))}" if r.get("kind", REQUIRED) == REQUIRED else ""
    line = f"{ICON[r['status']]} {r['requirement']}{tag}{reason}"
    if r.get("tip") and r["status"] != MATCHED:
        line += f"\n   → {r['tip']}"
    return line


def format_report(report, catalogue, job_title=""):
    by_id = {c["id"]: c for c in catalogue}
    skills = [r for r in report if r.get("type", SKILL) == SKILL]
    required = [r for r in skills if r.get("kind", REQUIRED) == REQUIRED]
    extras = [r for r in skills if r.get("kind") == ADVANTAGE]
    conditions = [r for r in report if r.get("type") == CONDITION]

    lines = []
    if job_title:
        lines.append(f"*Vaga: {job_title}*")
    pct = score(skills)
    if pct is not None:
        lines.append(f"*Compatibilidade: {pct}%* (o essencial pesa mais)")
    required.sort(key=lambda r: -r.get("importance", 3))          # essential first
    if required:
        n_ok = sum(r["status"] == MATCHED for r in required)
        n_part = sum(r["status"] == PARTIAL for r in required)
        part = f" ({n_part} em parte)" if n_part else ""
        lines.append(f"Cumpre {n_ok} de {len(required)} requisitos obrigatórios{part}.")
        lines += [_line(r) for r in required]
    if extras:
        lines.append("\n*Vantagens (não obrigatórias)*")
        lines += [_line(r) for r in extras]
    if conditions:
        lines.append("\n*Confirme se cumpre (o CV não precisa de mostrar)*")
        lines += [f"• {r['requirement']}" for r in conditions]

    required_gaps = [r for r in required if r["status"] != MATCHED]
    gaps = required_gaps + [r for r in extras if r["status"] != MATCHED]
    shown = _with_local(_courses_in_order(gaps, by_id), gaps, by_id, catalogue)
    if shown:
        lines.append("\n*Cursos sugeridos*")
        for cid in shown:
            c = by_id[cid]
            lang = "PT" if c["language"] == "pt" else "EN"
            where = f", {c['where']}" if c.get("where") else ""
            check = " (link por confirmar)" if not c.get("verified", True) else ""
            lines.append(f"• {c['title']} — {c['provider']}, {COST.get(c['cost'], c['cost'])}, {lang}{where}\n"
                         f"  {c['url']}{check}")
    no_course = [r["requirement"] for r in required_gaps if not r["courses"] and not r.get("tip")]
    if no_course:
        lines.append("\nSem curso no nosso catálogo para: " + "; ".join(no_course) + ".")
    if required and not required_gaps:
        lines.append("\nO seu CV cobre todos os requisitos obrigatórios. Candidate-se!")
    elif any(r.get("tip") for r in gaps):
        lines.append("\nSe tem o que falta, acrescente-o ao CV antes de se candidatar.")
    return "\n".join(lines)
