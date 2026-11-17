# Nansen — Solo-dev beta plan (Patient Null edition)

**Who:** one developer, who is also the first user, applying to a German university.
**Goal:** a tool *you* use every day for your own application by the end of week 2; a tool one other person can use by week 8; a beta 10–20 people can use by week 12.
**Rule zero:** if you are not using it for your own application this week, the plan is wrong. Every build must save you time *this* week.

---

## 0. What you have (don't rebuild it)

| | State | Means for the plan |
|---|---|---|
| Spine (ledger, invariants, versioned policy data, approvals) | done, 369 tests | never touch during beta except to add fields |
| 30 harnessed agents | done | the AI is *bounded* — you can turn a real model on without fear of it "doing" something |
| OutreachAgent (Build 5.0) | done | **your daily driver** — research → draft → send → log reply → follow-up clock |
| API (0.13.0, 43 endpoints) | done, in-memory | the UI talks to this; persistence goes *behind* it |
| Persistence | **none** — dict in RAM | blocker #1 |
| Real model | never run | blocker #2 |
| UI | none | blocker #3 for anyone but you (you can use `curl`/a notebook until week 3) |

## 1. The one-sentence product for beta

> *A private case file for one German university application that keeps every contact, deadline, document and reply in one place, tells you what to do today, and drafts the boring mails — while never sending, paying or promising anything on your behalf.*

Cut from beta scope (the atlas still has them; they stay simulated): payments, uni-assist/portal submission automation, visa booking, housing/travel/enrolment chairs beyond narration. **You** click those portals. The tool makes sure you click the right ones with the right papers by the right date.

## 2. Timeline (one person, evenings + weekends ≈ 15–20 h/week)

### Week 1–2 — "I use it" (Patient Null)
- [ ] **SQLite behind `CaseStore`** — one table `cases(case_id, json, version)` + one `events` table, written in the same `apply()` transaction. Same interface; tests unchanged. *(1 evening + 1 evening of testing replay.)*
- [ ] **Real model key** via `NANSEN_LLM_URL/KEY/MODEL` (any OpenAI-compatible endpoint). Run the 15 demos with `NANSEN_READER=http`. Read every `rejected:*` / `needs_human` in the ledger. Adjust prompts, never the leash. *(2 evenings.)*
- [ ] **Your own case**: create it, select your real programme(s) in the catalogue (add rows — CSV is fine), run Qualification + Route, load your real documents as text (PDF→text with `pdftotext` for now).
- [ ] **Outreach for real**: research 5 universities' contact pages (paste text or `urls:`), confirm contacts, draft, send from your mail, log replies. **This is the product.** Keep a note of every moment you reached for a spreadsheet instead — that's the backlog.
- [ ] Docker: one `Dockerfile`, one `docker-compose.yml` (api + sqlite volume). Deploy to a €5 VPS or Fly.io. HTTPS via Caddy. Nothing else.

### Week 3–5 — "I'd let a friend use it"
- [ ] **Minimal UI** — one page per case, server-rendered (Jinja/HTMX) straight from FastAPI. No SPA, no build step. Screens: *Today* (deadlines due + outreach due + needs-human items), *Outreach board*, *Documents*, *Timeline* (the ledger, human-readable). ~5 templates.
- [ ] **Login** — magic-link e-mail (one table `magic_links`), owner key stored server-side per user. Replace the in-memory `KEYS` dict. Delegates come later.
- [ ] **Document upload** — store files encrypted at rest (Fernet, key in env), extract text with `pdftotext`/`tesseract` in a background thread, feed the existing `document.read`. Phone photos → tesseract with a deskew pass; good enough for a beta.
- [ ] **Notifications** — one daily e-mail per user: "3 things due today", generated from the *Today* view. That's the whole notification system for beta.
- [ ] Backups: nightly `sqlite3 .backup` to object storage. Restore drill once.

### Week 6–8 — "Second user"
- [ ] Onboard **one** other applicant (ideally same nationality/programme family as you — same policy rows). Sit with them for the first hour. Everything they get stuck on is a bug.
- [ ] **Policy data review** — the 36 rows marked *illustrative* (`anabin_rules`, `form_rules`, `language_rules`) plus `money_facts` and `outreach_rules`: verify each against the primary source, record the URL in `source`, bump the version. One evening per file. This is the highest-value non-code work in the plan.
- [ ] Privacy basics you must not skip: privacy notice page, data export (`/export` exists), erase (`/erase` exists), retention default, a DPA-style sentence about the LLM provider (their data goes to the model — say so, or run a EU-hosted model).
- [ ] Error tracking (Sentry free tier) + uptime ping. Nothing more.

### Week 9–12 — "Beta: 10–20 users"
- [ ] Invite via waitlist (the landing brief in `docs/landing/BRIEF_v2.md` is ready to build now — build it *here*, not before).
- [ ] Rate limits on model calls per user/day (cost control); model-call budget alert.
- [ ] Weekly ritual: read the ledger for `needs_human`, `rejected:*`, `unverified` — tighten prompts/rules from *real* failures (F-19).
- [ ] Decide from data: which simulated chair users actually want automated next (probably deadline reminders → calendar; then document QC on real scans).

## 3. Cost at beta scale
- VPS / Fly.io small: €5–10/mo · object storage for docs/backups: ~€1 · e-mail (Resend/Postmark free tier) · LLM: bounded prompts, ~20 calls per active user per week → single-digit euros a month for 20 users. **Under €30/month total.**

## 4. What you consciously don't do
- No Postgres before 1 000 cases. SQLite with WAL is fine for years at this size.
- No queue/worker infra — background threads in the API process.
- No SPA framework, no design system. HTMX + a 200-line CSS file.
- No payment integration, no portal automation, no scraping behind logins — the terms of service of uni-assist/portals are a real risk to a solo dev; the human clicks.
- No multi-tenant admin tooling. You *are* admin; `ADMIN_KEY` in env is enough.

## 5. Definition of "beta-ready" (checklist)
- [ ] Data survives a restart and a redeploy (SQLite + backups, restore tested)
- [ ] A real model has run every harnessed task at least once; no `FAILED_RETRYABLE` swallowed in the ledger
- [ ] One person who is not you has completed: create case → programme → route → 3 contacts → 1 sent mail → 1 confirmed reply → 1 uploaded document read
- [ ] Every policy file has a `source` URL and a date within 12 months
- [ ] Privacy notice + export + erase reachable from the UI
- [ ] Daily "today" e-mail works for a week without you touching it

## 6. Backlog seeds (from your own workflow — add as you go)
- Calendar export (ICS) of deadlines + outreach due dates
- Templates per contact kind in German/English that *you* wrote and liked (feed them to the prompt as examples — keeps the leash, raises quality)
- Programme rows with a `contact_page_url` column so research is one click
- Import contacts from a CSV you already have
