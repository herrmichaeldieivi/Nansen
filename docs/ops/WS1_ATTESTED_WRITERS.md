# WS1 prep — services that PATCH attested-looking paths

Read-only skim of `nansen/services/` during M0. Use for report-only write-policy mode before enforcing R-WRITE-POLICY.

Handoff said “six services”; the tree has more modules: `application`, `autopilot`, `documents`, `eligibility`, `enrolment`, `outreach`, `platform`, `postadmission`, `world`.

| Service | Actor (typical) | Paths written that WS1 would class as ATTESTED / CONFIRMED |
|---------|-----------------|--------------------------------------------------------------|
| `documents.py` | `svc:documents` | `documents.qc`, `documents.preflight`, `documents.vpd` |
| `application.py` | `svc:application` | `payments.prepared`, `payments.executed` (EXECUTE), `submissions.ua`, `submissions.portal`, `documents.vpd`, admission events via portal decision |
| `eligibility.py` | `svc:eligibility` | `route.proposal`, `route.confirmed` / `route.route` (EXECUTE `route.confirm`) |
| `enrolment.py` | `svc:enrolment` | `residence.anmeldung_prefill`, `residence.anmeldung_reading`, `residence.permit`, `residence.permit_reading`, `residence.anmeldung`; enrolment EXECUTE uses `admission.letter` / `insurance.m10_receipt` as bound facts |
| `postadmission.py` | `svc:postadmission` | `finance` / `finance.status`, `visa.*` (mission, status, appointment, dossier), `insurance.declared`, `insurance.reading`, `insurance.provider`, `insurance.policy_start`, `insurance.m10_receipt` |
| `platform.py` | mostly reads | Surfaces prepared payments; verify no direct attested PATCHes when implementing policy |
| `world.py` | narrative mapping | Event labels for admission/visa; confirm it does not write case body |
| `outreach.py` | outreach contacts/threads | Likely DECLARED under handoff table — verify |
| `autopilot.py` | planner/driver | Confirm it only proposes / calls services, does not raw-PATCH attested paths |

## Implication for WS1

Today students/delegates can PATCH the same dotted paths via `/case/{id}/mutate` (no path allow-list). Services already write ATTESTED paths as `svc:*`. Enforcing `write_policy.json` will:

1. Block owner/delegate forged `admission.*` / `finance.status` / etc. (B-01 fix).
2. Keep working if service actors remain listed on those prefixes.
3. Break any test or UI that PATCHes attested paths as the student — run the generated policy table in report-only mode first.
