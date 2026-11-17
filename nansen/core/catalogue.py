"""Programme catalogue — one loader, three formats (JSON, CSV, XLSX).

Universities and staff maintain programme lists in spreadsheets, not JSON.
This module turns any of the three into the SAME row shape the rest of the
system already speaks (`programmes.json`), validates every row at load time,
and stamps the result with a content hash so a shortlist can say which
catalogue it came from.

Design rules (it is FLOOR code — deterministic, no model anywhere near it):
- A row that fails validation is REPORTED, never silently dropped or "fixed".
- Column names are normalised (case/space/punctuation-insensitive) and common
  spreadsheet aliases are accepted (`Programme ID`, `program_id`, `Uni`...).
- Lists (subject requirements, language certificates, special tests) are
  `|`- or `;`-separated cells. Booleans accept yes/no/true/false/1/0/x/✓.
- `catalogue_version` is `<source>@<sha256[:12]>` — the ledger records it.
- Nothing here writes. Nothing here imports the spine.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
DEFAULT_SOURCE = os.path.join(DATA, "programmes.json")

# canonical columns -------------------------------------------------------------
REQUIRED = ("programme_id", "university", "degree", "field_of_study", "language")
OPTIONAL_STR = ("faculty", "hzb_requirement", "application_route", "deadline", "international_deadline",
                "city", "source_note", "translation", "semester_start")
OPTIONAL_FLOAT = ("grade_requirement", "tuition_fee", "semester_fee")
OPTIONAL_BOOL = ("vpd_required", "conditional_language", "nc_required",
                 "digital_upload", "certified_copy_at_application", "original_at_enrolment")
OPTIONAL_LIST = ("subject_requirements", "language_cert_required", "special_tests")
CERTIFICATION_KEYS = ("digital_upload", "certified_copy_at_application", "original_at_enrolment", "translation")

DEGREES = {"BACHELOR", "MASTER", "STATE_EXAM", "DIPLOMA", "PHD"}
LANGUAGES = {"GERMAN", "ENGLISH", "GERMAN_ENGLISH"}
HZB = {"DIRECT_GENERAL", "SUBJECT_RESTRICTED", "STUDIENKOLLEG"}
ROUTES = {"DIRECT", "UNI_ASSIST", "HOCHSCHULSTART", "STUDIENKOLLEG", ""}

ALIASES = {
    "programme_id": ("programme_id", "program_id", "programid", "id", "code", "programme_code", "program_code"),
    "university": ("university", "uni", "institution", "hochschule", "universitat", "universität"),
    "faculty": ("faculty", "fakultat", "fakultät", "department", "school"),
    "degree": ("degree", "degree_level", "level", "abschluss"),
    "field_of_study": ("field_of_study", "field", "subject", "programme", "program", "programme_name",
                       "program_name", "course", "studiengang", "title"),
    "language": ("language", "teaching_language", "language_of_instruction", "sprache", "unterrichtssprache"),
    "hzb_requirement": ("hzb_requirement", "hzb", "hzb_required", "admission_requirement"),
    "grade_requirement": ("grade_requirement", "min_grade", "minimum_grade", "grade_min", "gpa_requirement",
                          "min_gpa", "grade_percent"),
    "subject_requirements": ("subject_requirements", "subjects", "required_subjects", "subject_requirement"),
    "language_cert_required": ("language_cert_required", "language_certificates", "language_certs", "language_cert",
                               "language_requirement", "language_requirements", "certs"),
    "application_route": ("application_route", "route", "via", "apply_via", "application_via"),
    "vpd_required": ("vpd_required", "vpd", "needs_vpd"),
    "conditional_language": ("conditional_language", "language_conditional", "conditional_admission_language"),
    "deadline": ("deadline", "application_deadline", "bewerbungsfrist", "deadline_eu"),
    "international_deadline": ("international_deadline", "deadline_international", "deadline_non_eu",
                               "international_application_deadline", "non_eu_deadline"),
    "tuition_fee": ("tuition_fee", "tuition", "tuition_eur", "fee", "fees"),
    "semester_fee": ("semester_fee", "semester_contribution", "semesterbeitrag", "semester_fee_eur"),
    "nc_required": ("nc_required", "nc", "numerus_clausus", "restricted_admission"),
    "special_tests": ("special_tests", "tests", "aptitude_test", "entrance_test", "special_test"),
    "city": ("city", "stadt", "location", "town"),
    "source_note": ("source_note", "source", "note", "notes", "quelle"),
    "digital_upload": ("digital_upload", "certification_digital_upload", "upload_digital"),
    "certified_copy_at_application": ("certified_copy_at_application", "certification_certified_copy_at_application",
                                      "certified_copy", "certified_copies_at_application"),
    "original_at_enrolment": ("original_at_enrolment", "certification_original_at_enrolment", "originals_at_enrolment",
                              "original_at_enrollment"),
    "translation": ("translation", "certification_translation", "translation_requirement", "translations"),
}
_ALIAS_INDEX = {alias: canon for canon, aliases in ALIASES.items() for alias in aliases}

_TRUE = {"true", "yes", "y", "1", "x", "✓", "ja", "required", "req"}
_FALSE = {"false", "no", "n", "0", "", "nein", "-", "none", "not required", "optional"}


def _norm_header(h: Any) -> str:
    h = str(h or "").strip().lower()
    h = re.sub(r"[\s\-./()]+", "_", h)
    h = re.sub(r"_+", "_", h).strip("_")
    return _ALIAS_INDEX.get(h, h)


def _split_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    s = str(v).strip()
    if not s or s.lower() in ("none", "-", "[]"):
        return []
    if s.startswith("["):
        try:
            return [str(x).strip() for x in json.loads(s)]
        except json.JSONDecodeError:
            pass
    return [p.strip() for p in re.split(r"[|;]", s) if p.strip()]


def _to_bool(v: Any, col: str, problems: list[str]) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    problems.append(f"{col}: cannot read '{v}' as yes/no")
    return False


def _to_float(v: Any, col: str, problems: list[str]) -> float:
    if v is None or str(v).strip() in ("", "-", "none", "None"):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("€", "").replace("EUR", "").replace("%", "").replace(" ", "")
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        problems.append(f"{col}: cannot read '{v}' as a number")
        return 0.0


def _to_date(v: Any, col: str, problems: list[str]) -> str:
    if v is None or str(v).strip() in ("", "-", "none"):
        return ""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s)   # 15.07.2026 or 15/07/2026 (day first — German)
    if m:
        d, mo, y = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"
    m = re.fullmatch(r"(\d{4})[./](\d{1,2})[./](\d{1,2})", s)
    if m:
        y, mo, d = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"
    problems.append(f"{col}: cannot read '{v}' as a date (use YYYY-MM-DD or DD.MM.YYYY)")
    return ""


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


@dataclass
class Catalogue:
    programmes: list[dict]
    source: str                      # file name or label
    fmt: str                         # json | csv | xlsx
    version: str                     # <source>@<sha12>
    rejected: list[dict] = field(default_factory=list)   # [{row, programme_id?, problems:[...]}]
    warnings: list[str] = field(default_factory=list)
    columns_seen: list[str] = field(default_factory=list)
    unknown_columns: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.programmes) and not self.rejected

    def summary(self) -> dict:
        return {"source": self.source, "format": self.fmt, "version": self.version,
                "programmes": len(self.programmes), "rejected": len(self.rejected),
                "unknown_columns": self.unknown_columns, "warnings": self.warnings}


# --- row normalisation -----------------------------------------------------------
def normalise_row(raw: dict, row_no: int) -> tuple[dict | None, list[str]]:
    """One spreadsheet/JSON row → canonical programme dict, or None + problems."""
    problems: list[str] = []
    row = {_norm_header(k): v for k, v in raw.items()}
    # nested JSON certification block, if present
    cert_in = row.pop("certification", None)
    if isinstance(cert_in, dict):
        for k in CERTIFICATION_KEYS:
            if k in cert_in and k not in row:
                row[k] = cert_in[k]
    out: dict[str, Any] = {}
    for col in REQUIRED:
        v = row.get(col)
        if v is None or str(v).strip() == "":
            if col == "programme_id" and row.get("university") and row.get("field_of_study") and row.get("degree"):
                v = f"{_slug(str(row['university']))}-{_slug(str(row['degree']))[:3]}-{_slug(str(row['field_of_study']))}"
            else:
                problems.append(f"{col}: missing")
                continue
        out[col] = str(v).strip()
    if problems:
        return None, problems
    out["programme_id"] = _slug(out["programme_id"]) or out["programme_id"]
    out["degree"] = out["degree"].upper().replace(" ", "_").replace("BSC", "BACHELOR").replace("MSC", "MASTER") \
        .replace("BA", "BACHELOR").replace("MA", "MASTER").replace("STAATSEXAMEN", "STATE_EXAM").replace("BACHELORCHELOR", "BACHELOR") \
        .replace("MASTERSTER", "MASTER")
    if out["degree"] not in DEGREES:
        problems.append(f"degree: '{out['degree']}' not in {sorted(DEGREES)}")
    lang = out["language"].upper().replace(" ", "_").replace("/", "_").replace("+", "_").replace("&", "_")
    lang = {"DE": "GERMAN", "EN": "ENGLISH", "DEUTSCH": "GERMAN", "ENGLISCH": "ENGLISH", "DE_EN": "GERMAN_ENGLISH",
            "GERMAN_AND_ENGLISH": "GERMAN_ENGLISH", "ENGLISH_GERMAN": "GERMAN_ENGLISH"}.get(lang, lang)
    if lang not in LANGUAGES:
        problems.append(f"language: '{out['language']}' not in {sorted(LANGUAGES)}")
    out["language"] = lang
    for col in OPTIONAL_STR:
        if col in CERTIFICATION_KEYS:
            continue
        v = row.get(col)
        out[col] = "" if v is None else str(v).strip()
    out["hzb_requirement"] = (out["hzb_requirement"] or "DIRECT_GENERAL").upper().replace(" ", "_").replace("-", "_")
    if out["hzb_requirement"] not in HZB:
        problems.append(f"hzb_requirement: '{out['hzb_requirement']}' not in {sorted(HZB)}")
    out["application_route"] = out["application_route"].upper().replace("-", "_").replace(" ", "_").replace("UNIASSIST", "UNI_ASSIST")
    if out["application_route"] not in ROUTES:
        problems.append(f"application_route: '{out['application_route']}' not in {sorted(r for r in ROUTES if r)}")
    for col in ("deadline", "international_deadline"):
        out[col] = _to_date(row.get(col), col, problems)
    if not out["international_deadline"]:
        out["international_deadline"] = out["deadline"]
    for col in OPTIONAL_FLOAT:
        out[col] = _to_float(row.get(col), col, problems)
    for col in OPTIONAL_BOOL:
        if col in CERTIFICATION_KEYS:
            continue
        out[col] = _to_bool(row.get(col), col, problems)
    for col in OPTIONAL_LIST:
        out[col] = _split_list(row.get(col))
    out["certification"] = {
        "digital_upload": _to_bool(row.get("digital_upload", True), "digital_upload", problems),
        "certified_copy_at_application": _to_bool(row.get("certified_copy_at_application", False),
                                                  "certified_copy_at_application", problems),
        "original_at_enrolment": _to_bool(row.get("original_at_enrolment", True), "original_at_enrolment", problems),
        "translation": str(row.get("translation") or "certified").strip().lower(),
    }
    if out["grade_requirement"] > 100:
        problems.append("grade_requirement: above 100 (expected a percent)")
    return (None, problems) if problems else (out, [])


# --- readers ----------------------------------------------------------------------
def _read_csv(data: bytes) -> tuple[list[dict], list[str]]:
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    rows = [{k: v for k, v in r.items() if k is not None} for r in reader]
    return rows, list(reader.fieldnames or [])


def _read_xlsx(data: bytes, sheet: str | None = None) -> tuple[list[dict], list[str]]:
    try:
        import openpyxl  # optional dependency — only needed for spreadsheets
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("openpyxl is required to read .xlsx catalogues (pip install openpyxl)") from exc
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    headers: list[str] = []
    for first in it:
        if first and any(c is not None and str(c).strip() for c in first):
            headers = [str(c).strip() if c is not None else "" for c in first]
            break
    rows = []
    for vals in it:
        if not vals or all(v is None or str(v).strip() == "" for v in vals):
            continue
        rows.append({h: v for h, v in zip(headers, vals) if h})
    return rows, headers


def _read_json(data: bytes) -> tuple[list[dict], list[str]]:
    obj = json.loads(data.decode("utf-8"))
    rows = obj["programmes"] if isinstance(obj, dict) else obj
    if not isinstance(rows, list):
        raise ValueError("JSON catalogue must be a list or {'programmes': [...]}")
    cols = sorted({k for r in rows if isinstance(r, dict) for k in r})
    return rows, cols


def _detect(name: str, data: bytes) -> str:
    ext = os.path.splitext(name.lower())[1]
    if ext in (".xlsx", ".xlsm"):
        return "xlsx"
    if ext == ".csv" or ext == ".tsv":
        return "csv"
    if ext == ".json":
        return "json"
    if data[:2] == b"PK":
        return "xlsx"
    head = data.lstrip()[:1]
    if head in (b"[", b"{"):
        return "json"
    return "csv"


def load_catalogue_bytes(data: bytes, name: str = "catalogue", sheet: str | None = None) -> Catalogue:
    fmt = _detect(name, data)
    if fmt == "xlsx":
        rows, cols = _read_xlsx(data, sheet)
    elif fmt == "json":
        rows, cols = _read_json(data)
    else:
        rows, cols = _read_csv(data)
    programmes, rejected, warnings = [], [], []
    seen: dict[str, int] = {}
    for i, raw in enumerate(rows, start=2 if fmt != "json" else 1):
        if not isinstance(raw, dict):
            rejected.append({"row": i, "problems": ["row is not an object"]})
            continue
        prog, problems = normalise_row(raw, i)
        if prog is None:
            rejected.append({"row": i, "programme_id": str(raw.get("programme_id") or raw.get("Programme ID") or ""),
                             "problems": problems})
            continue
        if prog["programme_id"] in seen:
            rejected.append({"row": i, "programme_id": prog["programme_id"],
                             "problems": [f"duplicate programme_id (first seen row {seen[prog['programme_id']]})"]})
            continue
        seen[prog["programme_id"]] = i
        programmes.append(prog)
    normed_cols = [_norm_header(c) for c in cols]
    known = set(ALIASES) | {"certification"}
    unknown = sorted({c for c in normed_cols if c and c not in known})
    if unknown:
        warnings.append(f"ignored unknown columns: {unknown}")
    if not programmes:
        warnings.append("catalogue has no valid programmes")
    digest = hashlib.sha256(data).hexdigest()[:12]
    return Catalogue(programmes=programmes, source=os.path.basename(name), fmt=fmt,
                     version=f"{os.path.basename(name)}@{digest}", rejected=rejected, warnings=warnings,
                     columns_seen=cols, unknown_columns=unknown)


def load_catalogue(path: str = DEFAULT_SOURCE, sheet: str | None = None) -> Catalogue:
    with open(path, "rb") as f:
        return load_catalogue_bytes(f.read(), name=path, sheet=sheet)


# --- process-wide active catalogue (admin-uploaded overrides the file) ------------------
_ACTIVE: Catalogue | None = None


def set_active(cat: Catalogue | None) -> None:
    """Admin action: make an uploaded catalogue the one discovery reads.
    Rejected rows never enter; the caller decides whether a partial upload is acceptable."""
    global _ACTIVE
    _ACTIVE = cat


def active() -> Catalogue:
    return _ACTIVE if _ACTIVE is not None else load_catalogue()


# --- template for staff ------------------------------------------------------------
TEMPLATE_COLUMNS = ["programme_id", "university", "faculty", "degree", "field_of_study", "language",
                    "hzb_requirement", "grade_requirement", "subject_requirements", "language_cert_required",
                    "application_route", "vpd_required", "conditional_language", "deadline", "international_deadline",
                    "tuition_fee", "semester_fee", "nc_required", "special_tests", "city",
                    "digital_upload", "certified_copy_at_application", "original_at_enrolment", "translation", "semester_start", "source_note"]


def to_rows(programmes: Iterable[dict]) -> list[dict]:
    """Canonical programmes → flat spreadsheet rows (lists joined with '|')."""
    out = []
    for p in programmes:
        cert = p.get("certification") or {}
        row = {c: p.get(c, "") for c in TEMPLATE_COLUMNS if c not in CERTIFICATION_KEYS}
        for k in CERTIFICATION_KEYS:
            row[k] = cert.get(k, "")
        for k in OPTIONAL_LIST:
            row[k] = "|".join(p.get(k) or [])
        out.append({c: row.get(c, "") for c in TEMPLATE_COLUMNS})
    return out


def write_csv(programmes: Iterable[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=TEMPLATE_COLUMNS)
    w.writeheader()
    for r in to_rows(programmes):
        w.writerow(r)
    return buf.getvalue().encode("utf-8")


def write_xlsx(programmes: Iterable[dict], sheet: str = "programmes") -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(TEMPLATE_COLUMNS)
    for r in to_rows(programmes):
        ws.append([r[c] for c in TEMPLATE_COLUMNS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
