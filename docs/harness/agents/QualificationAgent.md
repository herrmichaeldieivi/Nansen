# QualificationAgent — harnessed (Build 4.4)

**Task:** `qualification.read` · **Prompt version:** `2026.09.4` · **Chair type:** *reads-and-explains* (the first of its kind)

## In one breath

The rules engine decides. The AI reads the certificate and explains the decision — and may only quote rule ids it was actually shown. If it invents a citation, the citation is stripped and the text is marked unverified. If it names a category the engine did not produce, the whole sentence is thrown away before the student sees it.

## Why this chair is different from the Documents Desk

On 4.1–4.3 the danger was a *missed thing* (a page, a mismatched number). Here the danger is a *fluent, confident, wrong sentence about eligibility* — the kind of sentence a student screenshots and acts on. So the leash tightens in a new direction:

| Concern | Documents desk (4.1–4.3) | Qualification chair (4.4) |
|---|---|---|
| Who decides | robot floor + AI findings | **rules engine only** — the model has no vote on category/pathway/APS |
| AI output | extractions + findings | extractions + findings **+ explanation + cited_rules** |
| New kernel rule | 3b (AI BLOCK below threshold → WARN) | **7 — cite or be silent** (allow-list of citable ids per call) |
| Agent-side veto | — | explanation naming another category → `rejected:names_other_category` |
| What the model sees | the document | declared certificate, optional text, **only the rule rows for that country**, engine result, rules_version |

## The three layers

**Floor (deterministic, always runs, free)** — unchanged Build-3 logic in `_classify`: match country + `title_contains`, fall back to the first row for that country, downgrade SUBJECT_RESTRICTED → STUDIENKOLLEG when `gpa < min_gpa`, unknown country → `blocked` + `needs_human_review`. New provenance fields: `rule_id`, `rules_version`, `rule_source`, `rule_source_date`, `rule_illustrative`. Floor findings: `RULE_MATCHED_BY_COUNTRY_ONLY` (WARN), `RULE_ILLUSTRATIVE` (INFO — rows whose source still says "illustrative extract — verify"; the two Syria rows were corroborated in F-4 and do not carry it).

**Eyes + voice (AI, advisory)** — `qualification.read` returns:
- `extractions[0]`: title/country/year/stream/grade *as printed* → stored as `reading.proposed`, `confirmed: False`. Never copied onto the record.
- findings: `DECLARED_VS_PRINTED` (WARN), `RULE_TITLE_AMBIGUOUS` (WARN), `CERTIFICATE_NOT_IN_TABLE` (INFO).
- `explanation` (≤120 words, B1 English) + `cited_rules`.

**Human** — the student sees the explanation only when `explanation_status == "ok"`. Anything else (`unverified*`, `rejected*`) is kept on the ledger for audit and shown to staff, never to the student as fact.

## Explanation status ladder

| `explanation_status` | Meaning | Student sees it? |
|---|---|---|
| `none` | model off / garbage / outage — floor only | — |
| `ok` | cites the matched rule, names no other category, confidence ≥ threshold | ✅ |
| `unverified` | no surviving citation (invented ids stripped) **or** confidence below threshold | ❌ (staff) |
| `unverified:does_not_cite_matched_rule` | cites a real row, but not the one the engine used | ❌ (staff) |
| `rejected:names_other_category` | text names DIRECT_GENERAL / STUDIENKOLLEG / … ≠ engine result | ❌ — text emptied |

## Kernel rule 7 — cite or be silent

`Harness.read(task, payload, floor, citable=[...])`. Every id in `Reading.cited_rules` not in `citable` is moved to `Reading.uncited`, `needs_human` is set and the reason gets `[explanation cites no known rule — unverified]` when nothing survives. The harness still imports nothing from the spine; the allow-list is a plain list of strings the agent builds from the same rows it put in the prompt — the model can only cite what it was shown.

## Ledger (provenance channel: `CaseMutation.basis` → `CaseEvent.data.basis`)

`qualification.done` basis: `{engine: "anabin-rules", rule_id, rules_version, reader, confidence, needs_human, explanation_status, cited, prompt_version}`. The raw certificate text is **not** stored on the case (`qualification.certificate` drops `content`/`text`).

ROUTE approvals still bind `anabin_rules` (SCOPE_POLICIES) — a rules bump between request and signature still invalidates (test `test_route_approval_still_binds_to_rules_version_unchanged`). 4.4 adds a voice; it loosens nothing.

## Payload the model sees (input minimisation)

```json
{"declared_certificate": {"country": "Syria", "title": "…", "year": 2020, "gpa_percent": 82.0, "subjects": [...]},
 "certificate_text": "≤4000 chars or empty",
 "engine_result": {"matched_rule_id": "SY-THAN", "matched_by": "title", "category": "SUBJECT_RESTRICTED", "notes": ""},
 "rule_rows": [ ...only rows where country == Syria... ],
 "rules_version": "2026.09.1"}
```
No case id, no approvals, no other countries' rows (test `test_model_only_sees_rows_for_that_country_and_no_case`).

## Tests — `tests/test_harness_qualification.py` (19)

floor ×4 · voice ×2 · cite-or-be-silent ×4 · never-classifies ×2 · degrade ×4 · spine ×3. Old pins still green: `tests/test_agents.py` (Syria 82 → SUBJECT_RESTRICTED, 55 → STUDIENKOLLEG, Atlantis → blocked, India → APS), `tests/test_case.py` mini-saga.

## Demo

`python3 -m demo.demo_harness_qualification` — model off · good clerk · liar · overreach · spine.

## Known limits (→ FOLLOW_UP)

- Category-name veto is a substring check on the four category names; a paraphrase ("you can study anything") slips past it — the citation rule still applies, and the student-facing copy is templated from the engine result in the UI layer, not from free text.
- `RULE_TITLE_AMBIGUOUS` / `CERTIFICATE_NOT_IN_TABLE` are prompt-defined but no floor logic produces them; they arrive only from the model.
- `lang`/script of `certificate_text` is not checked here (that is QC/Translator territory).
- Ten of twelve rule rows are still illustrative — the `RULE_ILLUSTRATIVE` INFO finding is the honest flag until F-4-style corroboration reaches them.

## Changelog

- **2026-09.4** — harnessed: `qualification.read`, rule 7 citation allow-list, explanation status ladder, ledger basis provenance, raw text kept off the case.
