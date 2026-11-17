# Build 5.1 — Agents calling agents: the switchboard, not the phone book

**Status:** SHIPPED · `nansen/core/dispatch.py` · graph `nansen/data/agent_graph.json` v2026.09.0 · tests `tests/test_dispatch.py` (8) · demo `demo/demo_dispatch.py`

## The one-paragraph version

Before 5.1, each agent was a clerk in a closed office: it answered only with what was slid under its door. If
DeadlineManager was not told the admission route, it silently assumed `UNI_ASSIST`. Now a clerk can pick up the phone
and ask a colleague — **but the phone goes through a switchboard**. The switchboard (the *dispatcher*) owns the only
directory, and the directory is a versioned data file. It connects a call only if that exact caller→callee line is
listed, never connects anyone to Payment or Privacy, hangs up on loops, cuts the line after three hops or eight calls,
and writes every attempt — connected or refused — on the same receipt the student already sees. No agent ever holds
another agent's number.

## Vocabulary

| Word | Metaphor | In code |
|---|---|---|
| **ask** | pick up the phone | `ctx.ask(callee, payload) -> AgentResult` on `AgentContext` |
| **dispatcher** | the switchboard operator | `Dispatcher(REGISTRY, ctx, root_agent)`, one per root run, built by `Service._run` |
| **graph** | the operator's directory | `nansen/data/agent_graph.json`: `edges`, `never_callees`, `limits`; 10th key in `policy_versions()` |
| **edge** | a line the operator may connect | `edges["VisaAgent"] = ["ConsularRoutingAgent", "FinanceAgent", …]` — hand-derived from the atlas "Talks to" arrows |
| **never-callee** | the two doors with no phone | `PaymentAgent`, `PrivacyGDPRAgent` — refused even if an edge lists them |
| **refusal** | "I cannot connect you" — not a crash | `AgentResult(NEEDS_INPUT, data.refused = "<reason>")`; the caller falls back to what it did before 5.1 |
| **trace / tree** | the operator's call log | `Dispatcher.trace` → root `result.data["calls"]` → ledger `event.data.basis.calls` |
| **silent sub-call** | the colleague answers, but signs nothing | callee runs with `store=None`, `_SilentBus`, `narrate=False`; only the **root** agent's result reaches the ledger |

## What the operator refuses (in this order)

1. callee in `never_callees` (Payment, Privacy — money and erasure are facts a *service* establishes behind an approval)
2. caller has no outgoing edges (Qualification, Escalation, Payment, PrivacyGDPR are leaves)
3. caller→callee edge missing from the graph
4. unknown callee name
5. depth would exceed `limits.max_depth` (3)
6. callee already in the current chain (cycle)
7. more than `limits.max_calls_per_root` (8) connected calls under one root
8. no dispatcher on the context at all (a bare agent run) — every ask is refused, so an agent's floor must always work alone

Refusals are **results, never exceptions**; `tests/test_dispatch.py::test_refusals_are_results_not_exceptions` pins it.

## What the callee sees

Only what the caller hands it, plus the root's `state` and `today`, and `narrate=False` (no voice on the inner line). It
never sees the case record. It never publishes an event, never writes, and its AI (if any) stays advisory exactly as
in its own chair — the trace carries `reader`, `confidence`, `needs_human` per hop, and the root's `basis.calls.needs_human`
is `true` if **any** hop asked for a human.

## The four lines wired in 5.1

| Caller | Asks | When | On refusal |
|---|---|---|---|
| DeadlineManagerAgent | QualificationAgent (from `certificate`), AdmissionRouteAgent (from `programme` + category) | `route`/`aps_required` not passed; also takes `final_deadline` from the programme row | the old default (`UNI_ASSIST`), now visible in `data.asked` |
| VisaAgent | ConsularRoutingAgent (`residence_country`, `nationality`); FinanceAgent (`amount_provided`) | `mission` / `finance_proof` not passed | previous behaviour (asks the caller for the missing key). Finance INSUFFICIENT/PENDING → `NEEDS_INPUT` naming FinanceAgent |
| EnrolmentAgent | InsuranceAgent (`action: review`, `policy`) | `m10_receipt` missing but `insurance_policy` declared | previous `NEEDS_INPUT ["m10_receipt"]`. Not-accepted policy → `FAILED_BLOCKED` |
| OutreachAgent | QualificationAgent, LanguageAgent | drafting questions with a `certificate` / `profile.language_level` but no `hzb_category` / `language_status` | the visible `[hzb_category]` placeholder stays |

`Service.cascade` (`nansen/services/application.py`) now hands DeadlineManager the programme + certificate when the case
has no confirmed route, instead of a silent `UNI_ASSIST` — and asks nobody once `route.route` is set.

## What it looks like on the receipt

```json
"basis": {"calls": {"graph_version": "2026.09.0", "n": 1, "refused": 0, "max_depth": 1, "needs_human": false,
  "tree": [{"caller": "DeadlineManagerAgent", "callee": "AdmissionRouteAgent", "depth": 1, "status": "OK",
            "refused": "", "reader": "none", "confidence": 0.0}]}}
```

A refused hop shows as `"status": "REFUSED", "refused": "edge X → Y is not in agent_graph.json v2026.09.0"` — and the
case stays exactly as it would have been before 5.1. `case.route.route` is still `""` after the cascade above: the
colleague computed a route on the phone; nobody wrote one down.

## Rules this build keeps

- **Atlas standing rule** — no agent holds a reference to another agent. The dispatcher is the only thing that instantiates a callee, and it is built by the service, not by agents.
- **Spine rule** — AI never lives in the spine: the dispatcher contains no model call; it is a directory + a counter.
- **Kernel rules travel** — a callee's AI is bounded exactly as in its own chair; nothing on the inner line can clear a floor BLOCK or write.
- **Money/privacy** — never callable. A fee is a fact the service prepares behind an approval; erasure is a right the service executes behind an approval.

## Known limits (→ FOLLOW_UP F-21)

- Only four call sites use the phone; the other 26 edges are permitted but unused.
- Asked values are robot outputs (the callee's floor); the callee's AI suggestions stay advisory and are not consumed by the caller.
- No per-callee timeout/budget; the only leashes are depth, fan-out and cycle.
- Graph edges were hand-derived from the atlas "Talks to" prose; regenerate the atlas and diff the graph when chairs change.
- Trace entries are not signed individually — they are covered by the root event's existing hash chain only.
