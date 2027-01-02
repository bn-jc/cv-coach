# Lena — CV coach

*O seu CV pronto e a vaga certa.* (Repository and internal names still say `cv-coach`.)

Website and WhatsApp coach (FastAPI + Anthropic API) for **everyone looking for
work in Mozambique, students first**: build a CV, compare it to a job or
internship ad, and find courses for what is missing. See `PLAN.md`.

**Vacancy first.** The menu starts with *1 Candidatar a uma vaga*: the person
pastes a job or internship ad and Lena builds the CV for it (see "Vacancy
first" below). *2 Criar CV sem vaga* is one tap away, and a CV can still be
pasted and compared ("Já tenho CV").

Creating a CV first asks one question: *estudante / recém-formado* or *já
trabalho*. Students (the default) get questions about the course, year,
internships, course projects and student activities, and a CV with education
first. People who already work get questions about their jobs first and a CV
with experience first. The AI's CV, cover letter and interview questions follow
the profile; `/stats` and `/painel` count both groups (`profiles`).

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate
sudo apt install libpango-1.0-0 libpangoft2-1.0-0   # for PDF (WeasyPrint)
pip install -r requirements.txt
cp .env.example .env   # fill in ANTHROPIC_API_KEY, keep ENABLE_CHAT=1
uvicorn app:app --reload
```

Open http://localhost:8000/ for the landing page, or http://localhost:8000/chat for the website chat. Over plain http set
`COOKIE_SECURE=0` in `.env`, or the browser won't keep the session cookie.

Test without WhatsApp from the command line:

```bash
curl -s localhost:8000/chat -H 'content-type: application/json' -d '{"user":"ana","text":"oi"}'
```

## Files
- `app.py` — webhook (`GET/POST /webhook`), `/chat` (local testing only).
- `web.py` + `static/` — landing page at `/`, website chat at `/chat` (same conversation as WhatsApp).
- `flow.py` — conversation flow (menu, CV builder, gap report, letter, interview).
- `llm.py` — Anthropic API calls. Model from `CV_COACH_MODEL`.
- `gap.py` — requirement vs CV comparison; courses only from `courses.json`.
- `pdf.py` + `templates/cv.html` — one-page, ATS-friendly PDF (one column,
  real text, standard headings). Three layouts (`templates/layouts/*.css`),
  all using the same HTML structure: **Clássico** (black and white),
  **Moderno** (teal name and headings) and **Compacto** (tighter, fits more).
  The user picks one after replying OK (by number or name); the choice is
  saved, and *modelo* switches it. Switching never calls the LLM. Each layout
  shrinks its font a little to fit one page; if it still doesn't fit, the user
  is offered Compacto or "mais curto". `/stats` counts choices under `layouts`.
  `/chat` saves PDFs to `out/` (gitignored); WhatsApp gets them as a document.
- `word.py` — the CV as an editable Word file (`.docx`, python-docx). **Word is
  the default:** after OK and the layout choice, Lena sends the Word file, with
  a *PDF* button (or type *pdf*) for a one-page PDF to send to employers; the
  PDF offers *Word (editável)* back. A format asked for before the layout
  question is remembered, and *modelo* resends the last format in the new
  layout. Same content, order and look as the chosen layout (Clássico black
  and white, Moderno teal, Compacto smaller); one column, Word heading styles,
  no tables, so it stays ATS-friendly. About 37 KB. Word has no one-page check;
  the PDF does. Counted as `docx_sent` (Word) and `pdf_sent` (PDF) in `/stats`
  and on `/painel`.
- `brand.py` — coach name and tagline (`AGENT_NAME` "Lena", `AGENT_ARTICLE`
  "a", `BRAND_TAGLINE`). The product has the same name, so the greeting is
  "Olá! Sou a *Lena*." Set `BRAND_NAME` only for a separate site name
  ("MeuCV" gives "…Sou a *Lena*, do MeuCV."). Lena is short for Madalena. The
  link-preview image `static/og.png` has the name drawn in it.
- `textmatch.py` — forgiving matching for typed commands and misspelled words (see below).
- `db.py` — SQLite state. Phone numbers are stored only as a salted hash.

## Payments (pilot: manual M-Pesa / e-Mola)

There is no M-Pesa or e-Mola integration: students pay from their own phone to
your number, and you confirm. Set `PAY_MPESA` and/or `PAY_EMOLA` (and
`PAY_NAME`, `PAY_PRICE_MT`, default 150) to switch it on; with no number set,
everything is free.

- **Free:** building the CV in the chat (the 6 fixed questions, preview, edits)
  and the job comparison with courses.
- **Package, once (150 MT):** the Word and PDF files, the cover letter and the
  interview practice.
- **Smart, once (`PAY_SMART_PRICE_MT`, 300 MT):** the package plus the AI
  helpers: after name and contact, the AI writes each next question for the
  person (with examples from their field) until the CV has enough, at most 8
  ("Já chega" ends early); typical tasks to confirm after the experience
  answer; and **Refinar CV**. Someone who already has the package pays the
  difference (150 MT) with a new reference. Students type `smart` (or pick
  "Refinar CV") to see the offer; the CV questions start with a one-line hint.
  `/painel` marks Smart payments, and `/stats` counts `smart_confirmed`.
- **With payments off**, the AI helpers are on for everyone, and `smart`
  switches the AI interview on for free, for trying it in the pilot.
- **The student** asks for any paid item and gets the price, your numbers and a
  reference like `LENA-K7P2Q`. They pay, then send the transaction code from
  the SMS. Lena checks it looks like a code and records it as pending.
- **You** open `/painel`: "Pagamentos por confirmar" lists reference, code,
  amount and time. Compare with the SMS on your phone and tap **Confirmar**
  (twice, to avoid slips) or **Rejeitar**. The student's next message says
  "Pagamento confirmado" and unlocks the package; after a rejection they are
  told and can send another code.
- **Stored:** reference, code, amount, status, channel and times, in the
  `payments` table. Deleting a student's data removes the link to them but
  keeps the payment for your accounts.
- **Owner API** (same token as `/stats`): `GET /api/payments?status=pending`,
  `POST /api/payments/<ref>` with `{"action": "confirm" | "reject" | "test"}`.
  `test` unlocks without counting as revenue (used by `scripts/live_check.py`).
- `/stats` → `payments` (pending, confirmed, rejected, revenue in MT);
  `/painel` shows revenue and revenue minus AI cost.

A paid status lives in the student's session: a web student who clears the
browser or changes phone starts unpaid. They can show you their reference and
you can confirm it again if needed.

## Design skills (Claude Code plugins)

Two optional design skills for working on Lena's pages (the chat page and
`/painel`). Neither is committed here: each person installs them in their own
Claude Code, and `/plugin update` keeps them current. Start a new session
after installing.

### Impeccable

[Impeccable](https://impeccable.style) by Paul Bakaus (Apache 2.0) designs and
reviews frontends.

```
/plugin marketplace add pbakaus/impeccable
/plugin install impeccable@impeccable
```

Then run `/impeccable init` once to write `PRODUCT.md` (who Lena is for), and
use `/impeccable audit static/chat.html`, `/impeccable critique`,
`/impeccable polish` and so on. If another skill has the same name, the
command is `/impeccable:impeccable`.

The plugin adds automatic hooks: a design check at session start, after
every edit and at the end of each turn. They run a checker that the plugin
downloads (checksum-verified) into `~/.impeccable/`. Turn the plugin off in
`/plugin` if you don't want that.

### Taste Skill

[Taste Skill](https://github.com/Leonxlnx/taste-skill) (MIT) is about 40 MB of
photos, icons and effects for marketing websites.

```
/plugin marketplace add Leonxlnx/taste-skill
/plugin install taste-skill@taste-skill
```

Its scripts need Node 22+ and Chrome or Chromium. It aims at large photos,
shader effects and scroll scenes; Lena's pages must stay light for mobile
data, so use it for ideas on layout and copy, not to add heavy assets.

## Usage stats

**Dashboard:** open `https://<your-domain>/painel` and paste the
`STATS_TOKEN`. It shows students, CVs, files (Word + PDF) and job comparisons per day,
active students, the AI cost per day (US$ and meticais), cost per CV and per
task, chosen layouts, errors and channels. Every chart has hover details and a
"Ver tabela" view. The page holds no data itself: its script reads `/stats`
with the token, which is kept only in that browser tab (sessionStorage) until
*Sair*. It is not indexed by search engines.

**Raw numbers:** set `STATS_TOKEN` in `.env`, then:

```bash
curl -s -H "Authorization: Bearer $STATS_TOKEN" localhost:8000/stats
```

Returns total users, active in last 7 days, returning users (active on 2+
different days), counts per event (`message`, `cv_completed`, `cv_edited`,
`docx_sent`, `pdf_sent`, `gap_report`, `cover_letter`, `interview_started`,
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
  catalogue was built; `false` means it could not be checked, and the report
  adds "(link por confirmar)" after the link. Unchecked courses must have a
  `note` saying what to confirm. Re-check links before the pilot and
  periodically.
- `local`: provider in Mozambique. `where`: city for in-person courses, shown
  in the report (e.g. "Maputo"). `note`: access caveats and prices (e.g.
  Fundação Bradesco may ask for a Brazilian CPF).

83 courses (October 2026), 41 of them from Mozambican providers: Above
Academy, CIUEM (UEM), ESEG, ITEC, Extin, Unitec, PRIMAVERA Academy, ITGest,
ISET One World, SheCodes Foundation (online, for women in Mozambique), plus
Instituto de Línguas, British Council and IFPELAC (unchecked: their sites did
not respond or were in maintenance). Local courses cover what free online
courses don't: Primavera, safety at work (HST), logistics and stock, MEAL,
trades (electricity, plumbing, carpentry), IT support.

Tag matching (used when the LLM judge is unavailable) prefers free, then
Portuguese, then local courses, with at most 2 courses per gap; among equals,
the course with the longest matching tag wins. Degrees and driving licences
never get a course.

The report shows at most 5 courses, and always at least one Mozambican
(`local`) course when one fits any gap: if none made the list, the best local
match (checked links first) is added, taking the last slot when the list is
full.

## Landing page

`/` is a short landing page (`static/landing.html`, `static/landing.css`): what
Lena does, a real piece of the conversation and of a job comparison (labelled
as examples), what counts in a first CV, prices, privacy and a few questions.
The main button, "Colar uma vaga", opens `/chat?vaga` (the chat starts as if
*Tenho uma vaga* was tapped); "Criar o CV na mesma" opens `/chat?sem-vaga`.
The chat removes the parameter, so a reload does not send it again.

- **Light on data:** about 7 KB of HTML and 5 KB of CSS, no scripts, no
  images, no web fonts.
- **Prices come from the settings** (`PAY_PRICE_MT`, `PAY_SMART_PRICE_MT`,
  and which of `PAY_MPESA` / `PAY_EMOLA` is set). With payments off, the
  section says everything is free during the pilot. Payment numbers are only
  ever given in the chat.
- **Returning students skip it:** a browser with a valid session cookie (it
  has chatted here before) is sent straight to `/chat`. `/?inicio` shows the
  landing page anyway.
- Brand names and the retention period fill in as in the chat.
- **Icon:** an L in a chat bubble. `static/icon.svg` (tabs), `icon-32.png`
  (older browsers, also served at `/favicon.ico`), `apple-touch-icon.png`
  (iPhone home screen) and `icon-192/512.png` plus a maskable 512 for Android
  through `/manifest.webmanifest` ("Adicionar ao ecrã inicial" opens the chat).

## Terms, privacy and contact

`/termos` and `/privacidade` (`legal.py`, `static/legal.html`) are written
from what the code does: what is stored, the retention period
(`DATA_RETENTION_DAYS`), daily backups (`BACKUP_KEEP` days), the AI provider,
the one cookie, and the real prices. The refund rule: a full refund if Lena
can't deliver what was paid for, or if a payment was confirmed twice, asked
within 7 days.

- Set `LEGAL_NAME` (who runs the service, as it should appear in the terms),
  `CONTACT_WHATSAPP` and/or `CONTACT_EMAIL` in Coolify. Until then the pages
  say "a definir".
- The landing page footer, the price section and the chat's privacy note
  link to both pages. In the chat, `termos`, `reembolso` or `contacto` gives
  the refund rule and the contact (event `terms_asked`).
- **Have a lawyer in Mozambique review the text before charging at scale.**
  It is a plain-language draft, not legal advice.

## Website chat

A standalone chat page at `/chat`, served by the same app, for students without
WhatsApp and for demos. It runs the same flow as WhatsApp.

- **Anonymous sessions.** No login. Each browser gets a random id in a signed,
  HttpOnly, Secure, SameSite=Lax cookie (`WEB_SESSION_SECRET` signs it; keep it
  stable or everyone's session resets). A forged or edited cookie just starts a
  new session. Clearing the browser or changing phone loses the CV.
- **Word and PDF files** are kept in memory for 15 minutes behind a random link that only the
  same browser session can open; never written to disk. Type *pdf* for a new link.
- **Rate limits** (each message can cost an LLM call), in memory per process:
  20 messages/min and 200/day per session, 60/min per IP. Behind a reverse
  proxy, run `uvicorn --proxy-headers` so the real client IP is used.
- **Deleting data** ("apagar os meus dados" + SIM) also forgets PDF links and
  gives the browser a new anonymous id.
- **Fuller CVs**: the first draft writes full sentences from short answers
  (`llm.FULL_RULE`: a 3-4 sentence summary, each task explained in 12-20
  words, never a new fact). Before the CV is shown, quick tap questions fill
  what it lacks (`flow._gaps`: when the latest job started, where the course
  was done, languages, more tasks for a job with few lines); each can be
  skipped and answers go in as typed. If the page is still under about half
  full (`pdf.is_thin`), one "Médio" pass runs. A short CV is set in larger
  type (12pt down to 9pt to fit). `CV_FILL_GAPS=0` turns the questions and
  the extra pass off.
- **Validation**: after every CV is written or revised (`draft_cv`,
  `revise_cv`, so also lengths, additions and edits), `llm.validate_cv` has
  the AI check it against the person's data: invented facts, notes to the
  person, duplicates, wrong sections, mixed voice, a level above the one
  chosen, an unconfirmed vacancy requirement. No issues: the CV is kept word
  for word; issues: the corrected CV is cleaned again and used. If the check
  fails the CV stands. Logs name only the issue kinds. One extra AI call per
  CV; `CV_VALIDATION=0` turns it off.
- **Length**: *Mais curto*, *Médio* and *Mais longo* on the review step (the
  row shows the two the CV isn't now; médio is the default). Each is a fixed
  instruction to `revise_cv` over the same facts; *Mais longo* asks for more than
  a page (word targets per section), is measured with `pdf.page_count` and gets
  one more pass if it still fits one page; if the facts run out, Lena says so
  and points to the *+* buttons rather than padding. It explains every
  given fact more fully (never new ones) and may take two pages in the PDF
  (`cv["two_pages"]`). A length is not kept as an earlier edit, so switching
  back and forth doesn't pull both ways.
- **Add to a finished CV**: *+ Competências*, *+ Formação* and *+ Outro*
  (Experiência, Língua, Certificado, Actividade) on the review step, each with
  tap choices (skills: the vacancy's and common ones not yet in the CV).
  Skills and languages are added as said, without the AI; education,
  experience, certificates and activities go through `revise_cv` with the
  words kept as an earlier edit, so the honesty guard keeps them.
- **Interview practice with context**: *Treinar entrevista* first asks which
  interview: the last vacancy, another pasted ad, or a role typed or tapped
  ("Estágio em contabilidade no BCI"). The 4 questions are built from the
  vacancy, its requirements by importance and the CV (why this role and
  company, the most important requirement, a named experience from the CV,
  a hard question typical of the job). Feedback on each answer sees the same
  context and builds its better answer only from facts the person gave.
  "Treinar entrevista" buttons after a letter or *comparar* go straight to
  that vacancy.
- **Importance and compatibility**: each requirement in the tick list is
  labelled *essencial* (importance 5), *importante* (3–4), *útil* (1–2) or
  *vantagem* (from the ad reading's `importance`; a tag on the website chip).
  After the ticks and other skills: "Compatibilidade com a vaga: 47%, pelo que
  marcou", plus the essential requirements they lack. `gap.score` weighs each
  skill requirement by importance (advantages at half; partly met = half),
  and *comparar* shows the same score from the written CV, essentials first.
- **Tap, don't type**: most questions offer options to tap, several at once,
  then *Confirmar*; anything typed in the box goes along ("Excel, CRM, Canva").
  Contact: cities. Education, experience, skills, languages: common answers
  by profile. Vacancy: the ad's other skills plus skills typical of the job
  (`extra_skills` in the ad reading). AI interview: the AI gives 3–8 tap
  answers per question (`options`; never facts it wasn't told). Tasks to
  confirm are taps too; the review adds *Destacar <top skill>* and *Mudar
  modelo*. Only name, phone and email must be typed. (The WhatsApp wording is
  no longer kept in step: the website comes first for now.)
- **Menu panel** (the *Menu* button in the header; keyboard: arrows,
  Home/End, Escape; Tab out closes it):
  - *Menu principal*: the main menu, as before.
  - *Descarregar o meu CV*, shown only when there is one: Word (or PDF if
    that was the last format), the other offered after; asks for a layout
    the first time. On a return visit the welcome also gets this button.
  - *Limpar conversa*: clears the screen and the browser's copy of the chat
    only; the last question and its buttons stay so they can carry on.
  - *Recomeçar*: stops what was half done and goes back to the menu with a
    clean screen; asks first only when something is half done. The finished
    CV, layout and payments stay.
  - *Apagar os meus dados*: the delete command, still with *Sim, apagar*.
  The page learns `has_cv` and `busy` (`flow.status`) from `GET /api/status`
  on load and from a `status` item in each web reply. The panel sends
  "descarregar o meu cv" and "recomeçar", which work from any step (like the
  delete command), typed too and on WhatsApp, whose menu now mentions
  *recomeçar* and *pdf*.
- **Security:** strict CSP (no inline scripts, no framing), same-origin check
  on POSTs, messages up to 6000 characters, all bot text HTML-escaped.
- `/stats` has a `by_channel` section (`web`, `whatsapp`, `test`).

Rate limits and PDF links live in process memory, so run a single worker
(`uvicorn app:app --workers 1`) or move them to a shared store first.

## Deploying on Coolify

Deploy with `docker-compose.yml`. It builds the `Dockerfile` (Python 3.13
slim, plus the Pango/HarfBuzz libraries and Liberation fonts the PDF needs;
non-root user; health check on `/health`) and already sets the `/data`
volume, production settings and the list of variables.

1. **New resource → Public/Private repository → Build pack: Docker Compose.**
2. **Domain:** on the `lena` service, set e.g. `https://lena.vitana.rsvp:8000`
   (the `:8000` tells Coolify the container port; visitors use plain https).
   HTTPS is required for the session cookie and for Meta's webhook.
3. **Environment Variables:** Coolify lists the variables from the file.
   Fill `ANTHROPIC_API_KEY`, `WEB_SESSION_SECRET` and `USER_KEY_SALT` and, if
   you want usage numbers, `STATS_TOKEN`. Mark them as secret. They are only
   needed at runtime, so leave "Available at Buildtime" off. If one is
   missing, the container stops at start with "Lena cannot start: set …" in
   its logs. Generate random values
   with `openssl rand -hex 32`. Never change `USER_KEY_SALT` after launch
   (users would lose their data); changing `WEB_SESSION_SECRET` resets all
   web sessions. Everything else has a sensible default.
4. **Deploy**, then open `https://<your-domain>/health`.

Keep it at **one replica**: rate limits and PDF links live in memory and
SQLite wants a single writer. The container port is not published; the app
trusts forwarded client IPs from Coolify's proxy, so don't open port 8000 to
the internet.

**Data:** the volume `lena-data` holds `/data/state.db` and the daily copies
in `/data/backups` (see "Housekeeping"), and survives redeploys. Don't delete
it in Coolify unless you mean to erase all data. The copies live on the same
server, so also copy that folder somewhere else from time to time.

**WhatsApp:** see "Connecting WhatsApp" below.

**Run it locally** with the same file:

```bash
cp .env.example .env    # fill in ANTHROPIC_API_KEY, WEB_SESSION_SECRET, USER_KEY_SALT
docker compose -f docker-compose.yml -f docker-compose.local.yml up --build
# http://localhost:8000  (local file adds the port and turns off Secure cookies)
```

## Connecting WhatsApp

Lena answers on WhatsApp with the same flow as the website. Quick replies
become tap buttons (up to three) or a list ("Ver opções") for more; tapping
one works like typing its answer, and typing still works. Long messages (the
CV draft) arrive as text with the buttons underneath.

In [developers.facebook.com](https://developers.facebook.com), with your Meta
business account:

1. **Create an app** (type Business) and add the **WhatsApp** product.
2. **Phone number:** under WhatsApp → API Setup, start with Meta's test number
   (it can message up to five numbers you add as recipients), then add your
   own number when you are ready. Copy the **Phone number ID** (not the phone
   number) into `WHATSAPP_PHONE_NUMBER_ID`.
3. **Permanent token:** in Business Settings → Users → System users, create a
   system user, give it the app and your WhatsApp account, and generate a
   token with `whatsapp_business_messaging` and
   `whatsapp_business_management`. Put it in `WHATSAPP_TOKEN`. (The token on
   the API Setup page expires after 24 hours.)
4. **App secret:** App settings → Basic → App secret, into
   `WHATSAPP_APP_SECRET`. Required: Lena rejects webhook calls that Meta
   did not sign, and keeps `/webhook` closed until the token, the phone
   number ID and the app secret are all set (a website-only deploy accepts
   no WhatsApp calls, so nobody can spend AI credits with fake ones).
5. **Verify token:** any random string you choose (`openssl rand -hex 16`),
   into `WHATSAPP_VERIFY_TOKEN`.
6. **Redeploy** in Coolify so the app reads the new variables.
7. **Webhook:** WhatsApp → Configuration → Edit. Callback URL
   `https://lena.vitana.rsvp/webhook`, the verify token from step 5, then
   **Verify and save**. Under Webhook fields, **subscribe to `messages`**.
8. Send "oi" to the number from your phone. The menu should arrive as a list.

Secrets go in Coolify's Environment Variables, never in the repo or a chat.

**Limits:** each number may send `WA_RATE_PER_MIN` messages a minute (20)
and `WA_RATE_PER_DAY` a day (200). Over the limit the student is told once
and the extra messages are ignored, so nobody can run up your AI bill. Like
the website's limits they are kept in memory and reset on a redeploy.

**What WhatsApp allows:** Lena only replies to students who wrote first, so
it never needs message templates. Meta lets a business reply freely for 24
hours after the student's last message. Check Meta's current pricing for
your country before launch.

Only text and taps are read; a photo, voice note or sticker gets "Por agora
só leio mensagens de texto."

## Checking the live site

After each deploy, run from your computer (in the repo folder, with
`pip install -r requirements.txt` done once):

```bash
STATS_TOKEN=<your stats token> python scripts/live_check.py https://lena.vitana.rsvp
```

It plays one made-up student ("Ana Machava", who types "Lisensiatura" on
purpose) through the whole website chat with the real AI, about 30 messages
paced to respect the rate limit. That takes a few minutes and costs about
US$0.10-0.20. It checks:
- every reply arrives, without errors, within 30 seconds (it warns if
  slower, and fails after 90);
- the CV keeps the student's facts, fixes the spelling, is in Portuguese and
  invents no e-mail, numbers or dates;
- "mais curto" shortens it, the PDF downloads and is one page, and the Word
  file downloads;
- the gap report's course links all come from `courses.json`, including a
  Mozambican one;
- the letter and interview feedback are in Portuguese;
- "apagar os meus dados" leaves nothing behind.

It prints PASS / WARN / FAIL per check and the AI cost of the run, and exits
with 1 if anything failed. The test student deletes their data at the end;
its anonymous counts remain in `/stats` like any user's.

## Vacancy first

*1 Candidatar a uma vaga* (or any long message, or an ad pasted as the very
first message) reads the ad with `llm.extract_requirements`, the same call the
comparison uses, and keeps the title and requirements in the state.

- **Without a CV:** the person ticks what they have, then the interview.
  - **Only what matters most.** The ad reading rates each requirement's
    `importance` (1–5) and puts it in a `group`. The tick list shows the top
    5 skills (required first on a tie), in group order (Formação,
    Experiência, Informática, Línguas, Competências, Outros), with a heading
    only for a group of two or more; conditions such as "residir em Maputo"
    are left out. The message says "Só o que é verdade entra no CV". On the
    website each is a toggle button in a box that scrolls on its own (at most
    38% of the screen, so the question stays in view on a small phone), with
    *Confirmar* always visible below; on WhatsApp, where buttons pick only
    one, it is a numbered list answered with numbers ("2 4"), plus a
    *Nenhuma* button.
  - **Choices that fit each requirement.** The same call writes the tap
    options for each one (`options`): levels for a tool (Básico / Intermédio
    / Avançado), levels for a language (up to Nativo), years for experience
    (Menos de 1 ano … Mais de 5 anos), categories for a driving licence,
    Concluída / Em curso for a course. One tap per ticked requirement; typed
    answers work too ("1 a 2", "avancdo", a number). *saltar* leaves it out.
    The question fits the choices: "Qual é o seu nível de *Excel*?",
    "*Experiência em vendas*: há quanto tempo?", "*Carta*: que categoria?",
    "concluída ou em curso?". These quick questions are counted ("Agora 3
    perguntas rápidas sobre a vaga; depois, algumas sobre si", then 1/3, 2/3,
    3/3), and *mudar* (or the "Mudar o que marquei" button) reopens the tick
    list with the earlier ticks marked. "umas semanas" or "6 meses" counts as
    "Menos de 1 ano"; a *Saltar* button is added where WhatsApp's three
    buttons leave room. On the website, *Nenhuma* hides while anything is
    ticked, and groups are labelled for screen readers. The AI interview
    that follows is counted too ("Agora até 8 perguntas sobre si", 1/8…).
  - **The rest in their own words.** Then one open question: "Que outras
    competências tem e quer no CV?" (*Saltar* to skip). The answer goes into
    the CV as theirs.
  - **Follow-ups written for each person** (fixed interview: payments on, not
    Smart): after education and experience, "where did you use it?" for up
    to 3 ticked required tools or skills (not degrees, years or languages,
    which their own questions cover). When the first one comes up, one AI
    call (`llm.proof_questions`) writes them for this person, tied to what
    they told ("No estágio da KPMG, usou Excel para quê?"), with an example in
    their context. A skill their answers already place ("lancei facturas no
    Primavera") is not asked again, and the numbering adjusts. If the call
    fails, the plain question is used. Each is optional (*Saltar*).
  - **AI interview** (Smart, or the pilot with payments off):
    `next_question` is told what was ticked (with choices) and what wasn't,
    asks where the ticked ones were used, and never asks about the others.
- **Live preview on the website.** During the interview a folded panel
  under the header, "O seu CV até agora · N partes", shows what the CV will
  hold so far from the person's own answers (`flow.preview`, no AI): name,
  contact, the vacancy, skills with their choices, education, experience.
  Only the website gets it (`app.process` adds it for `channel="web"`);
  WhatsApp messages are unchanged.
- **The draft** is aimed at the vacancy: the summary and the order of skills
  follow the requirements. The ticks reach it as the person's answer
  ("Excel (Intermédio)").
- **Honest by design.** The AI is told what the person has, with which
  choice, and what they said they don't have (only what they were shown:
  a requirement left out of the list is not a "no"). After every draft and
  edit, `flow._keep_honest` also checks the result: a level above the one
  picked is lowered ("Excel avançado" → "Excel intermédio"), and a
  requirement they didn't tick is removed unless their own words (answers,
  other skills or edit requests) mention it.
- After the draft, "Ver o que falta" (`comparar`) shows the comparison with
  the same ad, without reading it again.
- **With a CV:** option 1 compares it with the ad, as before. *mesma* reuses
  the last ad.
- *2 Criar CV sem vaga* forgets the vacancy.

## A fuller CV

Lena only writes facts the person gave, so a fuller CV needs more facts:

- **Follow-ups in the 6 questions** (everyone): after the experience answer
  (and the tasks step), "Um resultado concreto, com números se puder?" and,
  for people who work, "Teve outro emprego antes deste?". Both are optional
  ("Saltar" / "Não"), are not counted in the 6, and are skipped when there's
  no experience. They go to the draft as `resultados` and `anterior`.
- **More than one job:** two jobs count however they're written: with ";",
  one per line, or joined by "e" with their years ("… 2019-2024 e assistente
  no BCI 2016-2019"). Then the earlier-job question is skipped and the
  result question names the latest job ("Um resultado concreto em
  *Contabilista, Mcel*…"). After "Teve outro emprego antes deste?", "Mais
  algum antes desse?" follows until "não", up to 3 earlier jobs. With
  Smart, the job before the latest also gets tasks to confirm ("Como
  Assistente no BCI, fez alguma destas?"), so it isn't a bare title in the
  CV; they go to the draft as `tarefas_anterior`. In the AI interview this
  happens when the AI's question brings out a second job.
- **The AI interview by default in the pilot:** while payments are off,
  "Criar CV" starts the AI interview (name, contact, then up to 8 questions
  written for the person). `AI_INTERVIEW_WHEN_FREE=0` keeps the 6 fixed
  questions. The landing page then says "Converse com a Lena" instead of
  "Responda a 6 perguntas".
- **Fuller layout from the same facts:** a 2–3 sentence summary; new
  **Projectos** and **Certificações** sections; skills grouped one line per
  group ("Linguagens: Python, SQL") when there are 6 or more of different
  kinds. Projects and certificates go through the same grounding as the rest.
  Job titles, employers and technologies are never translated, and the
  summary uses the job title as written.

## Ready-made CVs for practical jobs

`templates.py` holds 15 templates: Pedreiro, Carpinteiro, Electricista,
Canalizador, Mecânico, Serralheiro, Motorista, Segurança / Guarda, Empregada doméstica,
Ama / Babá, Cozinheiro(a), Empregado(a) de mesa, Servente / Auxiliar de
limpeza, Assistente administrativo(a), Vendedor(a) / Caixa. Each has the
typical tasks and skills already written (8), examples in that trade's words,
and the extra questions only it needs (carta category and years driving for a
motorista, interna/externa for an empregada doméstica).

- **Way in:** "Criar CV sem vaga" asks "Antes de começar: qual é o seu
  caso?" with a third button, *Pedreiro, motorista…*, which lists the 15
  (the website says *Outro trabalho* is at the end of the list). Typing the job there
  works too ("sou motorista", "babá", "garçom"). *Outro trabalho* goes to the
  normal CV. Not offered in the vacancy flow, which has its own tick list.
  On WhatsApp (lists hold 10 rows) the 15 are numbered in the text; on the
  website they are buttons in a box that scrolls on its own.
- **Their own form of the job:** each template has both forms ("Pedreiro" /
  "Pedreira", "Empregado doméstico" / "Empregada doméstica"). The one they
  typed is used in the questions and the CV; a tapped job uses "Pedreiro(a)".
- **Only the personal questions:** first "As tarefas de pedreira já estão
  escritas: só tem de tocar no que faz. São 7 perguntas rápidas.", then name, contact, "Onde trabalhou como
  motorista e quanto tempo?" (several jobs allowed), a tick list of the
  template's tasks ("Só o que é verdade entra no CV"; their own tasks can be
  added, with an example for that job: *1 3, faço pavês e passeios*; on the
  website, what's typed in the box goes along with *Confirmar*), *mudar* at
  any later question to go back to the ticks (then on from where they were), schooling as taps, courses or certificates, the
  job's extras as taps, and languages as a tick list. 7 to 9 counted
  questions, mostly taps. The live preview follows along on the website.
- **Honest:** nothing from the template goes in unless it's ticked; the AI is
  told to use only the confirmed tasks, and unticked ones are removed from
  the skills afterwards (the same guard as the vacancy flow).
- **The AI writes the final draft** (`draft_cv(trade=…)`): plain words, a
  summary with the trade, years (from the dates given) and two strengths.
- **The review step in their words:** "ex.: *mais curto*, *destacar a carta de
  condução*" (or their first ticked task), with *Mais simples* instead of
  *Mais formal*.
- **No references are asked** (no third person's details stored): the CV ends
  with "Referências disponíveis a pedido".

## Checking answers

Lena checks each answer before it goes into the CV, and asks again when it
isn't one (the event `answer_rejected` counts how often). Nothing is stored
from a rejected answer.

- **Instant rules, no AI, for everyone** (`answers.py`):
  - The name needs a first name and a surname, with no digits.
  - The contact needs a phone number or an email. A 7–8 digit number starting
    with 8 gets "o número parece incompleto".
  - Keyboard mashing ("asdfgh", "kkkk"), empty replies ("ok", "sim", "..."),
    and questions typed back ("o que escrevo?") are asked again, with the
    question repeated.
  - Real short answers pass: "UEM", "C, R", "SQL, HTML, CSS", "nenhuma".
- **Smart mode:** the same AI call that writes the next question first judges
  the last answer ("Gosto de futebol" to a work question, a job with no
  employer or role). If it misses, Lena says what's missing and asks again.
  After 2 tries she takes the answer, so nobody gets stuck. No extra AI call.
- **Job ads:** text that isn't a job ad (a chat message, a CV) is refused
  before the comparison, with no report built from it.
- **Edit requests** that are nonsense are not sent to the AI.

## Improving a finished CV

- **Smart mode** (paid, see "Payments"): the AI writes the interview questions,
  suggests tasks, and unlocks Refinar CV.
- **Refinar CV** (menu option 5, or "refinar"; Smart): Lena reads the CV and asks up to
  3 short questions about what only the student can add: results with
  numbers, tasks for a job with no details, tools, language levels, projects.
  She never asks for age, marital status, religion, ID documents or address.
  "Saltar" skips a question. The answers are added to the CV, which then
  goes back to review ("está bom" or more changes). If everything is
  skipped, the CV is left unchanged.
- **Melhorar o CV** (after a job comparison, or type "editar"): reopens the
  current CV for free-form changes ("acrescenta: …", "mais curto").
- **Criar CV** with a CV already made asks "Editar este CV / Criar um novo"
  first.
- After the experience question, Lena suggests typical tasks for the latest
  role; only the ones the student picks go into the CV.
- Examples fit the person: after the first answer that shows their field
  (course for students, jobs for workers), the later questions' examples
  come from that field ("Ex.: Python, SQL, Spark, AWS Glue" for a data
  engineer, not "Excel, Primavera, vendas"). Workers get this in the same AI
  call as the tasks; students get one small extra call after the course
  answer. Only the course and job answers are sent for this, never the name
  or contact. If the call fails, the generic examples stay.
- Schools written out from the student's acronym ("UP" → "Universidade
  Pedagógica") are kept by the check against invented schools.

## Typed commands and quick replies

Each bot reply can carry its own buttons (`flow.py`: `"buttons"`, each with a
label and the text it sends). The website shows them as quick replies; a
button sends exactly what a student could type, so typing always works too.
The website also gets a shorter menu (`web_body`), folds the long CV draft
behind "Ver tudo", offers "Tentar de novo" after a failed request, and has a
"Parar treino" button during the mock interview.

Typed commands are matched forgivingly (`textmatch.py`): case, accents,
punctuation and doubled letters are ignored ("Sim!", "siim", "OK!!"), common
variants are accepted ("tá bom", "está bem", "blz", "ya", "1.", "um",
"criar cv"), and words of 4+ letters may have one typo ("mneu"). The delete
command only tolerates typos in the long phrase and still asks for SIM.
Commands also survive filler words ("kero apagar os meus dados", "pdf pf",
"obrigado lena", "ola tudo bem"), courtesy at the end ("ok obrigado", "a
mesma vaga sim"), repeated words ("oi oi"), SMS shorthand ("sm", "obg") and
sound-alike spellings ("sin", "cansela"). A message with "não" is never
stretched to fit a command, so "nao obrigado" is not thanks. On the main
menu a keyword is enough: "kero uma carta" is option 3, "quero treinar" is 4.
Inside free-text steps (CV answers, pasted ads, interview answers) words
like "obrigado" or "sim" are kept as the student's answer.

The CV safeguard against invented employers accepts a close spelling, so a
student's "vodacon" corrected to "Vodacom" by the model is kept, while an
employer the student never mentioned is still removed.

Misspelled words: the LLM is told that students may write "lisensiatura",
"contabelidade" or "ezel", to understand them and always write the correct
form without changing facts. The keyword judge (used when the LLM is
unavailable) compares words by how they sound in Portuguese
(`textmatch.sound_key`: s/c/ç/ss/z/x, ch/x, qu/k, silent h, plurals), plus
one slip on words of 7+ letters and two on 12+. Short words must sound the
same, so "carta" never matches "carga". A misspelled degree
("lisenciatura") still gets no course.

## Sharing the link

`/` includes Open Graph tags, so sharing the address on WhatsApp or Facebook
shows a title, description and `static/og.png` (1200x630). The tags use the
public address from the request, which is correct behind Coolify's proxy
(uvicorn runs with `--proxy-headers`).

## Housekeeping

Runs at most once an hour, triggered by traffic and by the container health
check (`/health`, every 30 s), so nothing needs to be scheduled.

- **Inactive users are deleted** after `DATA_RETENTION_DAYS` (default 60) days
  without activity, exactly like "apagar os meus dados": the record is deleted
  and their usage events are kept only as anonymous counts. `0` keeps data
  forever. The website's privacy line states the number of days.
- **Daily backup** of the database to `BACKUP_DIR` (default: `backups/` next to
  the database, i.e. `/data/backups` on Coolify), one file per Maputo day,
  keeping the newest `BACKUP_KEEP` (default 7). Backups contain personal data:
  a deleted user can remain in them until they rotate out (at most
  `BACKUP_KEEP` days). They sit on the same disk, so copy them off the server
  too.

## LLM usage and cost

Every LLM call records its step (`draft_cv`, `judge_requirements`, …), model,
input and output tokens (thinking tokens are part of output), duration, and
whether it failed, in the `llm_usage` table, with no link to the student.
`/stats` shows:

- `llm`: total calls, errors, tokens, estimated cost in US$, average seconds
  per call, cost per CV and per gap report (total spend divided by each),
  per-step averages (`by_kind`), calls per model (shows fallbacks), and a
  30-day daily series.
- `errors`: `llm` (a step failed and the student saw "tente de novo") and
  `server` (unexpected bugs).
- `data_expired`: users deleted for inactivity.

The cost estimate uses the price table in `llm.py` (`PRICES`); check it when
you change `CV_COACH_MODEL`. Failed calls are counted too, since they can
still be billed.
