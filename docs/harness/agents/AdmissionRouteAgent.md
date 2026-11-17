# AdmissionRouteAgent — harnessed (Build 4.5)

**Task:** `route.explain` · **Prompt version:** `2026.09.5` · **Chair type:** *explains* (robot decides; AI narrates)

## In one breath

The route engine (`nansen/core/route_engine.py`) decides verdict, application route, procedure and the first steps. The AI answers three questions in ≤120 plain words — *why this route and not the obvious alternative · what to do first · what could change it* — and must cite the engine's `rule_id`. Invented citations are stripped (kernel rule 7). An explanation that *recommends* a different route is emptied before the student sees it. The ROUTE approval gate is not touched: the model never sees it, never signs it, and the confirmed record carries the engine's decision only.

## Three layers

**Floor** — `_decide` (unchanged engine call: `decide()` for a certificate bundle, `from_hzb()` for a prior assessment) + `_steps` (unchanged first-steps list). Floor findings: `ROUTE_LOW_CONFIDENCE` WARN when the engine's own confidence is `low`; `ROUTE_HAS_CONDITIONS` INFO when the decision lists conditions.

**Voice (AI, advisory)** — `route.explain` returns `explanation` + `cited_rules` + optional findings `ROUTE_CONDITION_UNMET` (WARN), `ROUTE_STEP_ORDER` (INFO). It sees `{engine_decision, programme_flags, profile.education_country, first_steps, citable_ids}` — never the case id, approvals, or other programmes.

**Human** — the student sees the explanation only when `explanation_status == "ok"`; the ROUTE gate still requires their signature on the engine's facts (`route.proposal.verdict`, `route.proposal.application_route`, `qualification.hzb_category`, `programmes.selected.programme_id`) bound to the `anabin_rules` version.

## Citable ids

`[decision.rule_id, "programme:<programme_id>"]`. Citing only the programme id is `unverified:does_not_cite_decision_rule` — the *decision* must be cited.

## Status ladder

| `explanation_status` | Meaning | Student sees it? |
|---|---|---|
| `none` | model off / garbage / outage | — |
| `ok` | cites the decision rule; recommends no other route; confidence ≥ threshold | ✅ |
| `unverified` | no surviving citation, or below threshold | ❌ staff |
| `unverified:does_not_cite_decision_rule` | real id, wrong one | ❌ staff |
| `rejected:names_other_route` | recommends another route ("you should apply via the portal directly", "skip uni-assist") | ❌ emptied |

**Naming vs recommending.** "Uni-assist, *not the university portal*" is a good explanation and passes. "You *should apply via* the portal *directly*" is a recommendation and is rejected. The veto is a directive-verb-within-60-chars-of-a-route-word regex (`_voice`), with two allowances: Studienkolleg and Hochschulstart explanations may mention uni-assist because the engine's own steps do (it is the channel, not a rival route).

## Ledger

`route.proposed` basis: `{engine: "AdmissionRouteEngine", rule_id, reader, confidence, needs_human, explanation_status, cited, prompt_version}`. `route.proposal` carries `explanation`, `explanation_status`, `explanation_cites` alongside the engine decision. `route.confirmed` (written by `confirm_route` under the gate) does **not** carry the explanation — the signed record is the engine's.

## Tests — `tests/test_harness_route.py` (18)

floor ×3 · voice ×2 · cite-or-be-silent ×4 · never-decides ×2 · degrade ×4 · spine ×3 (proposal provenance, rejected text never reaches the proposal, gate binds + invalidates on `anabin_rules` drift exactly as in Build 3).

## Demo

`python3 -m demo.demo_harness_route`

## Known limits (→ FOLLOW_UP F-12)

- Route-word veto is lexical; a paraphrase ("just go to the TU site") passes the veto and relies on rule 7 + templated UI copy.
- `ROUTE_CONDITION_UNMET` only ever comes from the model; the floor does not evaluate conditions against facts.
- `from_hzb` rule ids (`hzb:<category>`) are synthetic — when the route table gets ids of its own, `_citable` should add them.

## Changelog
- **2026.09.5** — harnessed: `route.explain`, citable ids, naming-vs-recommending veto, proposal/basis provenance; gate untouched.
