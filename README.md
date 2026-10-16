# CV Coach

WhatsApp bot (FastAPI + Anthropic API) that helps job seekers in Mozambique
build a CV, compare it to a job ad and find courses. See `PLAN.md`.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
sudo apt install libpango-1.0-0 libpangoft2-1.0-0   # for PDF (WeasyPrint)
pip install -r requirements.txt
cp .env.example .env   # fill in ANTHROPIC_API_KEY, keep ENABLE_CHAT=1
uvicorn app:app --reload
```

Test without WhatsApp:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' -d '{"user":"ana","text":"oi"}'
```

## Files
- `app.py` — webhook (`GET/POST /webhook`), `/chat` (local testing only).
- `flow.py` — conversation flow (menu, CV builder, gap report, letter, interview).
- `llm.py` — Anthropic API calls. Model from `CV_COACH_MODEL`.
- `gap.py` — requirement vs CV comparison; courses only from `courses.json`.
- `pdf.py` + `templates/cv.html` — one-page, ATS-friendly PDF (one column,
  real text, standard headings). Font shrinks from 10.5pt to 9pt to fit one page.
  `/chat` saves PDFs to `out/` (gitignored); WhatsApp gets them as a document.
- `db.py` — SQLite state. Phone numbers are stored only as a salted hash.

## Usage stats

Set `STATS_TOKEN` in `.env`, then:

```bash
curl -s -H "Authorization: Bearer $STATS_TOKEN" localhost:8000/stats
```

Returns total users, active in last 7 days, returning users (active on 2+
different days), counts per event (`message`, `cv_completed`, `cv_edited`,
`pdf_sent`, `gap_report`, `cover_letter`, `interview_started`,
`interview_completed`, `data_deleted`) and a daily series for the last 30 days
(dates in Maputo time). When a user deletes their data, their state is deleted
and their events are unlinked from them (kept only as anonymous counts).

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The LLM is mocked in all tests (`tests/conftest.py`), so no API key is needed.

## Course catalogue (`courses.json`)

The bot only ever suggests courses from this file. Fields:

- `language`: `pt` or `en`. `cost`: `free`, `paid_aid` (paid, financial aid
  available, e.g. Coursera), `paid`, or `unknown` (price not on the site).
- `verified`: `true` means the URL was opened and showed this course when the
  catalogue was built; `false` means it could not be checked. Re-check links
  before the pilot and periodically.
- `local`: provider in Mozambique. `note`: access caveats (e.g. Fundação
  Bradesco may ask for a Brazilian CPF).

Tag matching (used when the LLM judge is unavailable) prefers free, then
Portuguese, then local courses, with at most 2 courses per gap. Degrees and
driving licences never get a course.
