# ProgrammeDiscoveryAgent — harnessed (Build 4.6)

**Task:** `programme.match` · **Prompt version:** `2026.09.6` · **Chair type:** *explains* — orders options; never adds one, never picks one

## In one breath

The catalogue is a **file staff can maintain — JSON, CSV or XLSX** — loaded by one validator and versioned by content hash. The deterministic filter decides which programmes make the shortlist and their scores. The AI may **re-order** that shortlist for this particular student, attach a one-line fit note and gap warnings per programme, and explain its #1 — citing programme ids. It cannot add a programme the filter excluded (rule 7 strips it and drops the order back to the floor's), cannot change a score or a fact, and cannot select: the choice is the student's click.

## Part A — the catalogue (`nansen/core/catalogue.py`, floor)

| | |
|---|---|
| Formats | `.json` (list or `{"programmes": [...]}`), `.csv` (`,` `;` tab or `|` — sniffed; UTF-8 with or without BOM), `.xlsx` (first sheet or `sheet=` by name; blank rows skipped) |
| Header aliases | case/space/punctuation-insensitive; `Programme ID`/`program_id`/`code` → `programme_id`; `Uni`/`Hochschule` → `university`; `Programme`/`Studiengang`/`course` → `field_of_study`; `Apply via`/`route` → `application_route`; `Min grade`/`GPA requirement` → `grade_requirement`; `Semesterbeitrag` → `semester_fee`… (full table in `ALIASES`) |
| Cell formats | degrees `BSc/Bachelor/MSc/Staatsexamen` → canonical; languages `DE/EN/Deutsch/German+English` → canonical; dates `2026-07-15`, `15.07.2026`, `15/07/2026` → ISO; numbers `358,00`, `€358`, `70%`; booleans `yes/no/ja/nein/x/✓/1/0`; lists `A|B` or `A;B` |
| Missing id | generated `<uni>-<deg3>-<field>` slug when university + degree + field are present |
| Validation | required: id, university, degree, field, language. Enumerations checked (degree, language, HZB, route). Bad number/date/boolean → problem. Duplicate id → second row rejected. |
| Rejections | **reported, never fixed or dropped silently** — `Catalogue.rejected = [{row, programme_id, problems[]}]`; the agent raises floor finding `CATALOGUE_ROWS_REJECTED` (WARN) |
| Unknown columns | ignored with a warning (staff may keep internal columns) |
| Version | `<filename>@<sha256[:12]>` of the raw bytes — lands on the case (`programmes.catalogue_version`) and in the ledger basis |
| Active catalogue | `catalogue.active()` = admin-uploaded override or `nansen/data/programmes.json`; `set_active(None)` resets |
| Templates | `nansen/data/programmes_template.csv` / `.xlsx`; `GET /catalogue/template.csv|xlsx` |

### API (admin key for writes)
- `GET /catalogue` — what discovery reads now (source, format, version, rejected count)
- `GET /catalogue/programmes` — the rows
- `GET /catalogue/template.csv` · `GET /catalogue/template.xlsx` — download-edit-reupload
- `POST /catalogue/validate` (multipart `file`, optional `?sheet=`) — dry run: problems per row, preview. Changes nothing.
- `POST /catalogue` (multipart `file`, `?sheet=`, `?allow_partial=false`) — activate. **Refuses with 409 if any row is rejected** unless `allow_partial=true` — a typo cannot silently shrink the catalogue. Publishes `catalogue.activated`.
- `DELETE /catalogue` — back to the file on disk.

Per-call override without touching the active catalogue: `EligibilityService.discover(case_id, field, catalogue={"path": ...} | {"name": "x.xlsx", "bytes": ..., "sheet": ...})`.

## Part B — the agent

**Floor** — `_score` is the unchanged Build-3 scoring (field −60, degree −50, HZB −15/−40/−70, grade −45); top 5 by score then id. Floor findings: `CATALOGUE_ROWS_REJECTED` WARN, `NO_STRONG_MATCH` WARN. Unreadable file / empty catalogue → `blocked`.

**Voice (AI)** — sees `{profile (field, degree, GPA, language levels), hzb_category, shortlist (≤5, facts + filter score + notes), catalogue_version, today}`. Never the whole catalogue, never the case. Returns `ranked` (ids best-first), per-programme findings `PROGRAMME_FIT` INFO / `PROGRAMME_LANGUAGE_GAP` WARN / `PROGRAMME_REQUIREMENT_GAP` WARN / `PROGRAMME_DEADLINE_TIGHT` WARN (attached as `ai_notes` on each programme), `explanation` + `cited_rules`.

**Applying the voice, bounded:**
- `ranked` is filtered to the shortlist ids (kernel rule 7 covers `ranked` too: unknown ids → `uncited`, `needs_human`).
- A partial ranking is completed with the floor's order for the rest.
- `needs_human` (low confidence, or anything stripped) ⇒ `ranked_by = "floor"` — doubt never re-orders.
- Every programme keeps `match_score`, `floor_rank` and `rank` so the UI can show "the filter said #2, the counsellor says #1, here's why".

**Human** — `EligibilityService.select()` accepts only ids on the shortlist; the AI's #1 has no special status. `programmes.selected` stays empty until the student clicks.

## Ledger
`programmes.discovered` basis: `{engine: "programme-filter", catalogue_version, ranked_by, reader, confidence, needs_human, explanation_status, cited, prompt_version}`. Case: `programmes.shortlist[*]` (+`rank`, `floor_rank`, `ai_notes`), `programmes.catalogue_version`, `programmes.explanation`, `programmes.explanation_status`.

## Tests
`tests/test_harness_programmes.py` (18): catalogue ×5 (three-format equivalence, aliases/formats, bad rows, xlsx sheets/blank rows/generated ids, unknown columns) · agent floor ×3 · voice ×2 · leash ×4 (smuggler, partial rank, low confidence, garbage/outage) · spine ×2. `tests/test_api.py` +3 (public reads/templates, admin upload + reset, partial refusal + validate + xlsx + junk). Suite **238 passed**.

## Demo
`python3 -m demo.demo_harness_programmes`

## Known limits (→ FOLLOW_UP F-13)
- Language-gap logic lives in the model's findings; the floor does not compare `language_cert_required` with the student's CEFR level (a small deterministic table would move that to the floor).
- `PROGRAMME_DEADLINE_TIGHT` needs `today` in the payload; the service passes it only when given.
- The active-catalogue override is process memory (like API keys) — a restart returns to the file. Production: store the uploaded bytes + version.
- XLSX formulas are read as cached values (`data_only=True`); a sheet saved without cached values yields blanks.

## Changelog
- **2026.09.6** — harnessed; catalogue loader JSON/CSV/XLSX with validation + content-hash version; `/catalogue` endpoints; `Reading.ranked` + rule 7 on ranked ids.
