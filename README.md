# CV Coach

WhatsApp bot (FastAPI + Anthropic API) that helps job seekers in Mozambique
build a CV, compare it to a job ad and find courses. See `PLAN.md`.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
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
- `db.py` — SQLite state. Phone numbers are stored only as a salted hash.
