# Lena (formerly "CV Coach") — project plan

Coach for everyone looking for work in Mozambique, students and recent
graduates first: build a CV, compare it to a job or internship ad, and get
course suggestions for missing skills. Default language:
Portuguese (Mozambique).

## MVP goal
Prove that students will use, and pay for, CV builder + job-ad gap report with
courses + PDF CV, delivered on WhatsApp. Pilot with 20-30 students, free at first.

## Tasks (in order)
1. Install dependencies, run the app, test the full flow through /chat, fix bugs.
2. PDF export of the CV (HTML template to PDF, ATS-friendly, one page), sent on WhatsApp as a document.
3. Let users edit the draft ("mais curto", "mais formal") and regenerate before the PDF is made.
4. Usage tracking in SQLite (CVs completed, gap reports, returning users, timestamps) + /stats endpoint protected by a secret token.
5. gap.py: use the LLM to judge matched/partial/missing; courses still only from the catalogue.
6. Unit tests for gap.py and the conversation flow, LLM mocked.
7. Expand courses.json to 30-50 courses (free options, Portuguese-language, local providers). No invented courses or URLs; unverified links are marked. (Done: 48; then 83 with 35 more Mozambican courses, October 2026.)

## Rules
- Short messages (limited mobile data).
- Store as little personal data as possible; "apagar os meus dados" deletes the user's record.
- Never commit .env or state.db.
- No payment integration yet (manual payments in the pilot).
- The LLM never invents experience, dates or employers.

## Later (not now)
Mock interview with voice notes, English translation, institution dashboard,
30-day learning plan, M-Pesa/e-Mola payments.

(Done in October 2026: Lena supports everyone, students first. "Criar CV" asks
"é estudante/recém-formado ou já trabalha?" and adapts the questions, CV order
and AI instructions; /painel counts both groups.)
