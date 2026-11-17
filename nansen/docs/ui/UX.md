# Nansen UI/UX — Build 6.1 (`nansen/ui/`)

> Written for the AI agent that will extend this UI. Read §0 and §9 before touching anything. Everything else is the
> rationale you need to make a change that survives review by the spine's rules.

## 0. The one idea

**The UI is a renderer for the stop card.** The student presses one button (▶ Drive); the autopilot drives every step
the rules allow and stops where a human is needed. The card says *why* it stopped; the UI turns that card into the
smallest possible form, sends the answer back, and drives again. Everything else — journey, documents, approvals,
deadlines, outreach, ledger — is a *read* of the case record.

Metaphor to keep in your head: a **car with level crossings**. The car (autopilot) drives on rails (the lifecycle
table). At a crossing it stops and shows a card. There are six kinds of card, and each has exactly one rendering:

| kind | colour | what the student sees | the only action |
|---|---|---|---|
| `INPUT` | blue | a short form for **one** fact only they know | ▶ Send and drive on |
| `UPLOAD` | violet | the missing document types, one row each | ⇧ Upload and drive on |
| `APPROVAL` | amber | *what* they sign, the *exact facts*, the *rule versions* | ✍ Sign and drive on (owner only) |
| `EXTERNAL` | teal | "waiting on uni-assist / the university / the mission…" + a tiny form to report the answer | 📬 The world answered |
| `BLOCKED` | red | the rule that said no, verbatim | ▶ Try again / talk to a counsellor |
| `DONE` | green | matriculation number, semester, courses | — |

Three rules that are **not** UI preferences but spine invariants the UI merely respects:

1. **Never guess a fact.** Every form field maps 1:1 to a planner `inputs` key (§5). The UI never pre-fills a fact it
   does not have on the record (defaults are allowed only for *presentation* — e.g. today's date in a date picker the
   student must still submit).
2. **Only the owner signs.** The Sign button is rendered only for `role === "owner"`; the API refuses everyone else
   (`403 owner key required`), and the spine's R-ACTOR refuses again underneath. Hiding the button is courtesy;
   refusing it is the rule.
3. **AI output is a proposal until the owner confirms.** Readings on documents, reply classes on outreach, researched
   contacts: shown with a "proposal" tag and a confirm form; the confirm route is refused for delegates by
   R-AI-ADVISORY (`409 {"rejected":"APPROVAL","details":{"rule":"R-AI-ADVISORY"}}`). The UI surfaces that refusal
   verbatim ("The spine said no.") — it never masks it as a UI validation error.

## 1. Personas

- **Patient Null / the student (owner key).** Applying to a German university themselves; not a developer; may be on a
  phone in a country with expensive data. Wants to know *what to do today* and *whether anything is on fire*. Fear:
  missing a deadline, sending the wrong document, being refused a visa over a form.
- **The helper (delegate key).** A parent, sibling or counsellor the owner granted access. Can see everything, can
  hand over facts and documents, can report what a letter says, **cannot sign and cannot confirm AI readings**.
- **The solo dev (admin key).** One person runs this. Needs: is the process up, are the leashes on (harness health),
  is every case consistent, open any case to help a user. That is the whole Ops view — nothing team-scale.

## 2. Information architecture

```
/app                      one static page; hash routes; bearer key in localStorage
 ├ (signed out)  Welcome: create case · sign in with a key · load the demo case
 ├ #today        THE screen: progress strip + the stop card + "what the car did" log
 ├ #journey      13-stage strip, 34-state lifecycle, main next transition, facts on record, "ask about your case"
 ├ #documents    checklist · QC · preflight · VPD · each file with its AI reading (confirm/correct) · holds (replace) · add files
 ├ #approvals    pending cards (signable by owner) · history with bound facts/policy/hash
 ├ #deadlines    cascade rows sorted by due date; overdue / due-soon / open / done vs the clock
 ├ #outreach     board (threads with clocks) · contacts (add/research/confirm) · write (suggest → draft → I sent it) · reply (log → confirm class)
 ├ #ledger       append-only events, newest first, basis expandable
 └ #ops          admin only: health · harness table · consistency scan · open a case
```

Header (always): brand · case pill (`id · STATE · vN`) · role pill (owner amber / delegate blue / admin red) ·
📅 **clock** · sign out. The clock is the `today` the deadline robot uses; empty = real date. It exists because the
sample catalogue is one season (deadline 2026-07-15) and because rehearsing a season is how you test the car.

## 3. Screen contracts (what each view reads and writes)

| view | reads | writes |
|---|---|---|
| today | `GET /case/{id}/ui` (case + view + preview + me) | `POST /case/{id}/autopilot {inputs, today}` · `POST /case/{id}/approve` · `POST /case/{id}/world` |
| journey | bundle | `POST /case/{id}/explain {record:false}` (no case write) |
| documents | bundle | `POST /case/{id}/documents {files}` · `POST …/documents/{doc}/confirm {accept}` · `POST …/documents/{doc}/replace {file}` |
| approvals | `GET /case/{id}/approvals` | `POST /case/{id}/approve` |
| deadlines | bundle | — |
| outreach | `GET /case/{id}/outreach?today` · `GET …/outreach/questions?kind` | `…/outreach/contacts`, `/research`, `/contacts/confirm`, `/draft` (no write), `/sent`, `/reply`, `/reply/confirm` |
| ledger | `GET /case/{id}/events` | — |
| ops | `GET /health` · `GET /harness` · `GET /audit/consistency` | — |

`GET /case/{id}/ui` is a **pure read**: it calls `tracking(record=False)` and `autopilot.preview()`; the case version
does not change and no approval is minted (pinned by `tests/test_ui.py`). `preview` returns the stop card the car
*would* show, so the Today screen renders a card before the first press. 6.1 extension: if the next step is a gate
whose PENDING approval already exists, preview returns that APPROVAL card (so a delegate or a reloaded page sees
"sign this" without driving).

## 3c. 6.3 routing & privacy (current)

- Router is **path-based**, matching the landing's links: `/app/home` (the stop card), `/app/vault`
  (documents), `/app/outreach`, `/app/settings/privacy`, `/app/journey`, `/app/approvals`,
  `/app/deadlines`, `/app/ledger`, `/app/ops`. `go(path)` = pushState + render; `a[data-go]`
  intercepts nav clicks. Unknown paths fall back to home.
- The served landing injects a bridge that rewrites its hash-router `/app/*` navigations to full
  page loads of this shell — do not remove it from `landing()` in `nansen/api/app.py`.
- Privacy view reads `case.consents.categories` (six purposes) + `retention_until`, and exposes the
  owner-only DSAR export (JSON download) and erase (confirm dialog) — both spine events.
- Visual language = the v3 landing's tokens (`app.css` header comment); keep new components inside
  that system (radius 4, raspberry primary, micro caps labels).

## 3b. 6.1.1 behaviour additions (already in `app.js`)

- **Busy feedback**: `runAction(fn, arg, src)` disables the originating submit/button while the round-trip runs
  (`button.busy`). Never fire two drives at once (`S.busy`).
- **Focus**: `afterRender()` moves focus (`tabindex=-1`, `preventScroll`) to the stop-card `h2` or the view `h1`,
  so screen readers land on the card after every render.
- **Toast** sits bottom-right and never covers the card's primary action.
- **Rehearsal rescue**: when a BLOCKED card's `need` mentions a deadline and the clock is past 2026-07-15, the card
  carries `data-action="setclock" data-date="2026-04-01"` ("Rehearsing? Set the clock…"). `ACTIONS.setclock` sets
  `S.today`, persists, and drives again. It only *offers* — the UI never sets the clock silently.
- **Sample fill**: the welcome create-form has `data-action="sample"` (fills the five student fields with the
  Layla sample). Keep it; Patient Null demos live.
- **Layout**: `#shell` is a `190px 1fr` grid; when the nav is hidden (signed out) `paintChrome` adds `.nonav`
  so `main` takes the full width. If you add states where the nav hides, keep the toggle.

## 4. Stop-card rendering rules (`stopHTML` in `app.js`)

```
INPUT     → FORMS[need[0]].html(case)  →  ▶  →  drive(FORMS[need[0]].read(fd, case))
UPLOAD    → need == ['visa_documents']  → checklist of the mission's list  → drive({visa_documents:[…]})
           title matches /HOLD/          → heldDocsHTML: each HOLD doc with its reading (confirm) and a replace form
           otherwise                     → filesFormHTML(need): one row per missing type → drive({files:[…]})
APPROVAL  → approvalCardHTML(stop.approval, live=true)  →  ✍ Sign → POST /approve → drive(S.lastInputs)
EXTERNAL  → need[0] == 'arrived'  → treated as INPUT (it is a fact the student knows)
           otherwise WORLD[need[0]] → tiny form → POST /world {event, payload} → drive({})
BLOCKED   → the need[] verbatim; preflight failures if the title says preflight; a clock hint if a deadline is named
DONE      → enrolment summary
```

Details that matter:

- **After signing, re-send the same inputs.** Some gated steps *consume* an input (`visa_book` ← `appointment_date`).
  `S.lastInputs` holds what was handed to the car on the drive that produced the card; the post-sign drive re-sends
  it. The planner ignores inputs it no longer needs, so this is always safe.
- **`need` is the contract, `title` is copy.** Match on `need[0]` (and kind) to choose a form; match on title only
  for the HOLD special-case (planner emits `need=[held types]`, so the types alone don't identify a hold).
- **`resume_hint` is for the agent, not the student.** When a card has no form yet, render the hint in a `<code>`
  block so the gap is visible instead of silent (see §9 for how to add the form).
- **Approval card shows `bound_paths`** (the exact facts), `bound_policy` (rule versions), `facts_hash`,
  `requested_by/at`, status. 6.1 added `bound_paths`, `status`, `requested_by` to the stop card's approval dict
  (`_approval_card` in `nansen/core/autopilot.py`), additive keys only.
- **Journey log** under the card lists every step of the drive with ✓/✗, the gate tag and the state after — the
  student sees the robot work; the agent sees where it stopped.

## 5. `inputs` key → form field mapping (the never-guess table)

| planner key | form fields | notes |
|---|---|---|
| `consents` | 4 checkboxes admissions/visa/finance/housing | unticked = not processed for that purpose |
| `certificate` | country (prefilled from `student.education_country` — a record fact), title, year, gpa_percent, subjects[] | robot classifies against anabin; never rounds |
| `field_of_interest` (+`degree_level`) | text + select any/BACHELOR/MASTER | builds the shortlist; UI never selects |
| `programme_id` | select from `case.programmes.shortlist` | empty shortlist → message, no free text |
| `language_profile` | german_level, german_test, english_level, english_test | blanks omitted (never "A1 by default") |
| `files` | table: type / language / certified / content | text content in the beta (F-22); type is the student's label |
| `translations` | *(no form yet — autopilot dispatches sworn translators automatically)* | add when translator uploads land |
| `amount_provided` (+`finance_type`) | number + select BLOCKED_ACCOUNT/SPONSOR/SCHOLARSHIP | shows `finance.amount_required` when known |
| `appointment_date` | date | consumed by the VISA gate (re-sent after signing) |
| `visa_documents` | checklist of the mission's dossier list + "other" | checked against `pre_arrival.CHECKLIST` |
| `budget` | *(no form — planner defaults 500 for housing_search; make it a field when housing UX grows)* | |
| `housing_choice` | select from `case.housing.options` + contract_start | type/provider copied from the chosen option |
| `travel` | origin, destination, arrival_date | |
| `arrived` (+`arrival_date`) | date (defaults to the clock — presentation default, still submitted by the student) | rendered from an EXTERNAL card |
| `move_in_date` | date | the Wohnungsgeberbestätigung date |
| `insurance` | provider, policy_number | travel cover is refused by the robot, not the UI |

World events (`POST /case/{id}/world`), keyed by the EXTERNAL card's `need[0]`:

| need | event | payload |
|---|---|---|
| `uniassist.decided` | `uniassist.decided` | `{decision: FORWARDED\|VPD_ISSUED\|REJECTED_FORMAL}` |
| `vpd.issued` | `vpd.issued` | `{}` |
| `admission.decided` | `admission.decided` | `{decision: ADMITTED\|CONDITIONAL\|REJECTED, conditions[], reason}` |
| `visa.granted` | `visa.decided` | `{decision: GRANTED\|REFUSED, expiry, refusal_reason}` |
| `permit.issued` | `permit.issued` | `{}` |
| `first_day` | `firstday.reached` | `{}` |
| `study.activated` | `study.activated` | `{}` |

A refusal reported through `/world` is **recorded, not skipped**: the service runs the same method a portal webhook
would, `ok:false` comes back with the reason, and the next drive shows a BLOCKED card ("Admission rejected", "Visa
refused", "uni-assist rejected the file on formal grounds") — never "waiting" over a letter that already said no.
Every report also lands a `world.reported` ledger row with `basis.reported_by` = the key's identity.

## 6. Copy & tone

- Second person, present tense, one sentence per idea. "Tell me about your school-leaving certificate", not
  "Qualification data entry".
- Name the actor honestly: **the robot** (deterministic floor), **the AI** (proposes, never decides), **the spine**
  (refuses), **you** (sign, confirm), **the world** (uni-assist, the university, the mission, the Ausländerbehörde).
- Every refusal is shown verbatim with its rule id (`R-ACTOR`, `R-AI-ADVISORY`, `LIFECYCLE`, …). Never translate a
  spine refusal into "something went wrong".
- Money and deadlines are printed from the record (`finance.amount_required`, `deadlines[].due_date`) — never typed
  into copy. If a number appears in UI copy, it must be interpolated from the case or a policy row.
- Toasts: `N steps · FROM → TO · stop: KIND — title`. Red when BLOCKED.

## 7. Accessibility & performance

- Semantic HTML: `<main aria-live="polite">`, `<form>` per action, `<label>` per field, `role="status"` toast,
  focus stays on the card after re-render (the card is the first section under the progress strip).
- Colour is never the only signal: every kind has an icon + uppercase word (`✍ APPROVAL — YOUR SIGNATURE`).
- No framework, no build step, no CDN: `index.html` + `app.css` (96 lines) + `app.js` (~540 lines) served by
  FastAPI; works offline once loaded except for API calls. Mobile: nav collapses to a horizontal strip at 760px.
- One round-trip per screen (`/case/{id}/ui`), plus one per action. No polling.

## 8. Security posture (prototype-honest)

- Bearer key in `localStorage`; keys are minted in process memory (a restart invalidates them; the UI signs you out
  on 401 and says so). Magic-link login + SQLite key store is beta W3 (`docs/beta/BETA_PLAN.md`).
- The UI never sends `actor`/`by`; the server stamps identity from the key.
- Static assets are served from an allow-list (`app.js`, `app.css`); path traversal returns 404.
- Admin key unlocks Ops and any case; the UI shows a red pill so you always know you are admin.

## 9. Hand-off checklist for the extending agent

1. **Adding a new stop card form:** the planner emits `need=[key]` → add `FORMS[key] = {html(case), read(fd, case)}`.
   `read` must return `{key: value}` shaped exactly like `AutopilotIn.inputs` (see `docs/harness/AUTOPILOT.md`
   §inputs). Then add a row to §5 above and a step to `test_clickthrough_to_active_student…` in `tests/test_ui.py`.
   The test `test_ui_assets_are_served_without_a_build_step` greps `FORMS` keys against `_NEVER_GUESS` — keep them
   two-space-indented `key: {` entries.
2. **Adding a new world event:** `WorldService.EVENTS` (event → label + required payload keys) + the branch in
   `record()` + a `WORLD[need]` entry in `app.js`. Provenance row comes free.
3. **Adding a screen:** `VIEWS.name = async () => html` + a nav link with `data-view`. Read through the bundle when
   you can; add a JSON route in `app.py` only when the bundle lacks the data. Keep `GET` routes pure.
4. **Never** call a model from the UI, never compute eligibility/route/money/deadlines in JS, never pre-fill a fact
   the record lacks, never render a Sign/Confirm control for a non-owner, never hide a 409.
5. **Run:** `pip install fastapi uvicorn httpx python-multipart openpyxl` → `NANSEN_READER=stub python3 -m pytest -q`
   (395 tests) → `NANSEN_READER=stub NANSEN_ADMIN_KEY=… uvicorn nansen.api.app:app --host 0.0.0.0 --port 8000` →
   open `/app`. Browser smoke test used for this build: Playwright/Chromium, whole 21-card path + delegate + ops +
   390px viewport, zero console errors.
6. **Style tokens** live at the top of `app.css` (`--input`, `--upload`, `--approval`, `--external`, `--blocked`,
   `--done`). Change a colour there, nowhere else.
7. **Beta alignment (W3–5):** the planned HTMX version is this same page with the fetch calls swapped for
   `hx-post`/`hx-target` on the same routes; the route contracts in §3 are the stable surface. Do not fork the
   contract for the HTMX version.

## 10. Known limits (F-23)

- Files are text (`content`), not bytes; no drag-and-drop, no OCR (F-22 / beta W4 encrypted uploads + pdftotext).
- No form yet for `translations` or `budget` (planner handles both without input in the beta path).
- No push/e-mail when an EXTERNAL card is waiting; the daily e-mail is beta W5.
- Keys in memory; no magic-link login; one browser = one key.
- Outreach research posts `{urls:[…]}` / `{pages:[…]}`; the confirm-contacts checklist reads `proposals.contacts`
  and is untested against a live research result in the UI (API path is covered by `tests/test_outreach.py`).
- The Ops harness table renders `harness_for(name).health()` keys (`reader/model/calls/fallbacks/threshold`); it
  degrades to blanks if the shape changes.
