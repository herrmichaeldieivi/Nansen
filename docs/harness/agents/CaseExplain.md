# TrackingAgent + CaseManagerAgent — harnessed (Build 4.8)

**Task:** `case.explain` (two modes: `status`, `transition`) · **Prompt version:** `2026.09.8` · **Chair type:** *explains* (both) — **read-only**

## In one breath

The lifecycle table (`nansen/core/lifecycle.py`, 34 states, versioned by content hash `lifecycle:<sha12>`) knows where a case is and what can happen next. The two agents put that into words for the student. Neither may move a state, promise a date, claim an outcome the state does not hold, or cite an id it was not shown. A poll costs nothing; asking a question writes exactly one ledger line (`case.explained`) with the provenance.

## The deterministic slice — `lifecycle.explain_slice(state, facts)`

Pure function over the table: `state_id`, index/progress, `outgoing` transitions (id `transition:<event>-><to>`, actor, evidence, deadline kind, documents, required facts, **missing facts given the case**, failures, recovery, escalation), `main_next` (first forward transition), `next_agents`, `lifecycle_version`. These ids are the only citable ids.

## Mode `status` — TrackingAgent (`ApplicationService.tracking`)

**Floor** (unchanged legacy view + new): unified stage/progress; the slice; `CASE_DEADLINE_OVERDUE` WARN / `CASE_DEADLINE_SOON` INFO (≤14 days) per case deadline (`document_ref = deadline:<id>`); `CASE_STALE` WARN when nothing changed for >21 days (never on `ACTIVE_STUDENT`). WARN codes join `attention`.

**Voice**: sees `{state, last_event, next, alternatives(≤6), deadlines, flags, question, today}` — never the ledger, approvals, other cases. ≤120 words: where, what happened last, what happens next and **who acts**, and the answer to the student's question *only if the state can answer it* (`CASE_QUESTION_UNANSWERABLE` INFO otherwise).

## Mode `transition` — CaseManagerAgent (`PlatformService.explain_transition`, dry run)

The state machine's `step()` runs first and is final: **moved / held / paused / observed**. Only with `explain=True` is the voice called (spine transitions stay free). Floor: `CASE_PAUSED_MISSING_FACTS` WARN, `CASE_EVENT_OUT_OF_ORDER` WARN. Voice sees the event, outcome, from/to/expected states, missing facts, the transition spec — and explains why and who acts next. The AI cannot unpause: wording about "moving on" changes nothing; the result is still `NEEDS_INPUT` with `missing`.

## The vetoes (`nansen/agents/case_voice.py`, regex, no model)

| status | fires when |
|---|---|
| `rejected:asserts_other_state` | an UPPER_SNAKE lifecycle state outside {current, targets, expected} is in the text |
| `rejected:asserts_outcome_not_in_state` | "admitted / granted / enrolled / rejected" asserted as done while the state says otherwise (conditional/negated phrasing is allowed) |
| `rejected:states_date_not_in_input` | a calendar date (ISO, "3 October 2026", "Oct 3") not among the given deadlines / last event / today / known dates |
| `rejected:estimates_duration` | "4-6 weeks", "within a few days", "2 months" |
| `unverified:does_not_cite_state|transition` | kept, but the anchor id is not cited |
| `unverified` | kept; `needs_human` or no citations |

Rule 7 still strips invented ids (`uncited`) and sets `needs_human`; rule 3b still downgrades sub-threshold AI BLOCKs.

## Spine + API
- `ApplicationService.tracking(case_id, question="", today=None, record=True)` → `{view, status, explanation, explanation_status}`; writes `case.explained` with basis `{engine: lifecycle-table, state, lifecycle_version, question, reader, confidence, needs_human, explanation_status, cited, floor, prompt_version}`; `record=False` writes nothing.
- `PlatformService.explain_transition(case_id, event, payload, today, record)` → `{dry_run, outcome, would_move_to, missing, next_actions, explanation, …}`; **nothing applied**; basis adds `event, outcome, would_move_to`.
- API v0.8.0: `POST /case/{id}/explain`, `POST /case/{id}/what-if` — owner / delegate / admin, case-scoped (401/403 as elsewhere).

## Tests — `tests/test_harness_case.py` (31) + `tests/test_api.py::test_explain_and_what_if_are_read_only_and_scoped`
slice ×1 · veto unit ×10 · status ×12 (legacy view unchanged, floor deadlines/stale, narrated+cited, four overreaches emptied, given dates allowed, invented ids, AI cannot clear floor + low-confidence, garbage/outage) · transition ×5 (no flag = no call, moved, paused/held, overreach, admitted allowed on move to ADMISSION) · spine ×2 (one ledger line, `record=False` free; what-if dry run).

## Demo
`python3 -m demo.demo_harness_case`

## Known limits (→ FOLLOW_UP F-15)
- Date veto reads English month names only; German ("3. Oktober") passes to the prompt.
- Outcome veto has a 4-word negation window; "your visa — believe it or not — was granted" would slip.
- `CASE_QUESTION_UNANSWERABLE` is prompt-side; the floor cannot tell whether a question was answered.
- `explain_transition` exposes `explain=True` on CaseManagerAgent only through the service; spine transitions never call the model (by design; keep it so).

## Changelog
- **2026.09.8** — both agents harnessed on `case.explain`; `explain_slice` + `lifecycle_version`; `case_voice` vetoes; `/explain` + `/what-if`.
