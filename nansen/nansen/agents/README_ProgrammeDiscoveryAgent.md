# ProgrammeDiscoveryAgent — README (Build 4.6, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_application.py` · catalogue loader `nansen/core/catalogue.py` |
| Harness task | `programme.match` |
| Chair type | explains — orders options; never adds one, never picks one |
| Full documentation | [`docs/harness/agents/ProgrammeDiscoveryAgent.md`](../../docs/harness/agents/ProgrammeDiscoveryAgent.md) |
| Tests | `tests/test_harness_programmes.py (18)`, `tests/test_api.py` (catalogue ×3) |
| Demo | `python3 -m demo.demo_harness_programmes` |

## The catalogue — JSON, CSV or XLSX

Staff keep the programme list in a spreadsheet; the loader turns it into the same rows the system already speaks, validates every row, and stamps a content-hash version.

```bash
curl -s localhost:8000/catalogue/template.xlsx -o programmes.xlsx          # edit in Excel / LibreOffice
curl -s -H "Authorization: Bearer $ADMIN" -F file=@programmes.xlsx localhost:8000/catalogue/validate   # dry run
curl -s -H "Authorization: Bearer $ADMIN" -F file=@programmes.xlsx localhost:8000/catalogue            # activate (409 if any row is bad)
curl -s localhost:8000/catalogue                                            # {"version": "programmes.xlsx@<sha>", ...}
```

Header aliases (`Programme ID`, `Uni`, `Programme`, `Apply via`, `Min grade`, `Semesterbeitrag`…), German cells (`15.07.2026`, `358,00`, `ja`), `|`-separated lists, blank rows and named sheets are all understood. A bad row is reported with its row number and problems — never fixed, never silently dropped.

## The three layers

1. **Robot floor** — the deterministic filter (field/degree/HZB/grade scoring, unchanged since Build 3) over the active catalogue → shortlist of ≤5 with scores. Floor findings `CATALOGUE_ROWS_REJECTED` WARN, `NO_STRONG_MATCH` WARN.
2. **AI voice** (advisory) — re-orders the shortlist for this student, attaches `PROGRAMME_FIT` / `_LANGUAGE_GAP` / `_REQUIREMENT_GAP` / `_DEADLINE_TIGHT` notes per programme, explains its #1 citing programme ids. Kernel rule 7 covers `ranked`: an id not on the shortlist is stripped, `needs_human` set, order falls back to the floor's. Garbage/outage ⇒ floor order.
3. **Human** — `EligibilityService.select()` accepts only shortlist ids; the AI's #1 has no special status.

## What the AI can never do here

- Add, rename or recommend a programme the filter excluded; change a score or a fact; select.
- See the whole catalogue or the case — only the ≤5-row shortlist + profile.

## Ledger

`programmes.discovered` basis `{engine: "programme-filter", catalogue_version, ranked_by, reader, confidence, needs_human, explanation_status, cited, prompt_version}`; case `programmes.catalogue_version`, `programmes.shortlist[*].rank/floor_rank/ai_notes`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_programmes.py
NANSEN_READER=stub python3 -m demo.demo_harness_programmes
```
