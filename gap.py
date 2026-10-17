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


def _keyword_report(requirements, cv_text, catalogue):
    report = []
    for req in requirements:
        status, reason = judge_by_keywords(req, cv_text)
        courses = courses_for(req, catalogue) if status != MATCHED else []
        report.append({"requirement": req, "status": status,
                       "reason": reason, "courses": courses})
    return report


def analyse(requirements, cv_text, catalogue, judge=None):
    """Build the gap report.

    judge(requirements, cv_text, catalogue) is the LLM judge (llm.judge_requirements).
    If it is missing, fails, or returns something unusable, the keyword judge is used.
    Courses are always restricted to ids that exist in the catalogue.
    """
    if judge is None:
        return _keyword_report(requirements, cv_text, catalogue)
    try:
        results = judge(requirements, cv_text, catalogue)
    except Exception:
        log.exception("LLM judge failed; using keyword judge")
        return _keyword_report(requirements, cv_text, catalogue)
    if len(results) != len(requirements):
        log.warning("LLM judge returned %d results for %d requirements; using keyword judge",
                    len(results), len(requirements))
        return _keyword_report(requirements, cv_text, catalogue)

    known_ids = {c["id"] for c in catalogue}
    report = []
    for req, res in zip(requirements, results):
        status = res.get("status")
        if status not in (MATCHED, PARTIAL, MISSING):
            status, reason = judge_by_keywords(req, cv_text)
        else:
            reason = (res.get("reason") or "").strip()
        courses = []
        if status != MATCHED:
            # Catalogue-only rule: drop any id the model made up.
            courses = [cid for cid in res.get("course_ids", []) if cid in known_ids]
            courses = courses[:MAX_COURSES_PER_GAP]
            if _needs_no_course(normalize(req)):
                courses = []
            if not courses:
                courses = courses_for(req, catalogue)
        report.append({"requirement": req, "status": status, "reason": reason,
                       "courses": list(dict.fromkeys(courses))})
    return report


ICON = {MATCHED: "✅", PARTIAL: "🟡", MISSING: "❌"}
COST = {"free": "grátis", "paid_aid": "pago, há apoio financeiro", "paid": "pago",
        "unknown": "preço a confirmar"}


MAX_COURSES_SHOWN = 5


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


def format_report(report, catalogue, job_title=""):
    by_id = {c["id"]: c for c in catalogue}
    n_ok = sum(r["status"] == MATCHED for r in report)
    lines = []
    if job_title:
        lines.append(f"*Vaga: {job_title}*")
    lines.append(f"Cumpre {n_ok} de {len(report)} requisitos.")
    for r in report:
        extra = f" ({r['reason']})" if r["reason"] and r["status"] == PARTIAL else ""
        lines.append(f"{ICON[r['status']]} {r['requirement']}{extra}")

    gaps = [r for r in report if r["status"] != MATCHED]
    shown, no_course = [], []
    for r in gaps:
        if r["courses"]:
            for cid in r["courses"]:
                if cid not in shown and cid in by_id:
                    shown.append(cid)
        else:
            no_course.append(r["requirement"])

    shown = _with_local(shown, gaps, by_id, catalogue)
    if shown:
        lines.append("\n*Cursos sugeridos*")
        for cid in shown:
            c = by_id[cid]
            lang = "PT" if c["language"] == "pt" else "EN"
            where = f", {c['where']}" if c.get("where") else ""
            check = " (link por confirmar)" if not c.get("verified", True) else ""
            lines.append(f"• {c['title']} — {c['provider']}, {COST.get(c['cost'], c['cost'])}, {lang}{where}\n"
                         f"  {c['url']}{check}")
    if no_course:
        lines.append("\nSem curso no nosso catálogo para: " + "; ".join(no_course) + ".")
    if not gaps:
        lines.append("\nO seu CV cobre todos os requisitos. Boa sorte!")
    return "\n".join(lines)
