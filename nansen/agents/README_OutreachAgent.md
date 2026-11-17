# OutreachAgent — README (Build 5.0, harnessed · proposes + drafts, never sends)

| | |
|---|---|
| Module | `nansen/agents/outreach.py` · fetcher `nansen/agents/outreach_fetch.py` · service `nansen/services/outreach.py` |
| Harness task | `outreach.assist` (modes `research` · `draft` · `classify`) |
| Chair type | the student's CRM — **the model never sends, never writes the book** |
| Rules | `nansen/data/outreach_rules.json` v2026.09.0 (`rule:outreach.<key>@v`): follow-up 7 d, park after 3, one thread per programme, 180/90-word caps, DE-formal default, never-claim list, reply classes, contact kinds, question sets |
| Full documentation | [`docs/harness/agents/OutreachAgent.md`](../../docs/harness/agents/OutreachAgent.md) |
| Tests | `tests/test_outreach.py` (8) |
| Demo | `PYTHONPATH=. python3 demo/demo_outreach.py` |

## The three layers

1. **Robot floor** — contact book + thread log on the case (`outreach.*`), the follow-up clock (NEW / WAITING / DUE / ANSWERED / PARKED), parallel-thread warning, default questions filled from case facts only (unknown facts stay `[placeholder]`).
2. **AI** (advisory) — *research*: proposes people from page text, address must be on the page; *draft*: ONE mail, ONE question, contact's language, within the cap, no claims / invented numbers / dates; *classify*: proposes reply class + summary + referral + deadline + documents, referral address must be in the reply. Withheld statuses: `rejected:claims_outcome`, `rejected:states_number_not_in_input`, `rejected:states_date_not_in_input`, `rejected:wrong_language`, `rejected:over_word_cap`, `rejected:question_missing`, `blocked:floor`; `UNCLEAR` + `needs_human` for an unknown class.
3. **Human** — sends from their own mail client (`mark_sent` records subject + word count + hash), confirms contacts / classes / referrals (owner-only, R-AI-ADVISORY), corrects any class, may ignore the clock.

## What the AI can never do here

- Send, or write `outreach.contacts` / `outreach.threads` (owner-only in the spine; reply text never stored).
- Invent a person or an address; promise an outcome; add a second question; nag a parked thread.
- See the case beyond the facts handed to it (name, nationality, HZB category, programme row, chosen question).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_outreach.py
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_outreach.py
```
