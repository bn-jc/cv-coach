"""Check a running Lena site end to end, with the real AI.

    python scripts/live_check.py https://lena.vitana.rsvp
    STATS_TOKEN=... python scripts/live_check.py https://lena.vitana.rsvp   # also reports the cost

Plays one student (a made-up "Ana Machava") through the website chat:
CV questions, draft, "mais curto", layout, Word file (the default), PDF, job comparison, cover
letter, interview practice, and finally "apagar os meus dados". Every reply
is checked: no errors, no slow answers, Portuguese, no details the student
never gave (numbers, e-mail), a one-page PDF, a Word file, course links only from
courses.json. It prints PASS / WARN / FAIL per check and exits with 1 if
anything failed. If payments are on (PAY_MPESA / PAY_EMOLA), it sends a
made-up transaction code and marks it as a test payment with STATS_TOKEN:
test payments unlock the files but never count as revenue.

One run makes about 10 AI calls: roughly US$0.10-0.20. It respects the
website's rate limit, so it takes a few minutes. The test student deletes
their data at the end.
"""
import argparse
import json
import os
import re
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ANSWERS = [
    "Ana Machava",
    "84 123 4567, Maputo",
    "Lisensiatura em Contabelidade, UEM, 2019-2023",   # misspelled on purpose
    "Estagio de auditoria na KPMG Mocambique em 2023, revi contas de clientes",
    "Excel, Primavera",
    "Portugues e ingles",
]
JOB_AD = ("Contabilista Júnior — Maputo. Requisitos: Licenciatura em Contabilidade; "
          "Excel avançado; Primavera; inglês; conhecimentos de SQL; Higiene e Segurança no Trabalho.")
INTERVIEW_ANSWER = ("Sou contabilista formada pela UEM. Fiz estágio na KPMG, onde revi contas "
                    "de clientes e usei Excel todos os dias.")
FACTS = ANSWERS + [JOB_AD, INTERVIEW_ANSWER]

ERROR_TEXT = "houve um erro"
SLOW_WARN, SLOW_FAIL = 30, 90          # seconds per reply
MIN_GAP = 3.2                          # seconds between messages: stays under 20 per minute

PT_WORDS = {"de", "da", "do", "em", "com", "para", "que", "e", "na", "no", "os", "as", "uma", "um"}
EN_WORDS = {"the", "and", "with", "for", "of", "in", "experience", "skills", "your", "you", "my"}


class Report:
    def __init__(self, out=print):
        self.rows, self.out = [], out

    def add(self, status, check, detail=""):
        self.rows.append((status, check, detail))
        self.out(f"{status:4}  {check}" + (f" — {detail}" if detail else ""))

    def ok(self, cond, check, detail="", warn=False):
        self.add("PASS" if cond else ("WARN" if warn else "FAIL"), check, "" if cond else detail)
        return cond

    @property
    def failed(self):
        return [r for r in self.rows if r[0] == "FAIL"]


ALLOWED_NUMBERS = {"258"}              # Mozambique's country code, if the AI adds it


def numbers(text):
    return set(re.findall(r"\d+", text))


def invented_numbers(reply):
    """Numbers in Lena's reply that the student never typed (dates, phone, years)."""
    given = set().union(*(numbers(f) for f in FACTS)) | ALLOWED_NUMBERS
    return sorted(n for n in numbers(reply) if n not in given and len(n) >= 2)


def looks_portuguese(text):
    words = re.findall(r"[a-zà-ú]+", text.lower())
    pt = sum(w in PT_WORDS for w in words)
    en = sum(w in EN_WORDS for w in words)
    return pt >= 3 and en <= pt // 4


def course_urls():
    return {c["url"] for c in json.loads((ROOT / "courses.json").read_text(encoding="utf-8"))}


def local_course_urls():
    return {c["url"] for c in json.loads((ROOT / "courses.json").read_text(encoding="utf-8")) if c.get("local")}


class Chat:
    """A browser talking to /api/message: keeps the cookie, paces messages."""

    def __init__(self, client, origin, report, min_gap=MIN_GAP):
        self.client, self.origin, self.report, self.min_gap = client, origin, report, min_gap
        self.last = 0.0

    def say(self, text, label):
        wait = self.min_gap - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(2):
            start = time.monotonic()
            r = self.client.post("/api/message", json={"text": text},
                                 headers={"Origin": self.origin})
            took = time.monotonic() - start
            self.last = time.monotonic()
            if r.status_code == 429 and attempt == 0:
                time.sleep(61)
                continue
            break
        if not self.report.ok(r.status_code == 200, f"{label}: answered", f"HTTP {r.status_code}"):
            return []
        replies = r.json()["replies"]
        bodies = " ".join(x.get("body", "") for x in replies)
        self.report.ok(ERROR_TEXT not in bodies and not any(x.get("retry") for x in replies),
                       f"{label}: no error message", bodies[:120])
        if took > SLOW_FAIL:
            self.report.add("FAIL", f"{label}: speed", f"{took:.0f}s")
        else:
            self.report.ok(took <= SLOW_WARN, f"{label}: speed", f"{took:.0f}s (slow)", warn=True)
        return replies


def text_of(replies):
    return "\n".join(x.get("body", "") for x in replies if x["type"] == "text")


def page_count(pdf):
    """Pages in a PDF. WeasyPrint packs its objects into compressed object
    streams, so look inside those too."""
    parts = [pdf]
    for m in re.finditer(rb"stream\r?\n", pdf):
        end = pdf.find(b"endstream", m.end())
        try:
            parts.append(zlib.decompress(pdf[m.end():end]))
        except zlib.error:
            pass                       # not a Flate stream (fonts, images): skip
    return sum(len(re.findall(rb"/Type\s*/Page(?![s\w])", p)) for p in parts)


def run(client, base, stats_token="", out=print, min_gap=MIN_GAP):
    """Run every check against `client` (an httpx.Client or FastAPI TestClient
    whose base URL is `base`). Returns the Report."""
    rep = Report(out)
    base = base.rstrip("/")
    chat = Chat(client, base, rep, min_gap)

    # --- the site is up ---
    r = client.get("/health")
    rep.ok(r.status_code == 200 and r.json() == {"ok": True}, "health", f"HTTP {r.status_code}")
    page = client.get("/").text
    rep.ok("<title>" in page and "__" not in re.sub(r"<script.*?</script>", "", page, flags=re.S),
           "page renders", "placeholder left in the page")
    rep.ok(f'content="{base}/"' in page, "link preview points at this address",
           "og:url differs: is uvicorn behind the proxy with --proxy-headers?", warn=True)
    rep.ok('href="/chat"' in page, "landing page links to the chat", "no link to /chat on /")
    chat_page = client.get("/chat").text
    rep.ok("__" not in re.sub(r"<script.*?</script>", "", chat_page, flags=re.S), "chat page renders",
           "placeholder left in /chat")
    stats_before = _stats(client, stats_token)

    # --- create a CV ---
    menu = chat.say("oi", "greeting")
    rep.ok(any(x.get("buttons") for x in menu), "menu has buttons")
    chat.say("2", "start CV (no vacancy)")
    chat.say("estudante", "profile: student")
    # The fixed questions ("3/6 ...") or, with payments off, the AI interview:
    # answer whatever Lena asks from ANSWERS, skip follow-ups that would need
    # new facts, and stop at the draft.
    draft, reply, fixed, used = "", "", 0, set()
    topics = [(("curso", "estud", "forma", "universidade", "escola"), 2),
              (("estágio", "estagio", "experiência", "experiencia", "trabalh", "emprego"), 3),
              (("sabe fazer", "competência", "competencia", "ferrament", "programa", "usa"), 4),
              (("língua", "lingua", "fala"), 5)]
    reply = text_of(chat.say(ANSWERS[0], "CV question: name"))
    for turn in range(14):
        if "Ana Machava" in reply and "está bom" in reply:
            draft = reply
            break
        low = reply.lower()
        if "fez alguma destas?" in low:
            # After the experience answer: typical tasks to confirm. Pick the first.
            rep.ok(re.search(r"\n1 \S.*\n2 \S", reply) is not None or "toque nas que fez" in low,
                   "tasks offered to confirm")
            answer, label = "1", "confirm a suggested task"
        elif "um resultado concreto" in low or "teve outro emprego" in low:
            answer, label = ("saltar" if "resultado" in low else "não"), "skip a follow-up"
        elif re.search(r"\b\d/6\b", reply):
            fixed = int(re.search(r"\b(\d)/6\b", reply)[1])
            answer, label = ANSWERS[fixed - 1], f"CV question {fixed}/6"
        elif "contacto" in low:
            answer, label = ANSWERS[1], "CV question: contact"
        else:                                                  # an AI-written question
            pick = next((i for words, i in topics if i not in used and any(w in low for w in words)), None)
            if pick is None:
                pick = next((i for i in (2, 3, 4, 5) if i not in used), None)
            answer, label = (ANSWERS[pick], f"AI question {turn}") if pick else ("já chega", "enough")
            if pick:
                used.add(pick)
        reply = text_of(chat.say(answer, label))
    rep.ok(bool(draft), "the interview reached a draft", "no draft after 14 answers")
    rep.ok("Ana Machava" in draft, "draft has the name")
    for fact in ("UEM", "KPMG", "Excel", "Primavera"):
        rep.ok(fact.lower() in draft.lower(), f"draft keeps '{fact}'")
    rep.ok("Licenciatura" in draft and "Lisensiatura" not in draft, "draft fixes the spelling",
           "'Lisensiatura' not corrected", warn=True)
    rep.ok(not re.search(r"[\w.]+@[\w.]+", draft), "draft has no invented e-mail", "e-mail never given")
    bad = invented_numbers(draft)
    rep.ok(not bad, "draft has no invented numbers or dates", ", ".join(bad))
    rep.ok(looks_portuguese(draft), "draft is in Portuguese")

    shorter = text_of(chat.say("mais curto", "edit 'mais curto'"))
    cv_part = shorter.split("Responda *OK*")[0]
    rep.ok(len(cv_part) <= len(draft.split("Responda *OK*")[0]), "edit made it shorter",
           "not shorter", warn=True)

    accepted = chat.say("ok", "accept draft")
    if "referência" in text_of(accepted):
        # Payments are on: pay as a test (unlocks without counting as revenue).
        if not _pay_as_test(client, chat, rep, text_of(accepted), stats_token):
            return rep
        chat.say("word", "ask for Word after paying")
    # Word is the default after choosing a layout; the PDF comes on request.
    done = chat.say("moderno", "choose layout")
    docs = [x for x in done if x["type"] == "document"]
    if rep.ok(bool(docs) and docs[0]["filename"].endswith(".docx"), "Word file sent by default"):
        r = client.get(docs[0]["url"])
        data = r.content
        rep.ok(r.status_code == 200 and data[:2] == b"PK" and b"word/document.xml" in data,
               "Word file downloads", f"HTTP {r.status_code}")
        rep.ok(len(data) < 200_000, "Word file is small for mobile data", f"{len(data) // 1000} KB", warn=True)

    replies = chat.say("pdf", "ask for PDF")
    docs = [x for x in replies if x["type"] == "document"]
    if rep.ok(bool(docs) and docs[0]["filename"].endswith(".pdf"), "PDF link sent"):
        r = client.get(docs[0]["url"])
        pdf = r.content
        rep.ok(r.status_code == 200 and pdf[:5] == b"%PDF-", "PDF downloads", f"HTTP {r.status_code}")
        pages = page_count(pdf)
        rep.ok(pages == 1, "PDF is one page", f"{pages} pages")
        rep.ok(len(pdf) < 500_000, "PDF is small for mobile data", f"{len(pdf) // 1000} KB", warn=True)

    # --- compare with a job ---
    chat.say("menu", "back to menu")
    chat.say("1", "start comparison")
    report = text_of(chat.say(JOB_AD, "gap report"))
    rep.ok(re.search(r"Cumpre \d+ de \d+", report) is not None, "report counts requirements")
    urls = set(re.findall(r"https?://\S+", report))
    rep.ok(urls <= course_urls(), "course links all come from courses.json",
           ", ".join(sorted(urls - course_urls())))
    rep.ok(bool(urls & local_course_urls()), "report includes a Mozambican course", warn=True)

    # --- cover letter ---
    chat.say("menu", "back to menu")
    chat.say("3", "start letter")
    letter = text_of(chat.say("mesma", "cover letter"))
    rep.ok("Ana" in letter, "letter is signed with the name")
    rep.ok(looks_portuguese(letter), "letter is in Portuguese")
    rep.ok(300 <= len(letter) <= 3500, "letter length", f"{len(letter)} characters", warn=True)
    bad = invented_numbers(letter)
    rep.ok(not bad, "letter has no invented numbers", ", ".join(bad) + " (a date is fine)", warn=True)

    # --- interview practice ---
    chat.say("menu", "back to menu")
    chat.say("4", "choose the interview")
    first = text_of(chat.say("mesma", "start interview for the same vacancy"))
    rep.ok("Pergunta 1/" in first, "interview asks question 1")
    feedback = text_of(chat.say(INTERVIEW_ANSWER, "interview feedback"))
    rep.ok("Pergunta 2/" in feedback, "interview gives feedback and question 2")
    rep.ok(looks_portuguese(feedback), "feedback is in Portuguese")
    chat.say("menu", "stop interview")

    # --- delete the test student ---
    chat.say("apagar os meus dados", "ask to delete")
    gone = text_of(chat.say("sim", "confirm delete"))
    rep.ok("apagados" in gone, "data deleted")
    chat.say("oi", "new start after delete")
    after = text_of(chat.say("3", "letter after delete"))
    rep.ok("Primeiro preciso do seu CV" in after, "nothing left after delete")

    # --- cost of this run ---
    stats_after = _stats(client, stats_token)
    if stats_before and stats_after:
        calls = stats_after["calls"] - stats_before["calls"]
        cost = stats_after["estimated_cost_usd"] - stats_before["estimated_cost_usd"]
        errors = stats_after["errors"] - stats_before["errors"]
        rep.add("INFO", "AI usage for this run", f"{calls} calls, US${cost:.3f}, {errors} errors")
        rep.ok(errors == 0, "no AI errors recorded")
    elif stats_token:
        rep.add("WARN", "stats", "could not read /stats with that token")
    return rep


def _pay_as_test(client, chat, rep, wall, token):
    """Send a made-up transaction code, then mark the payment 'test' as the
    owner, so the run can continue. Test payments are not revenue."""
    m = re.search(r"LENA-[A-Z0-9]{5}", wall)
    rep.ok(m is not None and "MT" in wall, "payment request shows price and reference")
    if not m:
        return False
    if not token:
        rep.add("FAIL", "payments are on", "pass STATS_TOKEN so the check can unlock its test payment")
        return False
    chat.say("TESTE12345", "send transaction code")
    r = client.post(f"/api/payments/{m.group(0)}", json={"action": "test"},
                    headers={"Authorization": f"Bearer {token}"})
    return rep.ok(r.status_code == 200, "test payment unlocked by the owner", f"HTTP {r.status_code}")


def _stats(client, token):
    if not token:
        return None
    r = client.get("/stats", headers={"Authorization": f"Bearer {token}"})
    return r.json()["llm"] if r.status_code == 200 else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("base_url", help="e.g. https://lena.vitana.rsvp")
    ap.add_argument("--stats-token", default=os.getenv("STATS_TOKEN", ""),
                    help="to report the cost of the run (or set STATS_TOKEN)")
    args = ap.parse_args()

    import httpx
    started = time.monotonic()
    with httpx.Client(base_url=args.base_url, timeout=SLOW_FAIL + 30, follow_redirects=True) as client:
        rep = run(client, args.base_url, args.stats_token)
    fails = rep.failed
    warns = [r for r in rep.rows if r[0] == "WARN"]
    print(f"\n{len(rep.rows) - len(fails) - len(warns)} passed, {len(warns)} warnings, "
          f"{len(fails)} failed, in {time.monotonic() - started:.0f}s")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
