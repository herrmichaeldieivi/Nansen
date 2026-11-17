# DocumentVaultAgent — the Filing Clerk (harnessed, Build 4.1)

> **Chair:** Documents Desk, first window.
> **Job:** take the student's files, know what's on file, know what's missing.
> **Eyes:** `document.read` — opens each envelope; reads type, language,
> name, issuer, dates, grade, page count, stamp, signature.
> **Hands:** none. Nothing this agent says becomes truth until the student
> confirms it. The spine enforces that (R-AI-ADVISORY), not the agent.

---

## Before / after, for Layal

| | Robot clerk (≤ Build 3) | Harnessed clerk (4.1) |
|---|---|---|
| What it reads | The sticky note: `type`, `language` | The document text (up to 4 000 chars/file) |
| Missing page 2 on her Thanawiyya | Never noticed; found weeks later by uni-assist | **Caught at upload** → doc on `HOLD`, checklist shows it missing, case stays `DOCUMENTS_REQUIRED` |
| Passport uploaded as "Transcript" | Filed as a transcript | `LABEL_MISMATCH` → `HOLD`; declared label untouched, proposal shows `detected_type: Passport` |
| Grade | Typed by Layal in her profile | Read as **`82.4%` — a proposal**. Layal confirms, corrects to `82.0%`; both are in the trail |
| Confidence | Always certain (not thinking) | `0.90` on this bundle; below `0.75` ⇒ `NEEDS HUMAN` in the summary and the ledger |
| Model unavailable | n/a | Identical to the robot clerk, flagged `reader: none` |

Run it: `python -m demo.demo_harness_vault`

---

## How it works

```
files ──► _floor()  ─────────────────────────────┐   robot: checklist, EMPTY_FILE
            │                                     ├─► merged Reading
            └─► _read() ─► harness_for(name).read │   AI: extractions + findings (ADD only)
                              task=document.read ─┘
                                        │
             docs[i].reading = {proposed, confidence, reader, model, prompt_version, confirmed:false}
             docs[i].findings = [...]      BLOCK ⇒ docs[i].status = HOLD ⇒ not "on file"
                                        │
DocumentService.ingest ──► spine PATCH (documents.partial | documents.collected)
                            basis = {reader, confidence, needs_human, blocking, prompt_version}
                                        │
DocumentService.confirm_reading(actor=student:{owner}, accept={...})
                            ──► spine PATCH documents.reading_confirmed   (R-AI-ADVISORY checks it)
                                proposed values land on the record; corrections recorded
DocumentService.resolve_hold(actor, replacement)
                            ──► old doc SUPERSEDED (never deleted) ──► ingest(replacement) again
```

### Input minimisation — what the model is shown

```json
{"declared_full_name": "Layal Haddad",
 "documents": [{"ref": "thanawiyya.pdf", "declared_type": "DegreeCertificate",
                "declared_language": "ar", "content": "<≤4000 chars>"}, ...]}
```

Not shown: the case, prior documents, approvals, ledger, other students,
policy data. Tested: `test_model_never_sees_the_case_only_the_files`.

### What the model may say (and what happens to the rest)

| Model says | Harness does |
|---|---|
| `extractions[i].grade = "82.4%"` | → `docs[i].reading.proposed.grade`. **Not** `docs[i].grade`. |
| `findings += MISSING_PAGE BLOCK` | Added. Doc → `HOLD`. Checklist re-derived without it. |
| `findings += EMPTY_FILE INFO` (trying to soften the floor's BLOCK) | Ignored — the floor's finding wins on `(code, document_ref)`. |
| `confidence: 0.4` | `needs_human=True`, reason appended with the threshold. |
| `"definitely_admitted": true` | Dropped (`extra="ignore"` on every model). |
| Prose, fences, `[1,2,3]`, `{"findings": "nope"}`, `""` | Fallback: `reader="none"`, `fallback=True`, floor result stands. |
| Raises / times out | Same fallback. `Harness.read` never raises. |

### Document statuses this agent can produce

`UPLOADED` (as before) · `HOLD` (new: a BLOCK finding; not counted as on
file) · and via the service, `SUPERSEDED` (new: replaced by a re-upload;
kept for the ledger). `VALIDATED` / `REJECTED` / `TRANSLATED` remain the
QC/Translator agents' business.

---

## Where the leash is anchored (the spine side)

`R-AI-ADVISORY` (`nansen/core/invariants.py::check_ai_advisory`), run on
every mutation after `R-ACTOR`:

| Attempt | Result |
|---|---|
| `svc:documents` calls `confirm_reading` | `SpineRejected[APPROVAL] rule=R-AI-ADVISORY` |
| granted `delegate:mom` calls `confirm_reading` | rejected (confirmation is the owner's act — same v1 stance as approvals) |
| raw PATCH copies `proposed.grade` → `doc.grade`, by service **or** owner, no confirmation | rejected |
| raw PATCH writes `reading.confirmed=true, confirmed_by="svc:documents"` | rejected |
| owner confirms | accepted; `documents.reading_confirmed` on the ledger, actor = owner |
| owner confirms again / anyone re-attributes `confirmed_by` | rejected (write-once) |

All six are tests in `tests/test_harness_vault.py`.

---

## Configuration

| Knob | Default | Meaning |
|---|---|---|
| `NANSEN_LLM_URL / _KEY / _MODEL` | unset | wire a real OpenAI-compatible model |
| `NANSEN_READER=stub\|none` | unset | force the stub / force robot-only |
| `HarnessConfig.threshold` | `0.75` | below ⇒ `needs_human` |
| `HarnessConfig.max_findings` | `32` | cap per reading |
| `HarnessConfig.timeout_s` | `20` | per model call |
| `_MAX_PREVIEW` (agent) | `4000` chars | text per file sent to the reader |
| `PROMPT_VERSION` (kernel) | `2026.09.1` | stamped into every reading and ledger basis |

---

## Tests (22 + 1 xfail)

`tests/test_harness_vault.py`, grouped by rule:

1. **Floor** — model off is byte-for-byte the old robot; no files ⇒ no model call.
2. **Eyes** — Layal's missing page caught; mislabeled passport held, label untouched.
3. **Doubt** — low confidence ⇒ `needs_human`.
4. **Floor inviolable** — AI cannot downgrade/remove a floor finding; `EMPTY_FILE` blocks with model off.
5. **Degrade** — 5 garbage outputs, outage, crashing reader, fenced JSON, input minimisation.
6. **Vault holds** — the six R-AI-ADVISORY directions above; hold → re-scan → `SUPERSEDED`; full flow to `APPLICATION_READY` with provenance intact.

**xfail (strict)** — `test_cross_script_name_is_not_a_mismatch__exposed_by_4_1`:
when Layal confirms her name *as printed in Arabic* on the Thanawiyya,
the **robot QC** exact-matches it against the Latin profile name and fails
her. That is a false positive the harnessed clerk made visible. It is the
first job of **4.2 (DocumentQCAgent)**: `NAME_VARIANT` (transliteration,
WARN) vs `NAME_MISMATCH` (different person, BLOCK). The xfail flips green
the day 4.2 lands.

---

## Known limits (honest)

- **Text only.** `content` is a string; scanned PDFs/images need a vision
  or OCR reader. The kernel does not change for that — the reader does.
- **Positional matching.** Extractions are matched to input documents by
  order. A model that skips a document shifts the rest. Mitigation
  planned: require `ref` in each extraction and match by it (prompt v2).
- **Confidence is self-reported.** Calibration against a labelled bundle
  set is future work; until then the 0.75 threshold is a policy choice,
  not a measurement.
- **Ledger holds `reading` blocks per document.** Fine at this scale; at
  scale, `proposed`/`findings` should move to a blob store with hashes on
  the case.
- **Delegates cannot confirm.** Deliberate v1 stance (mirrors approvals).
  If parents/counsellors must confirm readings, that is a grant-scope
  change in R-ACTOR, not a harness change.

---

## Changelog

- **2026-09-06 · 4.1** — first harnessed agent. Added `nansen/harness/`,
  `R-AI-ADVISORY`, `DocumentService.confirm_reading/resolve_hold`, statuses
  `HOLD`/`SUPERSEDED`, lifecycle origin `ADMISSION_ROUTE_DETERMINED` for
  `documents.partial` (it already existed for `documents.collected`).
  Robot floor behaviour unchanged (all 119 prior tests untouched and green).
