# FinanceAgent — README (Build 4.12, harnessed · narrates only)

| | |
|---|---|
| Module | `nansen/agents/pre_arrival.py` (mixin `Narrates` from `nansen/agents/narrate.py`) |
| Harness task | `status.narrate` (mode `finance`) |
| Chair type | counts — **the model never decides** |
| Robot floor | required vs provided against `money:BLOCKED_ACCOUNT_STUDY@v` (€11,904 / €992 pm) → `CONFIRMED` / `PENDING` / `INSUFFICIENT` + gap |
| Receipt id · citable | `finance:FIN-… · money:BLOCKED_ACCOUNT_STUDY@v` |
| Outcomes the voice may assert | none |
| Full documentation | [`docs/harness/agents/StatusNarrate.md`](../../docs/harness/agents/StatusNarrate.md) |
| Tests | `tests/test_harness_narrate.py` (12, shared by the twelve 4.12 chairs) · floor pins in `tests/test_agents.py -k Finance` |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_narrate.py` |

## The three layers

1. **Robot floor** — unchanged since before 4.12: required vs provided against `money:BLOCKED_ACCOUNT_STUDY@v` (€11,904 / €992 pm) → `CONFIRMED` / `PENDING` / `INSUFFICIENT` + gap. Same `success`, `status`, `data` keys and `next_events` with or without a model; the legacy pins in `tests/test_agents.py` did not move.
2. **AI voice** (advisory, runs *after* the decision on a copy of the receipt) — reads the finance record: required, provided, gap, monthly, status and says what it means in ≤120 words of B1 English, citing the receipt id. Attached as `data["narration"]` (`explanation`, `explanation_status`, `explanation_cites`, `reader`, `confidence`, `needs_human`, `provenance`, `advisory: True`, `confirmed: False`). Withheld (status kept) if it: states **any** number not on the receipt · directs the student to pay / transfer / refund / retry / submit / withdraw / cancel / sign / register / book / move / extend / delete / revoke · asserts or promises an outcome the receipt does not show · names another lifecycle state · quotes a date not on the receipt · estimates a duration. An id it was not shown is stripped (`uncited`, `needs_human`, `unverified`). Model unavailable ⇒ `reader: none`, status `none`, receipt untouched.
3. **Human** — the student reads it; staff see `needs_human` / `unverified` in the ledger `basis.narration`. There is nothing to confirm: a voice is text, and R-AI-ADVISORY rejects any attempt to mark a `*.voice` record confirmed or to copy its text onto a fact.

## What the AI can never do here

- the sufficiency verdict, the required amount, any visa promise.
- See the case (only the receipt + the ids listed above), cite an id it was not shown, or act without provenance (`reader`, `prompt_version`, `confidence`, `explanation_status`, `cited` in every event `basis.narration`).
- Run when silenced: payload `narrate=False`, `NANSEN_NARRATE=0`, or `service.narrate = False`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_narrate.py
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_narrate.py
```
