# Build 6.0 — Autopilot: one button

**Status:** SHIPPED · `nansen/core/autopilot.py` (planner + runner) · `nansen/services/autopilot.py` · API `POST /case/{id}/autopilot`, `POST /case/{id}/autopilot/preview` · tests `tests/test_autopilot.py` (8) · demo `demo/demo_autopilot.py`

## The one-paragraph version

Until now Nansen was a very good filing cabinet with 30 clerks, 5 signature desks and 45 doors. To move a case a
human (you, the solo dev; later the student) had to know which door to knock on next. **Autopilot is the one button.**
Press it and the case drives itself along the lifecycle — clerks work, agents ring each other through the switchboard,
events land on the spine — until it reaches a place where a *human* or *the outside world* must act. There it stops
and hands over a **stop card**: *sign this*, *upload that*, *tell me this fact*, or *uni-assist has to answer first*.
It never drives through a level crossing, and it never invents a fact to keep moving.

## Vocabulary

| Word | Metaphor | In code |
|---|---|---|
| **drive** | press the button | `AutopilotService.drive(case_id, inputs, approver, today)` |
| **planner** | the map-reader: "given where we are, what is the next thing?" | `plan(case, inputs, today) -> Step | Stop` — **pure**, no IO, no model |
| **step** | one stretch of road the car may drive alone | `Step(service, method, args, gate)` = one existing service call |
| **stop card** | the card the passenger gets at a crossing | `Stop(kind, title, detail, need, approval, next_step, resume_hint)` |
| **crossing** | the five approval gates | `Step.gate ∈ {ROUTE, PAYMENT, SUBMISSION, VISA, ENROLMENT}` |
| **inputs** | what the passenger hands over for *this* drive | `inputs={"certificate": …, "files": […], …}` — consumed once by the service that writes it |
| **journey** | the trip log | `result.journey` + ledger `basis.journey` |

### Stop kinds

| Kind | Who has to act | Examples |
|---|---|---|
| `INPUT` | the student — a fact only they know | consent, certificate, field of study, programme pick, language levels, blocked-account amount, appointment date, housing choice, travel, move-in date, insurance |
| `UPLOAD` | the student — documents | the vault checklist, a HOLD to resolve, the visa file |
| `APPROVAL` | the owner — a signature | the five gates; the card carries the `approval_id`, `facts_hash`, `bound_policy` |
| `EXTERNAL` | the world | uni-assist decision, university decision, visa decision, permit issue, "you landed", first day, activation |
| `BLOCKED` | a human must look | unknown certificate, QC failure, admission rejected, spine refusal, no planner rule, step budget, no-progress guard |
| `DONE` | nobody | `ACTIVE_STUDENT` |

## How a gate works on autopilot (two-phase, no shortcuts)

1. The planner reaches a gated step. The runner calls the normal service method with a **declining approver**.
2. `ServiceBase._gated` mints the approval **PENDING** (spine-issued, facts + policy versions bound), the approver declines, the service returns `declined by approver` + `approval_id`.
3. The car stops with an `APPROVAL` card carrying that id.
4. The owner signs it with `POST /case/{id}/approve` (owner key only — delegates get 403) or `CaseStore.approve`.
5. Next drive: `_gated` finds an **APPROVED** approval for the *same op, same facts hash, same summary* and executes on it — the spine still checks drift at execution. If facts moved, the approval is invalidated and the car stops again with the delta. No duplicate approvals are minted for the same facts (a PENDING one is re-offered).
6. In-process (owner key + `sign=true`, or a Python `approver`), the gates met on the drive are signed as they are reached — same spine path, same binding, same ledger rows.

This is the first change to `_gated` since 3.x, and it is strictly additive: a hand-driven case behaves exactly as before (377 → 385 tests, none changed).

## What the planner will never do

- **Invent a fact.** `_NEVER_GUESS` lists what must come from the student. No default deadline, no default amount, no default programme, no default insurance. The only defaults the car uses are the ones the services already source from versioned policy (fees from `money_facts`, semester start from the catalogue).
- **Select for the student.** Shortlist → `INPUT` card with the options; the click is theirs.
- **Clear a floor BLOCK.** `Unknown certificate` ⇒ `BLOCKED`, case untouched (`PROSPECT`, `hzb_category == ""`).
- **Drive through a lifecycle hold.** A `SpineRejected` is caught, shown in the card, and the drive ends — never retried blindly.
- **Loop.** Step budget (default 40, API max 60) and a no-progress guard (same non-gate step twice with no state change ⇒ `BLOCKED`).
- **Call a model.** The file imports nothing from the harness. Every AI reading still happens inside the agents the services run, under their own leashes.

## What lands on the ledger

One row per drive, actor `svc:autopilot`, event `autopilot.drove`, **empty patch** (a drive writes no fact of its own):

```json
"basis": {"autopilot_version": "2026.09.0", "from": "PROSPECT", "to": "QUALIFICATION_ASSESSED", "steps": 1,
          "journey": [{"step": "EligibilityService.assess", "gate": "", "ok": true, "state_after": "QUALIFICATION_ASSESSED", "stop": null, "error": null}],
          "stop": {"kind": "INPUT", "title": "What do you want to study?", "need": ["field_of_interest"], "approval_id": ""},
          "policy_versions": {"anabin_rules": "2026.09.1", "money_facts": "2026.09.1", "…": "…", "agent_graph": "2026.09.0"},
          "driven_at": "2026-09-13T…"}
```

Every step in the journey is *also* its own normal event with its own basis (readings, calls, narration) — the drive row is the index, not a copy. `record=False` (and `/preview`) write nothing.

## The road, as the planner sees it

```
consent → certificate → shortlist → pick → language → classify → [ROUTE] →
checklist → uploads → QC → translate → (fee [PAYMENT]) → preflight → cascade → VPD request →
uni-assist [SUBMISSION] → review → ⏳ uni-assist → university preflight → portal [SUBMISSION] → ⏳ university →
downstream cascade → funding → mission → appointment [VISA] → fee [PAYMENT] → file [VISA] → ⏳ mission →
housing options → choice → travel → ⏳ landing → Anmeldung → insurance → permit → ⏳ Ausländerbehörde →
semester fee [PAYMENT] → [ENROLMENT] → courses → orientation → services → ⏳ first day → ⏳ activation → ★
```

Route-specific branches: `DIRECT`/`HOCHSCHULSTART` skip uni-assist and go to the portal (waiting for a VPD if the programme needs one); `STUDIENKOLLEG` stops `BLOCKED` at submission (no portal path yet). The residence-permit application happens from `INSURANCE_ACTIVE` because the lifecycle only accepts `permit.applied` from `ANMELDUNG`/`INSURANCE_ACTIVE`.

## API

```
POST /case/{id}/autopilot          {inputs, today?, sign?, max_steps?}   any case key (sign=true needs the owner key)
POST /case/{id}/autopilot/preview  {inputs, today?}                      pure: what would run next / which card
POST /case/{id}/approve            {approval_id}                         owner signs a card
```

`inputs` keys: `consents, certificate, field_of_interest, degree_level, programme_id, language_profile, files, translations,
amount_provided, finance_type, appointment_date, visa_documents, budget, housing_choice, travel, arrived, arrival_date,
move_in_date, insurance`.

## Side change: `documents.preflight.for_university`

`DocumentService.preflight` now records which gate a run was for (`for_university`, `today`). Before, the record could not tell a submission-start preflight from a university-gate one; the planner needed the fact, so the service writes it. Additive.

## 6.1 additions (the UI build)

- The stop card's `approval` now also carries `bound_paths` (the exact facts), `status` and `requested_by` — additive.
- `preview()` returns the pending APPROVAL card when the next step is a gate whose approval is already PENDING (still a pure read).
- 6.1.1: the SUBMISSION gate is never minted over an un-run preflight (`VPD_REQUESTED` / `APPLICATION_READY` guards run `DocumentService.preflight` first; preflight checks `fee_paid`, so the fee gate still precedes it). A passed deadline therefore stops the car with a BLOCKED preflight card before any submission signature.
- 6.1.1: `CaseStore._drift` treats *absent at sign* == *bound as null at mint* (no spurious invalidation); a fact that appears or disappears still invalidates.
- Refusals reported by the world are BLOCKs, never waits: `admission.status == REJECT`, `submissions.ua.status == REJECTED_FORMAL`,
  `visa.status in (REJECTED, REFUSED)` → `Stop(BLOCKED, …, need=["counsellor"])`.
- The world answers through `POST /case/{id}/world` (`WorldService`, `svc:world`): same service methods as before, plus a
  `world.reported` provenance row. The UI's EXTERNAL cards post there; see `docs/ui/UX.md` §5.

## Known limits (→ FOLLOW_UP F-22)

- The planner is a hand-written decision list over lifecycle states, not derived from `TRANSITIONS`. When a transition changes, the planner must be edited (the no-rule `BLOCKED` card makes the gap visible rather than silent).
- `STUDIENKOLLEG` has no submission path; `HOCHSCHULSTART` reuses the portal path.
- No planner rule consumes the outreach board (e.g. "you have 2 replies due") — the CRM stays a side desk.
- The stop card is a data structure; the daily "today" e-mail / UI (beta plan W3–5) should render it.
- No "undo": the drive is a sequence of ordinary events; reversing one is a human act, as before.
- Documents are handed over as vault dicts (`files`), not bytes; OCR/upload plumbing is still the beta plan's job.
