# Build 5.0 — OutreachAgent: the student's CRM (`outreach.assist`)

**Agent:** OutreachAgent (30th chair) · **Task id:** `outreach.assist` · **Prompt version:** `2026.09.13` · **Chair type:** proposes + drafts (never sends)
**Code:** `nansen/agents/outreach.py` · `nansen/agents/outreach_fetch.py` (read-only page fetcher) · `nansen/services/outreach.py` · `nansen/data/outreach_rules.json` v2026.09.0 · `nansen/core/case.py` `OutreachState` · `nansen/core/invariants.py` (R-AI-ADVISORY outreach clause) · `nansen/api/app.py` 9 endpoints under `/case/{id}/outreach*`
**Tests:** `tests/test_outreach.py` (8) · **Demo:** `PYTHONPATH=. python3 demo/demo_outreach.py`

---

## 1. In plain words

This is the workflow Patient Null does by hand today:

1. research universities for the programme → find the *people* (admissions office, course coordinator, international office)
2. write to a list of them
3. keep contacts + every reply in a CRM-like sheet
4. follow up without nagging, remember who said what, act on referrals

The chair splits it the same way as every other one in the building:

| Layer | Who | What |
|---|---|---|
| **Robot floor** | code + `outreach_rules.json` | the **contact book** and the **thread log** on the case; the **clock** (follow-up due after 7 days, park after 3 unanswered touches, one open thread per programme); default **question sets** per contact kind, filled from case facts only (unknown facts stay `[placeholder]`, never guessed) |
| **AI eyes** | `outreach.assist` | **research** — proposes contacts from a page's text (an address must appear verbatim on the page or it is dropped); **draft** — writes ONE e-mail (first touch ≤180 words, follow-up ≤90), in the contact's language, with the ONE question the student picked; **classify** — reads a pasted reply and proposes a class + summary + referred contact + deadline + documents asked for |
| **Human** | the student | **sends every mail from their own mail client** (there is no SMTP/IMAP path in the module — tested); confirms proposed contacts, reply classes and referrals; can correct any class; can override the clock by simply sending |

## 2. What the AI can never do here

- **Send.** `mark_sent` records that *the student* sent; the record keeps subject, word count and a hash — never the body.
- **Write the book or the log.** R-AI-ADVISORY clause: only `student:{owner}` may change `outreach.contacts` / `outreach.threads`; every contact must be `confirmed_by` the owner; every reply must be `confirmed_by` the owner; reply text is never stored on the record (hash only).
- **Invent a person.** Research proposals whose address is not on the page are dropped with the reason; referral addresses not in the reply are dropped with `OUTREACH_REFERRAL_NOT_IN_REPLY`.
- **Promise or claim.** Draft veto `rejected:claims_outcome` on admitted / guaranteed / exempt / waived / scholarship awarded (a *question* — "would I be exempt…?" — is allowed).
- **Make up a number or date** (`rejected:states_number_not_in_input`, `rejected:states_date_not_in_input`), write in the wrong language (`rejected:wrong_language`), exceed the cap (`rejected:over_word_cap`), or drop the question (`rejected:question_missing`).
- **Nag.** Follow-up before the clock says due ⇒ `OUTREACH_TOO_EARLY` (WARN, draft still produced — the student decides); parked thread ⇒ `OUTREACH_PARKED` BLOCK, no draft.
- **Guess a class.** Outside the enum ⇒ `UNCLEAR` + `needs_human`. Auto-reply markers are a floor rule (works with the model down).

## 3. Data (edit the file, never the code)

`outreach_rules.json` — `followup_days` 7 · `max_touches` 3 · `quiet_hours_local` 08–18 Berlin (informational for the UI) · `one_thread_per_programme` · `max_words_first_email` 180 · `max_words_followup` 90 · `language_default` DE_FORMAL (EN if the programme is English-taught or the contact wrote in English — the contact's own language wins) · `never_claim` · `reply_classes` ANSWERED / REFERRED / NEEDS_INFO / AUTO_REPLY / DECLINED / UNCLEAR · `contact_kinds` · `question_sets` per kind. Every number here is a *policy choice*, cited as `rule:outreach.<key>@<version>`; `policy_versions()` now has 9 keys.

## 4. Case record

```
outreach.contacts[]  {contact_id, name, email, kind, role, university, language, source_url, notes, confirmed, confirmed_by, added_at, origin: student|research|referral}
outreach.threads[]   {thread_id, contact_id, university, programme_id, question, opened_at,
                      touches[{sent_at, subject, words, body_sha256, draft_status, by}],
                      replies[{received_at, class, summary, text_sha256, deadline, documents, confirmed_by, confirmed_at, corrected}]}
outreach.proposals   {contacts[], contacts_reading, reply{…, reading}}   ← model output, never a record
outreach.rules_version
```

Events (all ledger-only, lifecycle untouched): `outreach.researched`, `outreach.contact_added`, `outreach.contacts_confirmed`, `outreach.sent`, `outreach.reply_read`, `outreach.reply_confirmed`, `outreach.reviewed`. Provenance in `basis` (`reader`, `confidence`, `needs_human`, `proposed_class`, `prompt_version`).

## 5. API

| | |
|---|---|
| `GET  /case/{id}/outreach?today=` | the board: threads with clock status, `due`, `parked`, `next_actions`, contacts, proposals |
| `GET  /case/{id}/outreach/questions?kind=` | default questions for a contact kind, filled from case facts |
| `POST /case/{id}/outreach/contacts` (owner) | type a contact in |
| `POST /case/{id}/outreach/research` | `{pages:[{url,text}]}` and/or `{urls:[…]}` (fetched read-only, 5 max, 400 kB) → proposals |
| `POST /case/{id}/outreach/contacts/confirm` (owner) | `{emails, corrections}` → book |
| `POST /case/{id}/outreach/draft` | `{contact_id, question, thread_id?, attachments?, today?, programme?}` → draft (writes nothing) |
| `POST /case/{id}/outreach/sent` (owner) | `{contact_id, question, subject, body, thread_id?, sent_at?}` → touch on the thread |
| `POST /case/{id}/outreach/reply` | `{thread_id, reply_text, received_at?}` → proposal |
| `POST /case/{id}/outreach/reply/confirm` (owner) | `{thread_id, reply_class?, summary?, add_referred_contact?}` → record |

## 6. Graceful degrade

Model down: research still lists every address on the page as an unnamed candidate (the student names it on confirm); draft returns `status: none` with an empty body (the student writes it); classify returns no class except the floor's `AUTO_REPLY`; the clock, the board and every confirmation work unchanged.

## 7. Known limits → F-20

- The fetcher is a dumb GET: JS-rendered staff directories come back empty (paste the text instead). No search engine — you still find the *pages*; the chair finds the *people* on them.
- Language detection is marker-based; a mixed DE/EN mail may be mis-vetoed. Numbers written as words pass the number veto.
- One thread per (programme | university) is a WARN, not a BLOCK — the playbook, not the law.
- No calendar/notification integration: `due` is computed on read; the UI has to show it.
