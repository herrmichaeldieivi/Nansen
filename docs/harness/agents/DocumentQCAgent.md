# DocumentQCAgent — the Quality-Control Clerk (harnessed, Build 4.2)

> **Chair:** Documents Desk, second window.
> **Job:** before anything leaves the building, check that the documents
> agree with each other and with the student.
> **Eyes:** `document.qc` — compares names across scripts, grades against
> the declared grade, dates against each other.
> **Hands:** none. QC's verdict is `PASS`/`FAIL` on a proposal; the spine
> still gates submission on it (R-SUBMIT-GATE) and every value the AI read
> still needs the student's confirmation (R-AI-ADVISORY, from 4.1).

---

## Why this chair was second

4.1 exposed it. The smart Filing Clerk read **ليال حداد** off Layal's
Thanawiyya; Layal confirmed it *as printed*; the Build-3 robot QC compared
`"ليال حداد" != "layal haddad"` and **rejected her** — Failure B, "re-upload
needed" — for owning a certificate written in her own language. A student
from Damascus, Delhi, Lahore or Shanghai would hit this on day one.

The fix has two layers, and both matter:

| Layer | What changed | Model needed? |
|---|---|---|
| **Robot floor** | A name in a *different script* is `NAME_SCRIPT_DIFFERS` — a **WARN** that asks for a human, not a rejection. A name in the *same script* that differs after normalisation (case, diacritics, hyphens, spacing) is still `NAME_MISMATCH` — a **BLOCK**. | No |
| **AI eyes** | The reader settles the question: `NAME_VARIANT` (≥ threshold) clears the WARN with the mapping in the trail (`ليال حداد = Layal Haddad`); `NAME_MISMATCH` escalates it to a BLOCK. It also raises `GRADE_MISMATCH` / `DATE_INCONSISTENT` as WARNs. | Yes |

So with **no model at all**, Layal already passes (with a note for a human).
With a model, the note is resolved and recorded. Either way the floor
decides what is *certain*; the AI decides what is *similar*.

---

## Before / after, for Layal

| | Robot QC (≤ 4.1) | Harnessed QC (4.2) |
|---|---|---|
| Arabic name on certificate | `REJECTED`, Failure B | model off: `PASS` + "a human should confirm" · model on: `PASS`, "name variant accepted (ليال حداد = Layal Haddad)" |
| Layál vs Layal (diacritic) | rejected | normalised at the floor — no finding |
| Declared 82.0, printed 82.4 | invisible | `GRADE_MISMATCH` WARN — surfaced for her to fix, not held |
| A stranger's passport (`Nour Khalil`) | rejected | rejected — same script, different person, floor `BLOCK`, Failure B |
| Model says the stranger is "probably a nickname" @ 0.99 | n/a | ignored — **the AI cannot clear a floor BLOCK** |
| Model says "font looks odd, TAMPERED" @ 0.40 | n/a | downgraded to WARN + `needs_human` — **the AI cannot block on a hunch** |

Run it: `python -m demo.demo_harness_qc`

---

## How it works

```
documents + profile
   │
   ├─ _floor()   NAME_MISMATCH (same script, BLOCK) · NAME_SCRIPT_DIFFERS (WARN)
   │             MISSING_PAGE (BLOCK) · translation pending (note)
   │
   └─ _read()    harness_for(name).read("document.qc", fields-only payload, floor=…)
                   → AI may ADD: NAME_VARIANT (INFO) · NAME_MISMATCH (BLOCK) ·
                     GRADE_MISMATCH (WARN) · DATE_INCONSISTENT (WARN) · DOCUMENT_TAMPERED (BLOCK)
                   → kernel: AI BLOCK below threshold ⇒ WARN + needs_human   (new in 4.2)
   │
   resolve per document (matched by ref, not position):
     NAME_SCRIPT_DIFFERS + NAME_VARIANT(≥ threshold)  ⇒ cleared, note "variant accepted (evidence)"
     NAME_SCRIPT_DIFFERS + NAME_MISMATCH               ⇒ BLOCK
     NAME_SCRIPT_DIFFERS alone                          ⇒ note "a human should confirm"
     any BLOCK                                          ⇒ doc REJECTED, first blocking issue leads
   │
   qc_status = FAIL iff any BLOCK · failure_code by what BLOCKED (C only if a translation blocked)
   doc.qc_findings = all findings for that doc (floor + AI), in ink
```

### What the model is shown

Fields only — never files, never the case:

```json
{"declared_full_name": "Layal Haddad", "declared_birthdate": "2002-05-01", "declared_grade": 82.0,
 "documents": [{"ref": "thanawiyya.pdf", "type": "DegreeCertificate", "language": "ar",
                "holder_name": "ليال حداد", "grade": "82.4%", "issue_date": "2020-07-01",
                "issuer": "", "pages_seen": null, "pages_expected": null}, …]}
```

Not shown: `file_url`, `checksum`, `reading` blocks, approvals, ledger,
other students. Tested: `test_model_sees_fields_not_files_or_case`.

### Two kernel rules added in 4.2 (apply to every harnessed agent)

- **Rule 3b — an uncertain AI cannot block.** Any AI-added `BLOCK` with
  `confidence < threshold` becomes `WARN`, message annotated, `needs_human=True`.
  Floor findings are exempt (they are certain by construction).
- **Ref matching (prompt v2, `PROMPT_VERSION = 2026.09.2`).** Extractions and
  findings carry `ref`; agents match by ref and fall back to position only if
  a reader omits it everywhere. Closes the 4.1 "model skipped a document"
  limit.

---

## Where the leash is anchored

Nothing new in the spine for 4.2 — deliberately. QC's output is already a
proposal gated downstream: `R-SUBMIT-GATE` requires `qc_status == PASS`
before any submission, and `R-AI-ADVISORY` (4.1) keeps every value the
Filing Clerk read off a document unconfirmed until the student signs it.
QC *reads the confirmed record*; it does not write values onto it.
Provenance rides in the ledger `basis` of `documents.validated` /
`documents.qc_failed` and in `documents.qc.reader / needs_human`.

---

## Configuration

Same knobs as 4.1 (`NANSEN_LLM_*`, `NANSEN_READER`, `HarnessConfig.threshold`
= 0.75). The threshold now does double duty: below it a `NAME_VARIANT` is
*not* accepted (a human confirms instead) and an AI `BLOCK` is downgraded.

---

## Tests (19 in `tests/test_harness_qc.py` + the flipped 4.1 test)

1. **Floor** — same-script stranger fails; cross-script is a WARN not a rejection; missing pages block; diacritics/hyphens normalise.
2. **Eyes** — variant accepted with evidence, grade flagged; a real stranger in another script is escalated.
3. **AI cannot clear the floor** — 0.99 "nickname" loses to the floor's BLOCK.
4. **AI cannot block on a hunch** — 0.40 BLOCK ⇒ WARN + human; 0.50 variant ⇒ "human should confirm", not "accepted".
5. **Degrade** — 4 garbage outputs, outage, input minimisation, ref-based matching.
6. **Through the spine** — Layal passes to `DOCUMENTS_VALIDATED` with provenance in the ledger and both the floor's note *and* the AI's variant on the document; a stranger's passport still fails to `REMEDIATION`, Failure B.

`test_cross_script_name_is_not_a_mismatch__exposed_by_4_1_fixed_by_4_2`
(in `tests/test_harness_vault.py`) was a **strict xfail** in 4.1. It now passes.

---

## Known limits (honest)

- **Script detection is first-letter Unicode block.** Mixed-script names
  (Latin given name + Arabic family name) classify by the first letter.
  Good enough for the WARN/BLOCK split; a proper per-token check is a
  small follow-up.
- **The floor cannot transliterate.** Without a model, cross-script names
  always go to a human. That is the honest default; a deterministic
  transliteration table (Arabic→Latin per ICAO 9303) would let the floor
  clear the common cases without a model. Filed.
- **`GRADE_MISMATCH` is a WARN, not a BLOCK,** even at high confidence.
  A declared-vs-printed grade difference is Layal's to fix (she declared
  it); it is not evidence of a problem with the *document*. If the grade
  feeds a route decision, the route approval's fact-binding catches the
  change anyway.
- **No image evidence.** Stamp/signature/tamper checks are text-field
  heuristics until a vision reader exists (same limit as 4.1).

---

## Changelog

- **2026-09-06 · 4.2** — harnessed `DocumentQCAgent`; floor learns
  `NAME_SCRIPT_DIFFERS` (WARN) vs `NAME_MISMATCH` (BLOCK) with Unicode
  normalisation; kernel rule 3b (uncertain AI cannot block) and ref-based
  matching (prompt v2 · `2026.09.2`); `failure_code` classified by what
  blocked; service passes `birthdate`/`gpa_percent` to QC and records
  reader provenance in the ledger. 4.1 strict xfail flipped to pass.
  All prior tests untouched and green (159 total).
