# TranslatorAgent — the Translation Clerk (harnessed, Build 4.3)

> **Chair:** Documents Desk, third window.
> **Job:** get every non-German/English document translated by a sworn
> translator — and, new in 4.3, **check the translation against the
> original** before anyone relies on it.
> **Eyes:** `translation.check` — reads each original↔translation pair for
> omissions, changed numbers, swapped names, missing seals.
> **Hands:** none. A rejected pair is recorded on the ledger and the case
> does not advance; nothing here writes values onto documents.

---

## Why this chair was third

Nansen's own failure taxonomy has a code for it — **Failure C, "Translation
problem (rejected / inconsistent)"**, recovery: *"re-check name/grades
character by character."* Until 4.3 nobody in the building did that. The
old agent *dispatched* translations and recorded them `CERTIFIED`; it never
saw one. A sworn translator who transposes `82.4 → 84.2` produces a
perfectly certified, perfectly wrong document, and the student finds out
from uni-assist six weeks later.

## Before / after, for Layal

| | Robot (≤ 4.2) | Harnessed (4.3) |
|---|---|---|
| Translator writes `84.2` for `٨٢٫٤` | invisible | **Floor** catches it with no model: digit signature of the original not found in the translation → `TRANSLATION_NUMBER_MISMATCH` BLOCK, Failure C |
| `Chemie 79` becomes `Physik 79` (all digits present) | invisible | floor blind; **clerk** reads the pair → `TRANSLATION_OMISSION` BLOCK |
| Translation delivered in French | invisible | floor → `TRANSLATION_WRONG_LANGUAGE` BLOCK |
| No sworn-translator attestation | invisible | floor → `TRANSLATION_UNCERTIFIED` WARN, `certified=false` — a human decides if the programme requires it (preflight already checks `certification.translation`) |
| ليال حداد → Layal Haddad | n/a | clerk → `TRANSLATION_NAME_VARIANT` INFO, mapping in evidence — **not** a problem |
| ليال حداد → Nour Khalil | invisible | clerk → `TRANSLATION_NAME_MISMATCH` BLOCK |
| Model says a real mismatch is "rounding, fine" @ 0.99 | n/a | ignored — the AI cannot clear the floor |
| Model says "maybe a seal is missing" @ 0.30 as BLOCK | n/a | downgraded to WARN + `needs_human` — nobody re-pays a translator on a hunch |

Run it: `python -m demo.demo_harness_translator`

## How it works

One agent, two modes on the same contract — existing callers are untouched:

```
payload has no `translations`  ⇒  DISPATCH  (Build 3 behaviour, byte-for-byte; no model call)
payload has `translations`     ⇒  VERIFY
   pair each upload to its original (by document_id, else by type; orphans ⇒ needs_input)
   _floor():  TRANSLATION_EMPTY (BLOCK) · TRANSLATION_WRONG_LANGUAGE (BLOCK) ·
              TRANSLATION_NUMBER_MISMATCH (BLOCK; digit signature, Arabic-Indic/Persian digits mapped) ·
              TRANSLATION_UNCERTIFIED (WARN unless uploader vouches certified) · TRANSLATION_PARTIAL (WARN, <40% length)
   _read():   harness_for(name).read("translation.check", {declared_full_name, pairs:[{ref,type,original,translation,translator}]}, floor)
              AI may ADD: TRANSLATION_OMISSION / _NUMBER_MISMATCH / _NAME_MISMATCH / _WRONG_LANGUAGE (BLOCK),
                          _UNCERTIFIED / _PARTIAL (WARN), _NAME_VARIANT (INFO)
              kernel: AI BLOCK below threshold ⇒ WARN + needs_human (rule 3b)
   per pair:  any BLOCK ⇒ REJECTED; else VERIFIED and the original is marked TRANSLATED → translation_id
   any REJECTED ⇒ blocked(), failure_code C, next_events [translation.rejected, escalation.required]
```

`DocumentService.translate(case_id, translations=None)`: dispatch as before, or
verify. On rejection the service **records** `translation.rejected` on the
ledger (with reader / confidence / blocking / prompt version in `basis`) and
returns `ok=False` — the case stays where it is. On success `translation.done`
advances to `TRANSLATIONS_READY` exactly as before.

**Digit signature.** `_numbers()` maps ٠-٩ and ۰-۹ to ASCII, splits on any
non-digit, strips leading zeros and counts runs. So `٢٠٠٢/٠٥/٠١` and
`01.05.2002` agree; `82.4` ≠ `84.2`; a grade that vanished is a run missing
from the translation. Format-independent, model-independent, cheap.

**What the model is shown:** pairs only — `original` and `translation` text
(≤ 4 000 chars each), type, source language, translator name, declared full
name. Never untranslated documents, never file URLs, `reading` blocks,
approvals or the case.

## Where the leash is anchored

No new spine rule for 4.3 — QC (4.2) still runs a final pass over originals
*and* translations before `APPLICATION_READY`; preflight still pairs every
`needs_translation` document with a `translation_id` and enforces the
programme's certification requirement; R-SUBMIT-GATE still needs both.
4.3 adds a verdict on the pair *and* a ledger record when it fails.

## Tests (21 in `tests/test_harness_translator.py`)

1. Dispatch unchanged (no model call). 2. Floor: good pair verifies; transposed grade across digit systems; wrong language; empty; missing attestation WARN (and uploader vouching); partial; orphan → needs_input. 3. Eyes: omission the floor cannot see; variant recorded not raised; swapped name. 4. Leash: AI cannot clear a floor BLOCK; uncertain AI cannot block. 5. Degrade: 3 garbage outputs, outage, input minimisation. 6. Spine: rejected pair recorded + case does not advance (ledger `translation.rejected`, Failure C, good pair in the same batch still VERIFIED); verified pairs advance to `TRANSLATIONS_READY` → QC → `APPLICATION_READY` with provenance; dispatch path unchanged for existing callers.

## Known limits (honest)

- **Language guess is a hint-word heuristic** on the Latin portion of the text. Good for DE/EN/FR-ish separation; a proper detector (or the reader) is the upgrade. An explicit accepted `target_lang` from the uploader is honoured.
- **Attestation detection is keyword-based** (`beglaubigt`, `vereidigt`, `sworn translator`, …). Seal *images* need a vision reader.
- **Digit signature is necessary, not sufficient.** It cannot see a swapped *label* (`Chemie`→`Physik`) — that is exactly the clerk's job — and it will WARN-not-BLOCK on translations that legitimately drop a number (rare; a human resolves).
- **Vault now keeps a bounded text preview (`content`, ≤ 4 000 chars) on each document** so pairs can be verified later. Production: object-store key + hash on the case, text fetched at verify time.

## Changelog

- **2026-09-06 · 4.3** — `TranslatorAgent` harnessed with DISPATCH/VERIFY modes; `translation.check` prompt (`PROMPT_VERSION 2026.09.3`); floor: language / empty / digit-signature / attestation / partial; `DocumentService.translate(translations=…)` + ledger-recorded `translation.rejected`; vault keeps bounded `content`. Failure C now has a detector. 180 tests green.
