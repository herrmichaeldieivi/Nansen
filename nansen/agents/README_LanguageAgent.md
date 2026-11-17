# LanguageAgent — README (Build 4.11, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_application.py` |
| Harness task | `language.explain` |
| Chair type | explains |
| Rules | `nansen/data/language_rules.json` v2026.09.0: CEFR ladder, default thresholds/accepted certificates per language (catalogue row wins), `known_certificates` veto list, planning rows (12 weeks/level, 12 weeks booking lead — illustrative) |
| Full documentation | [`docs/harness/agents/InsuranceLanguage.md`](../../docs/harness/agents/InsuranceLanguage.md) |
| Tests | `tests/test_harness_forms2.py` (10, shared by the two 4.11 chairs) |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_forms2.py` |

## The three layers

1. **Robot floor** — the engine decides `READY` / `CONDITIONAL` / `PREPARATION_NEEDED` from the ladder, the programme's threshold and accepted certificates, and sizes the plan with the planning rows; output gains `threshold`, `gap_levels`, `rules_cited`, `rules_version`. Legacy keys intact; a call without a `programme_id` never touches the model.
2. **AI eyes + voice** (advisory) — explains in ≤ 120 plain words what the level means for THIS programme, which **accepted** certificate fits, what to do first — citing rule ids and `programme:<id>`. Vetoes: names a certificate family not on the accepted list (`rejected:names_unaccepted_certificate`), names another status, claims the requirement is met when not READY, estimates any duration other than the planning numbers, states a date not in the input. Advisory text stored on `language.explanation*` / `language.reading`; `language.status` is always the floor's.
3. **Human** — the student reads the explanation; nothing lands from it, so there is no confirmation step (and therefore no R-AI-ADVISORY clause — documented limit). Staff see `needs_human` / `unverified` statuses in the ledger basis.

## What the AI can never do here

- Change the status, mark a requirement MET, add or drop an accepted certificate, promise a test date or a result.
- Estimate preparation time beyond the planning rows it was shown.
- Cite an id it was not shown (stripped into `uncited[]`, `needs_human`); act without provenance (`reader`, `prompt_version`, `confidence`, `rules_version` in the ledger `basis`).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_forms2.py -k "language"
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_forms2.py
```
