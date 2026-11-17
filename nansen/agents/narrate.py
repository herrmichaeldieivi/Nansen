"""Build 4.12 — the narrator leash for the "counts & pays" chairs.

Twelve agents decide, pay, submit, cascade or register with NO model anywhere near the decision:
Payment, Finance, DeadlineManager, UniAssist, UniversityPortal, VPDPreparation, Travel, Enrolment,
CourseRegistration, Orientation, StudentServices, PrivacyGDPR. Their AI is a VOICE that runs strictly
AFTER the robot has produced its receipt, reads only that receipt (plus the citable ids), and tells the
student what it means. It cannot change, approve, retry or reverse anything — it is not in the code path
that does; it is a post-hoc annotation with provenance.

The three layers, same as everywhere:
  * robot floor — the agent's existing deterministic `handle` (untouched; its outputs are the receipt)
  * AI eyes/voice — `status.narrate`: <=120 words, cites the receipt id + policy ids it was shown
  * human — the student reads it; staff see `needs_human` / `unverified` in the ledger basis

Vetoes (a narration is withheld, status recorded):
  * directs the student to pay / transfer / refund / retry / submit / withdraw / cancel / sign / register /
    book / move / extend / delete / revoke (unless negated in the 5 words before)
  * states ANY 2+ digit number not present in the receipt or the citable facts (amounts, references, counts)
  * states a date not in the receipt; estimates a duration that is not literally in the receipt
  * asserts an outcome (admitted / granted / enrolled / erased …) the receipt does not show
  * names a lifecycle state other than the case's
  * cites an id it was not shown (kernel rule 7: stripped, needs_human)

Kill switch: payload `narrate=False` (services pass it through); no programme/receipt → no call.
"""
from __future__ import annotations

import re

from ..core.lifecycle import STATES
from ..harness import Finding, Severity, harness_for
from .case_voice import durations_in
from .form_read import _DUR_PARTS, _WORDNUM, _digits, allowed_numbers, form_voice, reading_dict

TASK = "status.narrate"
MAX_RECEIPT = 4000

_NARRATE_DIRECTIVE = re.compile(
    r"\b(pay|transfer|wire|refund|retry|re-?submit|submit|withdraw|cancel|sign|register|book|move|extend|delete|revoke|"
    r"send (?:the )?(?:money|fee|payment|deposit)|apply again|top (?:it )?up)\b", re.I)

# promises the shared voice treats as conditional/future — a receipt narrator may not make them
_PROMISE = re.compile(
    r"\b(?:as good as|guaranteed(?: to be)?|certain(?:ly)? (?:to be )?|sure to be|will (?:certainly |definitely |surely )?be|"
    r"going to be|bound to be|practically|effectively|basically)\s+(admitted|accepted|approved|granted|issued|enrolled|matriculated|confirmed|erased|deleted)\b", re.I)
_PROMISE_KEY = {"admitted": "admitted", "accepted": "admitted", "approved": "admitted", "granted": "visa_granted", "issued": "visa_granted",
                "enrolled": "enrolled", "matriculated": "enrolled", "confirmed": "enrolled", "erased": "erased", "deleted": "erased"}

_IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]*")

_COUNT = re.compile(r"(?<![\d.,:/-])(\d)(?![\d.,:/-])\s*(?:%|€|eur\b|euros?\b|percent\b|(?:[a-z]{3,}s)\b)", re.I)

# receipt-level outcome facts the narration may assert, per mode (everything else is vetoed as a claim)
_OUTCOMES_DEFAULT = {"admitted": False, "visa_granted": False, "enrolled": False, "rejected": False}

MODES = {
    "payment": "a fee payment receipt (purpose, amount, status, receipt number)",
    "finance": "a funding-proof check (required vs provided, gap, monthly amount) quoted from a versioned money fact",
    "deadlines": "a deadline cascade (typed deadlines with due dates and dependencies) built from a versioned profile",
    "uniassist": "a uni-assist submission or decision record",
    "portal": "a university-portal submission or admission decision record",
    "vpd": "a VPD (Vorprüfungsdokumentation) request status",
    "travel": "a travel itinerary plan",
    "enrolment": "an enrolment (Immatrikulation) record",
    "courses": "a first-semester course registration list",
    "orientation": "an orientation schedule",
    "services": "a student-services list",
    "privacy": "a consent / data-subject-request record",
}


def _flat(d, prefix="", out=None) -> dict:
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            _flat(v, f"{prefix}{k}.", out)
    elif isinstance(d, list):
        for i, v in enumerate(d[:40]):
            _flat(v, f"{prefix}{i}.", out)
    else:
        out[prefix[:-1]] = d
    return out


def _trim(receipt: dict) -> dict:
    """The receipt as the model sees it: flat, bounded, no nested blobs beyond MAX_RECEIPT chars."""
    flat = _flat(receipt)
    out, size = {}, 0
    for k, v in flat.items():
        sv = str(v)
        if size + len(sv) > MAX_RECEIPT:
            break
        out[k] = v if isinstance(v, (int, float, bool)) or v is None else sv[:300]
        size += len(sv)
    return out


def narrate(agent_name: str, mode: str, receipt: dict, *, receipt_id: str, state: str = "", citable: list[str] | None = None,
            facts: dict | None = None, today: str | None = None, outcomes: dict | None = None, hint: str = "") -> dict:
    """Run the voice over a finished receipt. Returns the block the agent attaches under `narration`.
    Never raises; never touches `receipt`."""
    receipt = receipt if isinstance(receipt, dict) else {"value": receipt}
    trimmed = _trim(receipt)
    ids = [receipt_id] + [c for c in (citable or []) if c and c != receipt_id]
    payload = {"mode": mode, "hint": hint or MODES.get(mode, ""), "state": state, "today": today,
               "receipt": {"id": receipt_id, **trimmed}, "facts": {k: v for k, v in (facts or {}).items() if v not in (None, "", [], {})},
               "citable_ids": ids}
    reading = harness_for(agent_name).read(TASK, payload, floor=[], citable=ids)
    # what the voice may quote: every number/date/duration literally in the receipt or the facts.
    # Citable ids are removed from the text before the number scan (they carry versions like @2026.09.1).
    original = reading.explanation or ""
    text_blob = " ".join(str(v) for v in trimmed.values()) + " " + " ".join(str(v) for v in (facts or {}).values())
    # Identifiers (RCPT-3A30BC12, EX-7CC91, FIN-0A2F23) are quoted whole or not at all: they are scrubbed from
    # both the receipt and the voice before any number scan, so the digit runs inside them can neither be
    # "invented" by the voice nor leak into the allow-list (a hex id containing "30" must not license "30 EUR").
    idents = {t for t in _IDENT.findall(text_blob) if re.search(r"[A-Za-z]", t) and re.search(r"\d", t)}
    scrubbed = original
    for tok in sorted(ids | idents if isinstance(ids, set) else set(ids) | idents, key=len, reverse=True):
        scrubbed = scrubbed.replace(tok, " ")
    if reading.explanation:
        reading = reading.model_copy(update={"explanation": scrubbed})
    blob_clean = text_blob
    for tok in sorted(idents, key=len, reverse=True):
        blob_clean = blob_clean.replace(tok, " ")
    nums = allowed_numbers(blob_clean, {k: v for k, v in trimmed.items() if not isinstance(v, str)}, today or "")
    # single digits standing alone as words ("4 courses", "count: 4")
    nums |= {m.group(1) for m in re.finditer(r"(?<![\w.,-])(\d)(?![\w.,-])", blob_clean)}
    dates = [v for v in list(trimmed.values()) + list((facts or {}).values()) if isinstance(v, str)] + [today or ""] \
        + re.findall(r"\d{4}-\d{2}-\d{2}", text_blob)
    durs: set[tuple[str, str]] = set()
    for d in durations_in(text_blob):
        m = _DUR_PARTS.match(d.strip())
        if m:
            durs.add((_WORDNUM.get(m.group(1).lower(), m.group(1)), m.group(2).lower()))
    explanation, status = form_voice(reading, anchor_ids=ids, allowed_nums=nums, allowed_dates=dates,
                                     allowed_states={state} if state in STATES else set(), allowed_durations=durs,
                                     directive=_NARRATE_DIRECTIVE, all_numbers=True,
                                     outcomes={**_OUTCOMES_DEFAULT, **(outcomes or {})})
    if explanation:
        allowed_out = {**_OUTCOMES_DEFAULT, **(outcomes or {})}
        for m in _PROMISE.finditer(scrubbed):
            if not allowed_out.get(_PROMISE_KEY.get(m.group(1).lower(), ""), False):
                explanation, status = "", "rejected:promises_outcome"
                break
    if explanation:
        # single-digit COUNTS ("7 courses", "3 weeks", "2 EUR") are numbers too — the shared 2+-digit scan
        # skips them on purpose (ordinals, list markers), so the narrator checks them when they carry a unit
        for m in _COUNT.finditer(scrubbed):
            if _digits(m.group(1)) not in nums:
                explanation, status = "", "rejected:states_number_not_in_input"
                break
    if explanation:
        explanation = original  # the student sees the ids, not the scrubbed text
    rd = reading_dict(reading)
    notes = [f.model_dump(mode="json") for f in reading.findings if f.code == "NARRATION_NOTE" and f.severity != Severity.BLOCK]
    return {"mode": mode, "receipt_id": receipt_id, "explanation": explanation, "explanation_status": status,
            "explanation_cites": list(reading.cited_rules) if explanation else [], "notes": notes,
            "reader": rd["reader"], "confidence": rd["confidence"], "needs_human": rd["needs_human"], "reason": rd["reason"],
            "uncited": rd["uncited"], "provenance": rd["provenance"], "prompt_version": (rd["provenance"] or {}).get("prompt_version", ""),
            "advisory": True, "confirmed": False}


def wants_narration(payload: dict) -> bool:
    v = payload.get("narrate", True)
    return bool(v) and str(v).lower() not in ("false", "0", "no", "off")


def basis_from(narration: dict | None, engine: str, **extra) -> dict:
    """Ledger basis for the receipt's event: robot engine + voice provenance (never the text)."""
    n = narration or {}
    return {"engine": engine, **extra, "reader": n.get("reader", "none"), "confidence": n.get("confidence", 0.0),
            "needs_human": n.get("needs_human", False), "explanation_status": n.get("explanation_status", "none"),
            "cited": n.get("explanation_cites", []), "prompt_version": n.get("prompt_version", "")}


class Narrates:
    """Mixin: `self.narrated(result, mode, receipt_id, ...)` attaches a narration to a finished AgentResult.
    The result's decision (success/status/data/next_events) is NEVER altered; only `data['narration']`
    and a short tail on the summary are added. Skipped when the payload says narrate=False or the
    result failed at the floor (there is nothing to explain yet — the floor message is the message)."""
    harnessed = True
    harness_task = TASK

    def narrated(self, ctx, result, mode: str, receipt_id: str, *, citable: list[str] | None = None, facts: dict | None = None,
                 outcomes: dict | None = None, hint: str = "", receipt: dict | None = None):
        """Narrates finished receipts — including a floor VERDICT that is not a success (an INSUFFICIENT
        funding check is exactly when the student needs the plain words). Agent errors are not receipts."""
        if not wants_narration(ctx.payload) or str(getattr(result.status, "value", result.status)).startswith("FAILED"):
            return result
        block = narrate(self.name, mode, receipt if receipt is not None else result.data, receipt_id=receipt_id,
                        state=str(ctx.payload.get("state") or ""), citable=citable, facts=facts,
                        today=ctx.payload.get("today"), outcomes=outcomes, hint=hint)
        result.data = {**result.data, "narration": block}
        if block["reader"] != "none":
            result.summary = f"{result.summary} [voice={block['explanation_status']} conf={block['confidence']:.2f}" + (" NEEDS HUMAN" if block["needs_human"] else "") + "]"
        return result
