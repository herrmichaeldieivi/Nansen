# The Nansen AI Harness

*How AI gets into the building without ever getting the keys.*

---

## The bank, one more time

Nansen is a bank that helps students move to Germany. It has a **vault**
(the spine: one `ApplicationCase`, one write path, iron rules, an ink
ledger, human signatures). It has **staff** (31 agents). Staff work the
front room. Staff never enter the vault.

Until Build 4, every staff member was a robot reading sticky notes. Build 4
gives them eyes — one at a time, each on a leash. **The leash is the
harness.** This document is the leash's spec. Each harnessed agent gets its
own page under `docs/harness/agents/`.

---

## The six rules of the leash

| # | Rule | In the bank | In the code |
|---|------|-------------|-------------|
| 1 | **Robot floor** | The old checklist clerk never goes home. | `agent._floor()` always runs; `Harness.read(floor=...)` returns the floor's findings no matter what the model says. |
| 2 | **Reading, not ruling** | Staff write *suggestions* on the form, in pencil. | Model output → typed `Reading` (`Extraction[]`, `Finding[]`, `confidence`). Stored under `doc["reading"].proposed`, never on the record fields. |
| 3 | **Doubt is an outcome** | "I'm not sure — a human should look" is a valid answer. | `confidence < threshold` ⇒ `needs_human=True`; the reader may also set it itself. |
| 4 | **Human confirms** | Pencil becomes ink only when the student signs the line. | `DocumentService.confirm_reading(actor=student:{owner})`. Enforced by **R-AI-ADVISORY** in the spine — not by the agent being polite. |
| 5 | **Provenance in ink** | The logbook says which clerk, which day, which pen, who agreed. | `reading.provenance` = reader / model / prompt_version / latency / confidence; ledger `basis` on every ingest; `confirmed_by`/`confirmed_at` write-once. |
| 6 | **Degrade, never fail** | Clerk off sick ⇒ robot does the shift, and the log says so. | Any reader failure or garbage output ⇒ `Reading(reader="none", fallback=True)`; the floor result stands. `Harness.read` never raises. |

Two corollaries added in 4.2, enforced in the kernel for every agent:

| 3b | **An uncertain AI cannot block.** | An AI-added `BLOCK` below `threshold` becomes `WARN` + `needs_human`. Floor findings are exempt — they are certain by construction. |
| 1b | **The AI cannot clear the floor.** | Merging is add-only on `(code, document_ref)`; an agent resolving a floor WARN must do so explicitly and record the resolution beside it (see QC's `NAME_SCRIPT_DIFFERS` → `NAME_VARIANT`). A floor BLOCK is never resolved by a model. |

The harness **does not import** `case_store`, `CaseMutation`, or anything
that can write. It cannot open the vault because it has no door.

---

## What's in the box

```
nansen/harness/
  __init__.py     the six rules, in prose
  kernel.py       Harness, Reading, Finding, Extraction, HarnessConfig, harness_for()
  readers.py      NullReader (default) | StubReader (tests/demos) | HttpLLMReader (prod)

nansen/core/invariants.py   R-AI-ADVISORY  (check_ai_advisory)
nansen/core/case_store.py   wired after R-ACTOR, before the lifecycle gate

docs/harness/
  README.md                 this file
  agents/                   one page per harnessed agent
  ROLLOUT.md                the order the other agents get their eyes
```

### The one call an agent is allowed to make

```python
from nansen.harness import harness_for, Finding, Severity

reading = harness_for(self.name).read(
    task="document.read",          # picks the system prompt (versioned)
    payload={...},                 # ONLY what the model needs — never the case
    floor=[Finding(...), ...],     # the robot's own findings; inviolable
)
# reading.ok / .confidence / .needs_human / .extractions / .findings / .provenance
```

Everything else — parsing fences, dropping unknown keys, rejecting wrong
types, clamping confidence, merging the floor, stamping provenance,
swallowing outages — happens inside `read()`. The agent cannot get it wrong
because the agent does not do it.

### Readers (the eyes are pluggable)

| Reader | When | Set |
|--------|------|-----|
| `NullReader` | default; no model. Robot floor only. | (nothing) |
| `StubReader` | tests, offline demos, CI. Scriptable, deterministic, replays garbage on purpose. | `NANSEN_READER=stub` or inject via `harness_for(name, reader=...)` |
| `HttpLLMReader` | production. OpenAI-compatible `/chat/completions` (OpenAI, Azure, Ollama, vLLM, OpenRouter…). | `NANSEN_LLM_URL`, `NANSEN_LLM_KEY`, `NANSEN_LLM_MODEL` |

Swapping vendors changes one env var. Nothing upstream notices — that is
the whole point of separating *eyes* (reader) from *leash* (kernel).

---

## R-AI-ADVISORY — the rule that makes it real

Lives in the spine, runs on **every** mutation right after R-ACTOR:

- **(a)** a `reading` cannot be *born* confirmed. `confirmed=True` requires
  `mut.actor == student:{owner}` **and** `confirmed_by == mut.actor` **and** a
  timestamp.
- **(b)** a record field the AI *proposed* (grade, holder_name, type, …) may
  only *change to the proposed value* when the reading is confirmed in the
  same mutation, by the owner. No service, delegate, or admin can copy AI
  output onto the record. (A brand-new doc whose *declared* label agrees
  with the reader is fine: the student declared it; the AI merely
  concurred.)
- **(c)** confirmation is write-once: no re-confirming, no re-attributing,
  no editing `proposed` after the fact.

Tested from **four directions** in `tests/test_harness_vault.py`: service
confirm → rejected; delegate confirm → rejected; raw PATCH copying the
value (by service *and* by owner) → rejected; service minting a
confirmed reading → rejected. Then owner confirm → accepted; second
confirm → rejected.

---

## Cost model (why this is the affordable design)

- **Model calls:** one per intake, over a truncated text preview per file
  (`_MAX_PREVIEW = 4000` chars). Low single-digit euro-cents per bundle at
  2026 prices. Negligible against a consultant.
- **Human time:** the student is the first reviewer (they confirm their own
  readings). Staff only see `needs_human` and `BLOCK` cases. Threshold is
  a config knob (`HarnessConfig.threshold`, default 0.75) — tune it with
  data, not opinions.
- **Being wrong:** wrong-in-pencil costs nothing (the student corrects it,
  the trail shows both). Wrong-in-ink cannot happen without a human
  signature. That asymmetry is what lets us deploy eyes everywhere
  aggressively.

---

## What the harness deliberately does NOT do (yet)

- **No images/PDF bytes.** Readers get text. Real OCR/vision is a reader
  concern (the `content` field becomes a data-URI or an object key), not a
  kernel change. Filed in ROLLOUT.md.
- **No retries against the model.** One shot; fallback on failure. Retries
  are cheap to add in `HttpLLMReader` once we have latency data.
- **No cross-document reasoning.** `document.read` is per-file. QC-style
  comparisons (name across docs vs profile) are the **4.2** task.
- **No prompt tests against a live model.** The stub proves the *leash*;
  prompt quality is measured separately (a small labelled bundle set is the
  next thing to build once a real reader is wired).

---

## Status

| Build | Agent | Task | Status |
|-------|-------|------|--------|
| 4.1 | DocumentVaultAgent | `document.read` | **SHIPPED** — [agents/DocumentVaultAgent.md](agents/DocumentVaultAgent.md) |
| 4.2 | DocumentQCAgent | `document.qc` | **SHIPPED** — [agents/DocumentQCAgent.md](agents/DocumentQCAgent.md) · fixed the 4.1 cross-script false positive |
| 4.3 | TranslatorAgent | `translation.check` | **SHIPPED** — [agents/TranslatorAgent.md](agents/TranslatorAgent.md) · Failure C finally has a detector |
| 4.4 | QualificationAgent | `qualification.read` | **SHIPPED** — [doc](agents/QualificationAgent.md) |
| 4.5 | AdmissionRouteAgent | `route.explain` | **SHIPPED** — [doc](agents/AdmissionRouteAgent.md) |
| 4.6 | ProgrammeDiscoveryAgent | `programme.match` | **SHIPPED** — [doc](agents/ProgrammeDiscoveryAgent.md) · catalogue JSON/CSV/XLSX |
| 4.7 | VisaAgent + ConsularRoutingAgent | `visa.dossier` | **SHIPPED** — [doc](agents/VisaAgent.md) |
| 4.8 | TrackingAgent + CaseManagerAgent | `case.explain` | **SHIPPED** — [doc](agents/CaseExplain.md) |
| 4.9 | MonitoringAgent + EscalationAgent | `case.anomaly` | **SHIPPED** — [doc](agents/CaseAnomaly.md) |
| 4.10 | HousingAgent / AnmeldungAgent / ResidencePermitAgent | `form.read` | **SHIPPED** — [doc](agents/FormRead.md) · rollout of the planned reads/explains/watches chairs complete |
| 4.11 | InsuranceAgent + LanguageAgent | `form.read` (insurance) · `language.explain` | **SHIPPED** — [doc](agents/InsuranceLanguage.md) · the two "maybe later" chairs ride the 4.10 leash |
| 6.1 | the student UI (`/app`) | — (no model; renders the stop card) | **SHIPPED** — [spec](../ui/UX.md) · one static page over the JSON API; owner-only Sign, proposals until confirmed, `POST /case/{id}/world` records third-party decisions with reporter provenance |
| 6.0 | the whole spine (one button) | — (no model; pure planner) | **SHIPPED** — [doc](AUTOPILOT.md) · drives to the next human/world stop, hands over a stop card; gates two-phase via PENDING approvals; one `autopilot.drove` row per drive |
| 5.1 | all 30 (cross-calls via the dispatcher) | — (no model; `ctx.ask`) | **SHIPPED** — [doc](DISPATCH.md) · allow-listed graph, never Payment/Privacy, depth 3 / fan-out 8 / no cycles, silent sub-calls, tree in `basis.calls` |
| 5.0 | OutreachAgent (new, 30th chair) | `outreach.assist` | **SHIPPED** — [doc](agents/OutreachAgent.md) · research / draft / classify, never send · 30/30 harnessed |
| 4.12 | the twelve "counts & pays" chairs (Payment, Finance, DeadlineManager, UniAssist, UniversityPortal, VPDPreparation, Travel, Enrolment, CourseRegistration, Orientation, StudentServices, PrivacyGDPR) | `status.narrate` | **SHIPPED** — [doc](agents/StatusNarrate.md) · narrates the decided receipt; never decides · 29/29 harnessed |
