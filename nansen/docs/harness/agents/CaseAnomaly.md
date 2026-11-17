# MonitoringAgent + EscalationAgent — harnessed (Build 4.9)

**Task:** `case.anomaly` (two modes: `watch`, `ticket`) · **Prompt version:** `2026.09.9` · **Chair type:** *watches* (both) — the AI never decides a breach, never silences an alert, never acts

## In one breath

The **clocks** decide. A versioned SLA profile (`nansen/data/sla_profile.json`, `sla_profile: 2026.09.0` in `policy_versions()`) holds a median duration per lifecycle state: past the median a case is `CASE_SLOW` (P3), past **3× the median** it is `CASE_STUCK` (P2). Stale pending approvals and prepared-but-unexecuted payments have their own clocks; the legacy uni-assist / visa / payment / deadline flags stay. Every alert carries the clock id it rests on (`sla:<STATE>@<version>` or `clock:<name>`). The AI looks at the same case snapshots for **patterns** the clocks cannot see and drafts the words. Its findings are *anomaly proposals*, WARN at most, recorded on the case for a human to triage — never alerts, never tickets on their own. **Money and submission scopes are human-only**: no AI-origin anomaly can open them.

## Mode `watch` — MonitoringAgent (`PlatformService.check_monitoring`)

**Snapshot per case** (`PlatformService.snapshot`): state, `since`, event trail (names + dates + target state, no payloads), open deadlines, pending approvals, prepared payments, `deadline_missed`, open-ticket count. No documents, no names, no ledger bodies.

**Floor** → `alerts_structured` `{id: alert:<CODE>:<case>, code, case_id, text, clock, days, severity, scope}`; severities and scopes come from the profile (`severity`, `scopes` maps). Changing a clock is a data edit (`test_watch_clock_change_is_data_not_code`).

**Eyes**: `PATTERN_LOOP` (remediation cycles), `PATTERN_REGRESSION`, `PATTERN_SILENT`, `ANOMALY_OTHER`. Findings on a case not in the snapshot are dropped; clock codes or invented codes become `ANOMALY_OTHER`; BLOCK → WARN; a finding that collides with a floor alert cannot downgrade it (kernel rule 1). Output `anomalies[]` `{code, raw_code, case_id, message, evidence, severity, confidence, proposed_priority, confirmed: False}`.

**Voice** (`digest`): ≤120 words for the ops queue, citing case ids + SLA ids. Vetoes: `rejected:silences_alert` ("false alarm", "can be ignored", "resolved"), `rejected:instructs_action` (refund / cancel / pay / withdraw / submit), `rejected:names_other_case`, plus the 4.8 date/duration vetoes (elapsed time like "for 59 days" is allowed; forward estimates are not).

## Mode `ticket` — EscalationAgent (`PlatformService.open_ticket(..., alert=)`)

**Floor**: ticket exactly as before + `recipients` (profile `recipients[severity]`), `scope`, `human_only`, `code`, `origin`, `sla_profile_version`. The ticket opens whether or not the model answers.

**Voice**: ≤120-word draft for the advisor — what is wrong, since when, the documented recovery from the transition spec, who acts next; cites case id, SLA id, transition id. `reason` may carry a different priority → `proposed_severity`; the floor's severity stands until a human changes it. Vetoes: `rejected:addresses_student` ("Dear student", "contact the student"), `rejected:instructs_action`, `rejected:silences_alert`, date / state / duration vetoes.

## Human loop
- `check_monitoring(case_ids, today=)` → clock alerts become tickets (`escalation.opened`, basis `{engine: sla-clocks, code, clock, scope, origin: clock, severity, reader, confidence, draft_status, proposed_severity, cited, prompt_version}`); anomalies become `PROPOSED` tickets on the case (`monitoring.anomaly`, basis with `anomalies[]`).
- `escalate_anomaly(case_id, index, by, severity=None)` — a human turns a proposal into an open ticket (`origin: "ai-anomaly confirmed by <who>"`).
- `open_ticket(..., alert={origin: "ai-…", scope: money|submission})` → refused: `human-only`.
- A quiet case writes nothing (`test_spine_quiet_case_makes_no_noise`).

## Tests — `tests/test_harness_anomaly.py` (25)
profile ×1 · watch floor ×3 (legacy flags, slow/stuck/stale money, data-not-code) · watch eyes ×8 (proposal not alert + input minimisation, unseen case / invented code / no self-declared breach, 4 digest vetoes, cannot downgrade a clock, garbage/outage ×3) · ticket ×9 (floor + profile, drafted/cited/priority proposed, 6 draft vetoes, invented ids + low confidence) · spine ×2 (sweep: clocks ticket incl. money, anomaly proposed then human-confirmed, AI-origin money refused, nothing moves; quiet case silent).

## Demo
`python3 -m demo.demo_harness_anomaly`

## Known limits (→ FOLLOW_UP F-16)
- `sla_profile.json` medians are an ops baseline marked ILLUSTRATIVE — calibrate on live cases before trusting P2 `CASE_STUCK`.
- `snapshot()` derives "entered state at" from event summaries (`… → STATE)`); a dedicated `status_since` field on the case would be cleaner.
- Silence/instruction vetoes are phrase lists; paraphrases rely on the prompt.
- `next_actor` for `PATTERN_SILENT` is passed only when the caller supplies it (`extra=`); the sweep does not compute it yet (would come from `explain_slice`).

## Changelog
- **2026.09.9** — both agents harnessed on `case.anomaly`; `sla_profile.json` + `policy.get_sla`; `snapshot`, `escalate_anomaly`; human-only scopes; `prepared_at` on prepared payments.
