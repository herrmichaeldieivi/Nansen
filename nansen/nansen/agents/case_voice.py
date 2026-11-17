"""Shared voice for the `case.explain` chairs (Build 4.8).

TrackingAgent (mode `status`) and CaseManagerAgent (mode `transition`) both narrate the
state machine. Neither may move it. This module holds the deterministic vetoes that keep the
narration inside the state it was shown:

  rejected:asserts_other_state        an UPPER_SNAKE lifecycle state that is not the current /
                                      target / expected state appears in the text
  rejected:asserts_outcome_not_in_state  "you have been admitted / your visa was granted /
                                      you are enrolled / rejected" while the state says otherwise
  rejected:states_date_not_in_input   a calendar date that is not one of the dates it was given
  rejected:estimates_duration         "within 2 weeks", "takes 4-6 weeks", "in a few days"
  unverified / unverified:does_not_cite_<anchor>  kept, but not backed by the anchor id

Everything here is regex over plain text: cheap, explainable, testable. False positives cost an
explanation (the floor answer still stands); false negatives are bounded by the prompt.
"""
from __future__ import annotations

import re
from datetime import date

from ..core.lifecycle import STATES

_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december"]
# full month names or the 3-letter abbreviation (+ "sept"), so "decision 3" / "approved 2" are not dates
_MONTH_RE = "|".join(f"{m}|{m[:3]}\\.?" for m in _MONTHS) + r"|sept\.?"

_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH_RE + r")(?:,?\s+(\d{4}))?\b", re.I)
_MDY = re.compile(r"\b(" + _MONTH_RE + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", re.I)
_DURATION = re.compile(
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|several|a few|few|a couple of|couple of)"
    r"\s*(?:[-–]|to)?\s*(?:\d+\s*)?(?:business|working|calendar)?\s*(?:day|week|month)s?\b", re.I)
_STATE_TOKEN = re.compile(r"\b([A-Z][A-Z_]{4,})\b")
_OUTCOME = re.compile(
    r"\b(has|have|had|was|were|is|are|been|being|got|get)\s+(?:been\s+|already\s+|now\s+|officially\s+)?"
    r"(admitted|accepted|granted|approved|enrolled|matriculated|rejected|refused|denied)\b", re.I)
_OUTCOME_NOUN = re.compile(
    r"\b(visa|admission|application|enrolment|enrollment|permit|place)\s+(?:has\s+been|was|is|were|are)\s+"
    r"(granted|approved|accepted|confirmed|rejected|refused|denied|issued)\b", re.I)
_CONDITIONAL = ("once", "if", "when", "after", "until", "before", "not", "n't", "yet", "unless", "whether",
                "will", "would", "may", "might", "could", "should", "cannot", "can't", "no")

OUTCOME_KEYS = {
    "admitted": "admitted", "accepted": "admitted", "approved": "admitted",
    "granted": "visa_granted", "issued": "visa_granted",
    "enrolled": "enrolled", "matriculated": "enrolled", "confirmed": "enrolled",
    "rejected": "rejected", "refused": "rejected", "denied": "rejected",
}


def _month_index(token: str) -> int | None:
    t = token.lower().rstrip(".")[:3]
    for i, m in enumerate(_MONTHS):
        if m.startswith(t):
            return i + 1
    return None


def dates_in(text: str) -> list[tuple[int | None, int, int]]:
    """Dates mentioned in text as (year|None, month, day)."""
    out: list[tuple[int | None, int, int]] = []
    for y, m, d in _ISO.findall(text):
        out.append((int(y), int(m), int(d)))
    for d, mon, y in _DMY.findall(text):
        mi = _month_index(mon)
        if mi:
            out.append((int(y) if y else None, mi, int(d)))
    for mon, d, y in _MDY.findall(text):
        mi = _month_index(mon)
        if mi:
            out.append((int(y) if y else None, mi, int(d)))
    return out


_ELAPSED_CUES = {"for", "since", "past", "last", "been", "already", "spent", "ago", "over"}


def durations_in(text: str) -> list[str]:
    """Forward-looking durations only ("within 2 weeks", "takes 4-6 weeks"). Elapsed time that
    states a fact ("stuck for 59 days", "3 weeks ago", "over the past 2 months") is allowed."""
    out = []
    for m in _DURATION.finditer(text):
        before = text[max(0, m.start() - 24):m.start()].lower().split()[-2:]
        after = text[m.end():m.end() + 6].lower().split()[:1]
        if any(w.strip(",.;:()") in _ELAPSED_CUES for w in before) or (after and after[0].strip(",.;:()") == "ago"):
            continue
        out.append(m.group(0))
    return out


def state_tokens(text: str) -> set[str]:
    return {t for t in _STATE_TOKEN.findall(text) if t in STATES}


def outcome_claims(text: str) -> list[str]:
    """Outcome words asserted as done, ignoring conditional/negated phrasing in the 4 words before."""
    claims = []
    low = text.lower()
    for rx, grp in ((_OUTCOME, 2), (_OUTCOME_NOUN, 2)):
        for m in rx.finditer(low):
            before = low[max(0, m.start() - 40):m.start()].split()[-4:]
            if any(w.strip(",.;:") in _CONDITIONAL or w.endswith("n't") for w in before):
                continue
            if m.group(grp) not in claims:
                claims.append(m.group(grp))
    return claims


_ISO_LOOSE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")   # timestamps too ("2026-09-01T10:00:00+00:00")


def _allowed_dates(values) -> set[tuple[int, int, int]]:
    out = set()
    for v in values or []:
        if not v:
            continue
        m = _ISO_LOOSE.search(str(v))
        if m:
            out.add((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return out


def case_voice(reading, *, anchor_id: str, anchor_kind: str, allowed_states: set[str],
               allowed_dates, outcomes: dict) -> tuple[str, str]:
    """Return (explanation, status). Empty explanation with a `rejected:*` status when a veto fires."""
    text = reading.explanation or ""
    if not text:
        return "", "none"
    foreign = state_tokens(text) - {s.upper() for s in allowed_states}
    if foreign:
        return "", "rejected:asserts_other_state"
    for word in outcome_claims(text):
        key = OUTCOME_KEYS.get(word.lower())
        if key and not outcomes.get(key):
            return "", "rejected:asserts_outcome_not_in_state"
    allowed = _allowed_dates(allowed_dates)
    allowed_md = {(m, d) for (_, m, d) in allowed}
    for (y, m, d) in dates_in(text):
        if y is None:
            if (m, d) not in allowed_md:
                return "", "rejected:states_date_not_in_input"
        elif (y, m, d) not in allowed:
            return "", "rejected:states_date_not_in_input"
    if durations_in(text):
        return "", "rejected:estimates_duration"
    if anchor_id and anchor_id not in reading.cited_rules:
        return text, f"unverified:does_not_cite_{anchor_kind}"
    if reading.needs_human or not reading.cited_rules:
        return text, "unverified"
    return text, "ok"


def reading_dict(reading) -> dict:
    return {"reader": reading.reader, "ok": reading.ok, "confidence": reading.confidence,
            "needs_human": reading.needs_human, "reason": reading.reason,
            "findings": [f.model_dump(mode="json") for f in reading.findings],
            "cited_rules": reading.cited_rules, "uncited": reading.uncited,
            "provenance": reading.provenance, "confirmed": False}


def parse_day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
