# F-4 source-material spot-check — report (2026-09-06)

Internal coherence ≠ external correctness. This check asked whether the
versioned policy data matches live DAAD / uni-assist / Foreign-Office-adjacent
sources. Method: web spot-check (secondary sources, page ages Apr–Aug 2026),
then data-file diffs only — no rule-code changes except wiring the fee
schedule to the data seam (`get_money_fact`) that already existed for it.

## Verdict table

| Claim in our data | Live sources say | Verdict |
|---|---|---|
| Blocked account €11,904/yr (2026) | €11,904/yr (€992/mo), BAföG-linked, unanimous across 5 sources | VERIFIED |
| Phantom €1,091/mo alongside €11,904 | No source supports any €1,091/mo figure for 2026 | REMOVED — monthly corrected to €992, ghost entry deleted |
| uni-assist €75 first app / €30 additional; VPD €75 | €75 / €30 / €75 confirmed (4 sources); VPD 4–6 wks (5–7 India), valid 1 yr | VERIFIED (regional timing variance noted, not modelled) |
| National (D) student visa fee €75 | €75 national / €90 Schengen (3 sources) | VERIFIED (Schengen distinction added to the note) |
| Semester fee €320 (code hint, unsourced) | TU Berlin WiSe 2026 ~€358; FU Berlin SoSe 2026 €358.80 (incl. Deutschlandsemesterticket) | STALE → corrected to €358, moved into versioned data |
| Syria Thanawiyya ≥70% subject-restricted, else Studienkolleg | anabin Syria table: ≥70% direct subject-restricted by branch; 60–69% Studienkolleg; <60% Studienkolleg | VERIFIED (branch nuance matches our "subject match") |
| APS mandatory: India, China, Vietnam | All sources agree on the three; 2 of 3 add Mongolia (500,000 MNT, embassy process) | VERIFIED + Mongolia ADDED (sourced, dated) |
| Winter deadline July 15 / summer Jan 15; uni-assist deadline = university deadline | July 15 / Jan 15 confirmed (uni-assist guide) | VERIFIED (anchor is demo input, not stored data — noted) |

Sources consulted: eecglobal glossary; study-abroad.org Sperrkonto guide;
visitplane 2026 financial-requirements; theplanbeta blocked-account 2026;
germany-visa.org blocked account; collegedunia + studde + expatnav + expatrio
uni-assist guides; msingermany VPD cost; visaflow India cost breakdown;
applyboard Type-D checklist (×2); yocket + gradgermany + gisma APS guides;
studienkolleg.org Syria guide + anabin guide; collegesimplified + glovels TU
Berlin guides; fu-berlin.de official fees page.

## Data diffs (files bumped to 2026.09.1)

- `money_facts.json` 2026.09.0 → 2026.09.1: ghost €1,091 entry removed;
  2026 monthly 1091 → 992; 4 fee facts added (UNI_ASSIST_FEE, VPD_FEE,
  VISA_FEE, SEMESTER_FEE=358). Original "Make it in Germany" source lead kept.
- `anabin_rules.json` 2026.09.0 → 2026.09.1: SY-THAN + SY-BAC sources upgraded
  to verified; all other rules stay honestly marked illustrative.
- `country_requirements.json` 2026.09 → 2026.09.1: APS scope note verified;
  Mongolia entry added.
- `PaymentAgent.FEE_HINTS` (code literal, unsourced) → `fee_default()`
  reading `money_facts.json` with a last-known-good fallback; the two call
  sites (`prepare_payment`, `PaymentAgent.handle`) use it. The saga demo now
  prepares SEMESTER_FEE with no explicit amount (€358.00 flows from data).
- `tests/test_sources.py` (7 tests): shape-only — source/date/version presence,
  (purpose,effective) uniqueness, fee purposes present, fee defaults equal the
  data values, APS routing presence/absence by country. No pinned euro amounts.
- `demo/f4_bump_probe.py`: proof that a REAL file bump (2026.09.1 → 2026.09.2)
  invalidates an already-signed approval with a `policy:money_facts` delta.

## Result

119/119 pytest green; saga + journey + OS demos green (FINAL ACTIVE_STUDENT
v67); admin scans clean. The versioned-policy layer did exactly what it was
built for: the world changed (or our picture of it did), the data moved, the
code didn't, and in-flight approvals fail visibly instead of silently.

## Limits (honest)

- Secondary sources only — no primary fetch of the uni-assist fee page or the
  Foreign Office circular. A production refresh should pin primary URLs.
- Spot-check, not audit: non-Syria anabin rules, consular missions, cascade
  offsets, and copy-bank figures were NOT re-verified and remain illustrative.
- Mongolia APS rests on 2 secondary sources; re-confirm before it ever gates
  a real applicant. SEMESTER_FEE is Berlin-specific and semester-variable —
  the note says so, but a per-university schedule is the real fix (future F).
