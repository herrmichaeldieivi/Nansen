"""Shared harness plumbing for the `form.read` chairs (Build 4.10).

HousingAgent (mode `lease`), AnmeldungAgent (mode `anmeldung`) and ResidencePermitAgent
(mode `permit`) all READ a form or contract and hand back proposals. Same pattern as the
DocumentVault (4.1): the AI's `fields` are a proposal with a receipt (`confirmed: False`);
they land on the case only when the owning student confirms them (`confirm_form_reading`),
and R-AI-ADVISORY enforces that in the spine.

This module holds what the three chairs share:
  * robot floor checks over the DECLARED form facts (deposit cap, notice period, Anmeldung
    deadline, permit validity) — every finding cites the versioned rule id it rests on
  * the read call (payload minimisation: the documents, the case facts the form must match,
    and the rule rows — never the ledger or approvals)
  * the voice veto: an explanation may not tell the student to sign / pay / transfer / register /
    submit, may not state a number that is neither in the documents nor in the rules, may not
    state a date it was not given, may not estimate durations
  * the record shape stored on the case (`<section>.reading`)
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from ..core.policy import get_form_rules
from ..harness import Finding, Severity, harness_for
from .case_voice import case_voice, dates_in, durations_in, parse_day, reading_dict

MAX_TEXT = 6000
_MONEY = re.compile(r"(?:€|eur\s?)\s?([0-9][0-9.,]*)|([0-9][0-9.,]*)\s?(?:€|eur\b|euro)", re.I)
_DIRECTIVE = re.compile(
    r"\b(sign|countersign|pay|transfer|wire|send (?:the )?(?:money|deposit|rent)|register now|submit|hand in|"
    r"accept (?:the|this) (?:offer|contract|lease)|book (?:the|an) appointment now)\b", re.I)
_DIRECTIVE_CUES = ("do not", "don't", "never", "before you", "should not", "must not", "not ", "without", "until", "whether", "if you")


def _digits(raw: str) -> str:
    """Canonical integer digits of a written number: cents dropped ("350,00" → "350"), thousands
    separators removed ("1.400" → "1400"), leading zeros dropped."""
    raw = re.sub(r"[.,]\d{1,2}$", "", (raw or "").strip())
    d = re.sub(r"[^0-9]", "", raw)
    return (d.lstrip("0") or "0") if d else ""


def amounts_in(text: str) -> set[str]:
    out = set()
    for m in _MONEY.finditer(text or ""):
        raw = (m.group(1) or m.group(2) or "").rstrip(".,")
        d = _digits(raw)
        if len(d) >= 2:
            out.add(d)
    return out


def allowed_numbers(*sources) -> set[str]:
    """Digit-strings the voice may quote: any number appearing in the documents' text, the declared
    facts, or the rule rows (values), in any formatting."""
    allowed: set[str] = set()
    for src in sources:
        if src is None:
            continue
        if isinstance(src, (list, tuple, set)):
            allowed |= allowed_numbers(*src)
        elif isinstance(src, dict):
            allowed |= allowed_numbers(*src.values())
        elif isinstance(src, bool):
            continue
        elif isinstance(src, (int, float)):
            d = _digits(str(int(round(src)))) if float(src).is_integer() else _digits(str(src))
            if d:
                allowed.add(d)
        else:
            for m in re.finditer(r"[0-9][0-9.,]*", str(src)):
                d = _digits(m.group(0).rstrip(".,"))
                if len(d) >= 2:
                    allowed.add(d)
    return allowed


def numbers_in(text: str) -> set[str]:
    """Every number of 2+ canonical digits in the text (money or not): ids, counts, amounts, years."""
    out = set()
    for m in re.finditer(r"[0-9][0-9.,]*", text or ""):
        d = _digits(m.group(0).rstrip(".,"))
        if len(d) >= 2:
            out.add(d)
    return out


def directive_in(text: str, rx=None) -> bool:
    """A directive verb aimed at the student that is not negated / conditional in the 5 words before."""
    for m in (rx or _DIRECTIVE).finditer(text or ""):
        before = (text[max(0, m.start() - 40):m.start()]).lower()
        tail = " ".join(before.split()[-5:])
        if any(c in tail for c in _DIRECTIVE_CUES):
            continue
        return True
    return False


_WORDNUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10", "twelve": "12"}
_DUR_PARTS = re.compile(r"^(\w+|a few|few|a couple of|couple of|several)\s*(?:[-–]|to)?\s*(?:\d+\s*)?(?:business|working|calendar)?\s*(day|week|month)s?$", re.I)


def rule_durations(rules: list[dict], *texts: str) -> set[tuple[str, str]]:
    """(number, unit) pairs the voice may say as a duration: rule values with a day/week/month unit
    ("3 months" deposit cap, "14 days" deadline) and any duration literally present in the documents."""
    out: set[tuple[str, str]] = set()
    for r in rules:
        unit = str(r.get("unit", "")).lower()
        kind = next((u for u in ("month", "week", "day") if unit.startswith(u)), None)
        val = r.get("value")
        if kind and isinstance(val, (int, float)) and not isinstance(val, bool):
            out.add((str(int(val)), kind))
        elif isinstance(val, dict) and unit.startswith("per_year"):
            for v in val.values():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.add((str(int(v)), "day"))
    for t in texts:
        for d in durations_in(t or ""):
            m = _DUR_PARTS.match(d.strip())
            if m:
                out.add((_WORDNUM.get(m.group(1).lower(), m.group(1)), m.group(2).lower()))
    return out


def form_voice(reading, *, anchor_ids: list[str], allowed_nums: set[str], allowed_dates, allowed_states: set[str] | None = None,
               allowed_durations: set[tuple[str, str]] | None = None, directive=None, all_numbers: bool = False,
               outcomes: dict | None = None):
    """(explanation, status) with the form vetoes layered on the 4.8 case vetoes. A duration that is a
    rule value ("3 months", "14 days") is a quoted fact, not an estimate, and is let through.
    `directive`: alternative verb regex (narrators use a broader one). `all_numbers`: veto ANY 2+ digit
    number not in the input, not only € amounts (narrators must not invent references or counts)."""
    text = reading.explanation or ""
    if not text:
        return "", "none"
    if directive_in(text, directive):
        return "", "rejected:directs_student_to_act"
    rogue = [a for a in (numbers_in(text) if all_numbers else amounts_in(text)) if a not in allowed_nums]
    if rogue:
        return "", ("rejected:states_number_not_in_input" if all_numbers else "rejected:states_amount_not_in_input")
    masked = text
    for d in durations_in(text):
        m = _DUR_PARTS.match(d.strip())
        if m and (_WORDNUM.get(m.group(1).lower(), m.group(1)), m.group(2).lower()) in (allowed_durations or set()):
            masked = masked.replace(d, "[rule-duration]", 1)
    expl, status = case_voice(reading.model_copy(update={"explanation": masked}), anchor_id="", anchor_kind="rule",
                              allowed_states=allowed_states or set(), allowed_dates=allowed_dates,
                              outcomes=outcomes if outcomes is not None else {"admitted": True, "visa_granted": True, "enrolled": True, "rejected": True})
    if not expl:
        return expl, status
    expl = text
    if anchor_ids and not any(a in reading.cited_rules for a in anchor_ids):
        return expl, "unverified:does_not_cite_rule"
    if reading.needs_human or not reading.cited_rules:
        return expl, "unverified"
    return expl, "ok"


def read_forms(agent_name: str, task: str, mode: str, documents: list[dict], facts: dict, rules: list[dict],
               floor: list[Finding], today: str | None, extra: dict | None = None):
    """The one call to the harness. Documents are trimmed; rules are passed with ids; nothing else."""
    payload = {"mode": mode, "today": today,
               "documents": [{"ref": str(d.get("ref") or d.get("document_id") or d.get("type") or f"doc-{i}"),
                              "declared_type": d.get("type", ""), "text": str(d.get("content") or d.get("text") or "")[:MAX_TEXT]}
                             for i, d in enumerate(documents)],
               "facts": {k: v for k, v in (facts or {}).items() if v not in (None, "", [], {})},
               "rules": [{"id": r["id"], "key": r["key"], "value": r["value"], "unit": r.get("unit", ""), "source": r.get("source", ""),
                          "text": r.get("text", ""), "illustrative": r.get("illustrative", False)} for r in rules],
               **(extra or {})}
    citable = [r["id"] for r in rules] + [d["ref"] for d in payload["documents"]]
    return harness_for(agent_name).read(task, payload, floor=floor, citable=citable)


def attach(reading, documents: list[dict], floor: list[Finding]) -> tuple[list[dict], list[dict], list[dict]]:
    """Per-document proposals + findings (matched by ref), and the list of AI BLOCKs (threshold-checked by the kernel)."""
    refs = [str(d.get("ref") or d.get("document_id") or d.get("type") or f"doc-{i}") for i, d in enumerate(documents)]
    proposals = []
    if reading is not None:
        for ex in reading.extractions:
            if ex.ref in refs and (ex.fields or ex.detected_type or ex.holder_name):
                proposals.append({"ref": ex.ref, "detected_type": ex.detected_type, "holder_name": ex.holder_name, "issuer": ex.issuer,
                                  "issue_date": ex.issue_date, "fields": dict(ex.fields), "confidence": ex.confidence, "confirmed": False})
    findings = [f.model_dump(mode="json") for f in (reading.findings if reading is not None else floor)]
    floor_keys = {(f.code, f.document_ref) for f in floor}
    ai_blocks = [f for f in findings if f["severity"] == "BLOCK" and (f["code"], f["document_ref"]) not in floor_keys]
    return proposals, findings, ai_blocks


def record(reading, proposals: list[dict], findings: list[dict], ai_blocks: list[dict], explanation: str, status: str, floor: list[Finding]) -> dict:
    """What lands on the case under `<section>.reading` — proposals with a receipt, never facts."""
    rd = reading_dict(reading) if reading is not None else {
        "reader": "none", "ok": False, "confidence": 0.0, "needs_human": False, "reason": "no documents to read",
        "findings": [f.model_dump(mode="json") for f in floor], "cited_rules": [], "uncited": [], "provenance": {}, "confirmed": False}
    return {"proposed": proposals, "findings": findings, "ai_blocking": ai_blocks, "explanation": explanation, "explanation_status": status,
            "explanation_cites": list(reading.cited_rules) if (reading is not None and explanation) else [],
            "reader": rd["reader"], "confidence": rd["confidence"], "needs_human": rd["needs_human"], "reason": rd["reason"],
            "uncited": rd["uncited"], "provenance": rd["provenance"], "prompt_version": (rd["provenance"] or {}).get("prompt_version", ""),
            "confirmed": False, "confirmed_by": "", "confirmed_at": "", "accepted": {}, "corrections": {}}


def rules_for(prefix: str) -> list[dict]:
    return get_form_rules(prefix)


def rule_by_key(rules: list[dict], key: str) -> dict | None:
    return next((r for r in rules if r["key"] == key), None)


def months_between(a: str | None, b: str | None) -> float | None:
    da, db = parse_day(a), parse_day(b)
    if not da or not db:
        return None
    return (db - da).days / 30.4375


def plus_days(d: str | None, n: int) -> str | None:
    dd = parse_day(d)
    return (dd + timedelta(days=n)).isoformat() if dd else None
