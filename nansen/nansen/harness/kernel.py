"""Harness kernel — typed readings, confidence gating, provenance, fallback.

`Harness.read(task, payload, floor=...)` is the ONLY way an agent talks to a
model. It returns a `Reading` that is:
  * typed          (pydantic; unknown keys dropped, wrong types rejected)
  * bounded        (`findings` may only ADD to the robot floor's list)
  * scored         (`confidence` in [0,1]; below threshold => needs_human)
  * attributed     (model/prompt version/latency in `provenance`)
  * survivable     (reader failure => Reading(reader="none"), never raise)

The harness never sees the CaseStore, never builds a CaseMutation, never
signs anything. It cannot: it does not import those modules.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel, Field, field_validator, ValidationError

logger = logging.getLogger("nansen.harness")

PROMPT_VERSION = "2026.09.13"


class Severity(str, Enum):
    INFO = "INFO"        # worth noting; never blocks
    WARN = "WARN"        # student should look; flow continues
    BLOCK = "BLOCK"      # must be resolved (by human) before the doc counts


class Finding(BaseModel):
    """One thing the reader noticed. Findings ADD to the robot floor."""
    code: str                       # stable id, e.g. MISSING_PAGE, LABEL_MISMATCH
    severity: Severity = Severity.WARN
    message: str = ""
    document_ref: str = ""          # client-side file name / index the finding is about
    evidence: str = ""              # what in the text/image made the reader say so
    confidence: float = Field(0.0, ge=0.0, le=1.0)

    model_config = {"extra": "ignore"}


class Extraction(BaseModel):
    """Fields the reader believes it read off a document. ALL are proposals."""
    ref: str = ""                   # which input document (client ref); positional if absent
    detected_type: str = ""         # Passport | Transcript | DegreeCertificate | ...
    language: str = ""              # ISO-639-1
    holder_name: str = ""
    issuer: str = ""
    issue_date: str = ""            # ISO date if legible
    grade: str = ""                 # as printed (string: "82.4%", "1.7", "A")
    country: str = ""               # issuing country (certificate reads)
    year: str = ""                  # year of award
    stream: str = ""                # scientific / literary / commercial …
    subjects: list[str] = Field(default_factory=list)
    pages_seen: int | None = None
    pages_expected: int | None = None
    has_official_stamp: bool | None = None
    has_signature: bool | None = None
    fields: dict[str, Any] = Field(default_factory=dict)   # form reads (4.10): key -> value as printed; bounded below
    confidence: float = Field(0.0, ge=0.0, le=1.0)

    model_config = {"extra": "ignore"}

    @field_validator("fields", mode="before")
    @classmethod
    def _bound_fields(cls, v):
        if not isinstance(v, dict):
            return {}
        out = {}
        for k, val in list(v.items())[:40]:
            if isinstance(val, (str, int, float, bool)) or val is None:
                out[str(k)[:64]] = val if not isinstance(val, str) else val[:300]
            elif isinstance(val, list):
                out[str(k)[:64]] = [str(x)[:120] for x in val[:12]]
        return out


class Reading(BaseModel):
    """What the harness hands back to the agent. A suggestion with a receipt."""
    task: str
    reader: str = "none"                    # none | stub | http:<model>
    ok: bool = False                        # did a model produce a usable reading?
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    needs_human: bool = False               # below threshold OR reader flagged doubt
    reason: str = ""                        # why needs_human / why not ok
    extractions: list[Extraction] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    explanation: str = ""                   # plain-language, for the student (reads-and-explains chairs)
    cited_rules: list[str] = Field(default_factory=list)   # rule ids the explanation claims to rest on
    uncited: list[str] = Field(default_factory=list)       # ids the model cited that do NOT exist (stripped)
    ranked: list[str] = Field(default_factory=list)        # explains chairs that order options: ids, best first (allow-listed)
    provenance: dict[str, Any] = Field(default_factory=dict)
    at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    model_config = {"extra": "ignore"}

    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == Severity.BLOCK]


class ReaderUnavailable(Exception):
    """Raised by readers when no model can be reached. Harness swallows it."""


class HarnessConfig(BaseModel):
    threshold: float = Field(0.75, ge=0.0, le=1.0)   # below => needs_human
    max_findings: int = 32
    timeout_s: float = 20.0
    prompt_version: str = PROMPT_VERSION
    redact_pii_in_logs: bool = True

    model_config = {"extra": "forbid"}


# ---- prompt contract ---------------------------------------------------
# One JSON schema for every reading task. Models are told the shape and
# nothing else about the case. They never see the ledger, approvals, or
# other students. (Input minimisation: the harness passes ONLY `payload`.)
_SCHEMA_HINT = json.dumps({
    "confidence": "0..1 overall",
    "needs_human": "true if anything is ambiguous",
    "reason": "one sentence",
    "extractions": [{"ref": "the input document ref this is about",
                     "detected_type": "Passport|Transcript|DegreeCertificate|LanguageCertificate|CV|Other",
                     "language": "iso-639-1", "holder_name": "", "issuer": "", "issue_date": "YYYY-MM-DD",
                     "grade": "as printed", "pages_seen": 0, "pages_expected": 0,
                     "has_official_stamp": True, "has_signature": True,
                     "fields": {"form field name": "value exactly as printed, ONLY for form reads"}, "confidence": "0..1"}],
    "findings": [{"code": "UPPER_SNAKE", "severity": "INFO|WARN|BLOCK", "message": "",
                  "document_ref": "", "evidence": "", "confidence": "0..1"}],
    "explanation": "plain language for the student, <=120 words, ONLY where asked",
    "cited_rules": ["rule ids you relied on, ONLY from the rules you were given"],
    "ranked": ["option ids best-first, ONLY from the options you were given, ONLY where asked"],
}, indent=None)

TASK_PROMPTS: dict[str, str] = {
    "document.read": (
        "You are a careful document clerk for a German university application service. "
        "For EACH document in the input, read it and report: what kind of document it is, "
        "its language, holder name, issuer, dates, any grade, page count, whether an official "
        "stamp and a signature are visible. Raise a finding for: a label that does not match "
        "the content (LABEL_MISMATCH, BLOCK), missing or out-of-order pages (MISSING_PAGE, BLOCK), "
        "no stamp/signature where one is expected (NO_STAMP / NO_SIGNATURE, WARN), unreadable "
        "regions (ILLEGIBLE, WARN), name spelled differently from the profile (NAME_VARIANT, WARN), "
        "expiry within 12 months (EXPIRING, WARN). You are a READER: you never decide admission, "
        "never estimate eligibility, never invent fields you cannot see. If unsure, say so and set "
        "needs_human=true. Output ONLY JSON with this shape: " + _SCHEMA_HINT
    ),
    "qualification.read": (
        "You are an admissions clerk who READS school-leaving certificates for German university "
        "applications and EXPLAINS the rules table you are given. You are given (a) the student's declared "
        "certificate, (b) optional certificate text, and (c) the exact rule rows Nansen's versioned table "
        "holds for that country (with ids). Tasks: 1) extraction: from the text, read country, title, year, "
        "stream, grade as printed, subjects; leave blank what you cannot see. 2) findings: "
        "DECLARED_VS_PRINTED (WARN) when the student's declared grade/title/year differs from the text; "
        "RULE_TITLE_AMBIGUOUS (WARN) when more than one given rule row could match; "
        "CERTIFICATE_NOT_IN_TABLE (INFO) when no given row matches. 3) explanation: in <=120 plain words "
        "at B1 English, explain what the MATCHED rule row means for this student and what the next step is, "
        "citing the row id(s) in cited_rules. HARD LIMITS: you never decide or change the category — the "
        "rules engine does; you never state a category the given rows do not contain; you never cite an id "
        "you were not given; you never estimate admission chances; if the rows are marked illustrative, say "
        "the student must verify with anabin/uni-assist. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "route.explain": (
        "You are an admissions clerk who EXPLAINS an application-route decision that a rules engine has "
        "already made for a German university application. You are given: (a) the engine's decision "
        "(verdict, application_route, rule_id, reason, conditions, supporting_documents, confidence, source), "
        "(b) the programme's routing flags (uni_assist, vpd_required, nc, university), (c) the citable ids "
        "for this decision, and (d) the ordered first steps the engine produced. Task: write an explanation "
        "of <=120 plain words at B1 English answering three questions in order: WHY this route and not the "
        "obvious alternative (e.g. 'why uni-assist and not the university portal'), WHAT the student does "
        "first, WHAT could change it (conditions). Cite the rule id(s) in cited_rules. Findings you may "
        "raise: ROUTE_CONDITION_UNMET (WARN) when a listed condition is not yet satisfied by the facts given; "
        "ROUTE_STEP_ORDER (INFO) when a first step depends on another (e.g. VPD before university deadline). "
        "HARD LIMITS: you never change the route, verdict or procedure; you never add a step, document or "
        "condition the engine did not list; you never cite an id you were not given; you never estimate "
        "admission chances or promise dates; you never mention money amounts unless they appear in the "
        "input. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "programme.match": (
        "You are a study-choice counsellor for German universities. You are given a student's profile "
        "(field of interest, degree level, HZB category, GPA, language levels) and a SHORTLIST of programmes "
        "that a deterministic filter has already selected from a versioned catalogue, each with its id, "
        "facts (university, degree, language, deadline, fees, route, VPD, HZB/grade requirement) and the "
        "filter's own score and notes. Tasks: 1) ranked: order the shortlist ids best-first for THIS student "
        "(fit of field, language readiness, requirement gaps, deadline feasibility). 2) findings, one per "
        "programme with document_ref = the programme id: PROGRAMME_FIT (INFO) one-sentence reason; "
        "PROGRAMME_LANGUAGE_GAP (WARN) when the programme's language certificates exceed the student's stated "
        "level; PROGRAMME_REQUIREMENT_GAP (WARN) when the filter notes a grade/HZB gap; "
        "PROGRAMME_DEADLINE_TIGHT (WARN) when the deadline is under 8 weeks from today (if today is given). "
        "3) explanation: <=120 plain words at B1 English on why your #1 comes first and what the student "
        "should check next; cite the ids you rely on in cited_rules. HARD LIMITS: you never add, rename or "
        "recommend a programme that is not in the shortlist; you never change the filter's scores or facts; "
        "you never estimate admission chances; you never state fees, deadlines or requirements that are not "
        "in the input; the choice is the student's — you rank, you do not decide. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "visa.dossier": (
        "You are a visa-desk clerk preparing a German national (type D) student-visa file. Two MODES, "
        "named in the input as `mode`. MODE 'mission' (ConsularRoutingAgent): you are given the student's "
        "residence country and nationality, the exact mission entry the versioned consular table holds for that "
        "residence (mission, route, booking, notes, accepts[], source, source_date, entry id) and, for exception "
        "cases, the list of accepting missions. Explain in <=120 plain words at B1 English WHERE this student "
        "applies and WHY, what to book first, and that jurisdiction must be confirmed before booking; cite the "
        "entry id in cited_rules. MODE 'dossier' (VisaAgent): you are given the mission's checklist (item ids), "
        "the documents the student has uploaded for the visa file (ref, declared type, optional text excerpt), and "
        "the money facts VERBATIM (purpose, amount, monthly, currency, effective, fact id). Tasks: 1) extraction "
        "per document (ref, detected_type, holder_name, issuer, issue_date, grade left blank). 2) findings with "
        "document_ref = the checklist item id: DOSSIER_ITEM_MISMATCH (WARN) when a document's content does not "
        "look like the item it was uploaded for; DOSSIER_EXPIRY_RISK (WARN) when a passport/insurance/blocked-"
        "account date visibly expires before the planned stay; DOSSIER_AMOUNT_BELOW_FACT (WARN) when a blocked-"
        "account confirmation shows an amount below the given fact; DOSSIER_NAME_MISMATCH (BLOCK) when a document "
        "names a different person than the declared applicant. 3) explanation <=120 words: what is still missing "
        "and the order to fix it, citing checklist item ids and the money fact id you rely on. HARD LIMITS: you "
        "never state a money amount, fee, or deadline that is not in the input — quote the given facts verbatim; "
        "you never declare the dossier complete or bookable — the checklist engine does; you never choose the "
        "mission; you never estimate visa chances or processing times; you never cite an id you were not given. "
        "Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "case.explain": (
        "You are the case desk of a German university application service. You answer 'where is my "
        "application and what happens next?' from the case STATE you are given — nothing else. Two MODES, named "
        "in the input as `mode`. MODE 'status' (TrackingAgent): you are given the current lifecycle state (id, "
        "name, position, progress), the most recent state change (event, date), the main next transition and its "
        "alternatives (ids, event, WHO acts, evidence required, deadline kind, documents, missing facts), upcoming "
        "deadlines (ids, type, due date), an optional student question, and today's date. Write <=120 plain words "
        "at B1 English: (1) where the case is now, (2) what happened last, (3) what happens next and WHO acts (the "
        "student, Nansen, uni-assist, the university, the German mission), (4) if a question was asked, answer it "
        "ONLY from the given state — if the state cannot answer it, say so and raise CASE_QUESTION_UNANSWERABLE "
        "(INFO). Cite the state id, transition id(s) and deadline id(s) you relied on in cited_rules. MODE "
        "'transition' (CaseManagerAgent): you are given one event the state machine just processed and its outcome "
        "— moved (from → to), held (event arrived in the wrong state; expected states listed), paused (required facts "
        "missing) or observed (no state change) — with the transition spec (actor, evidence, deadline, documents, "
        "failures, recovery, escalation). Explain in <=120 words what happened or did not, why, what the student must "
        "provide (ONLY the listed missing facts) and who acts next; cite the transition id and state ids. HARD "
        "LIMITS: you never say the case is in a state, or that an outcome (admitted, granted, enrolled, submitted, "
        "rejected) has happened, unless the given state says so; you never promise or estimate a date, duration or "
        "processing time — quote only dates that appear in the input; you never invent a next step, document, fee or "
        "deadline; you do not see approvals or the ledger and must not claim to; you never cite an id you were not "
        "given. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "case.anomaly": (
        "You are the operations desk of a German university application service. You WATCH cases and DRAFT "
        "escalations; you never decide an SLA breach (the clocks do), never silence an alert, never act. Two MODES, "
        "named in the input as `mode`. MODE 'watch' (MonitoringAgent): you are given a snapshot per case (case id, "
        "lifecycle state, days in state, the versioned SLA row for that state with its id, the recent event trail as "
        "event names + dates, open deadlines, pending approvals and prepared payments with their age) plus the alerts "
        "the deterministic clocks ALREADY raised. Look for patterns the clocks cannot see and raise findings with "
        "document_ref = the case id: PATTERN_LOOP (the same events repeat, e.g. remediation cycles), PATTERN_REGRESSION "
        "(the state moved backwards), PATTERN_SILENT (nothing happened although the next actor is the student or Nansen "
        "and a deadline is near), ANOMALY_OTHER (anything else worth a human look; say what in message). Severity is "
        "advisory: WARN at most. Then write an alert digest of <=120 plain words for the ops queue, citing the SLA ids "
        "and case ids you relied on in cited_rules. MODE 'ticket' (EscalationAgent): you are given ONE alert (code, "
        "case id, state, SLA row, days in state, the lifecycle transition spec with actor / recovery / escalation, the "
        "floor's severity and recipients) and you DRAFT the ticket body of <=120 words for the advisor: what is wrong, "
        "since when, what the documented recovery is, who acts next. You may propose a different severity in reason "
        "(P0..P3) — the floor's severity stands until a human changes it. HARD LIMITS: you never name a case that is not "
        "in the input; you never declare a breach, missed deadline or stuck case that the clocks did not raise; you never "
        "say an alert is resolved, a false alarm, or can be ignored; you never instruct anyone to pay, refund, cancel, "
        "submit or withdraw anything; you never address or contact the student — tickets go to advisors and the ops "
        "queue; you never estimate processing times or promise dates; you never cite an id you were not given. Output "
        "ONLY JSON: " + _SCHEMA_HINT
    ),
    "form.read": (
        "You are a forms clerk for international students in Germany. You READ a form or contract and report what "
        "it says; you never decide, sign, pay, submit or register anything. Three MODES, named in the input as `mode`. "
        "MODE 'lease' (HousingAgent): for each document (Mietvertrag, Untermietvertrag, Wohnungsgeberbestätigung, "
        "dorm contract) read into `fields`: landlord, tenant, address, rent_cold, rent_warm, deposit, currency, "
        "start_date, end_date, notice_period, utilities_included, furnished, anmeldung_clause (true/false/unknown — "
        "does the contract allow registration at this address), payment_terms; leave blank what you cannot see. "
        "Findings (document_ref = the document ref): LEASE_TENANT_NAME_MISMATCH (BLOCK) when the tenant named is a "
        "different person than the applicant; LEASE_DEPOSIT_EXCEEDS_CAP (WARN) when deposit > the given cap × "
        "rent_cold; LEASE_NO_ANMELDUNG_CLAUSE (WARN) when registration is excluded or a Wohnungsgeberbestätigung is "
        "refused; LEASE_SCAM_SIGNAL (WARN) for any of the given scam signals, quoting the passage in evidence; "
        "LEASE_TERM_ENDS_EARLY (WARN) when end_date is before the given semester start + 6 months; FORM_ILLEGIBLE (WARN). "
        "MODE 'anmeldung' (AnmeldungAgent): read a Meldebescheinigung or Anmeldeformular into fields: family_name, "
        "given_names, birthdate, nationality, address, move_in_date, date_of_issue, office, landlord. Compare with the "
        "given case facts: FORM_FIELD_MISMATCH (WARN, name the field in message) when a value differs; "
        "FORM_NAME_MISMATCH (BLOCK) when it is a different person; FORM_ILLEGIBLE (WARN). MODE 'permit' "
        "(ResidencePermitAgent): read an appointment letter, Fiktionsbescheinigung or residence-permit card into fields: "
        "holder, permit_type, legal_basis, valid_from, valid_until, conditions (Nebenbestimmungen, verbatim), "
        "appointment_date, appointment_time, office, fee, documents_requested. Findings: FORM_NAME_MISMATCH (BLOCK); "
        "PERMIT_CONDITION_NOTE (INFO) for each condition; PERMIT_SHORT_VALIDITY (WARN) when valid_until is under 12 "
        "months after valid_from; PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY (WARN) when the given visa expiry precedes the "
        "appointment; FORM_ILLEGIBLE (WARN). MODE 'insurance' (InsuranceAgent): read an insurer's confirmation letter, "
        "Mitgliedsbescheinigung, Versicherungsbescheinigung or Befreiungsbescheinigung into fields: insurer, insured_name, "
        "insured_birthdate, policy_number, insurance_type (STATUTORY | PRIVATE | TRAVEL | UNKNOWN, as the letter shows), "
        "start_date, end_date, skv_reference (the electronic student-insurance notification / M10 reference, if printed), "
        "university_named, monthly_premium, currency, exemption_certificate (true/false). Findings: FORM_NAME_MISMATCH (BLOCK) "
        "when the insured person is not the applicant; INSURANCE_TYPE_MISMATCH (WARN) when the letter shows a different type "
        "than the declared one; INSURANCE_NO_M10_REFERENCE (WARN) when no notification reference is printed; INSURANCE_COVER_GAP "
        "(WARN) when start_date is after the given semester start or arrival date; FORM_ILLEGIBLE (WARN). "
        "ALL MODES: explanation <=120 plain words at B1 English: what the document "
        "says and what the student should check or bring — quoting numbers and dates ONLY as they appear in the "
        "document or in the rules you were given; cite the rule ids you rely on in cited_rules. HARD LIMITS: you never "
        "tell the student to sign, pay, transfer money, register or submit — the student decides, Nansen's checklist "
        "gates; you never state a legal limit, fee or deadline that is not in the given rules; you never invent a field "
        "value; you never cite an id you were not given; if unsure set needs_human=true. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "language.explain": (
        "You are a language-requirements counsellor for a German university application. A rules engine has ALREADY "
        "decided the student's language status for the selected programme — you are given its result (status READY | "
        "CONDITIONAL | PREPARATION_NEEDED, the student's declared level and test, the threshold, the accepted certificates, "
        "the gap in CEFR levels, the preparation weeks the planning rule sizes, the application deadline) together with the "
        "programme facts and the rule rows with their ids. Task: explain in <=120 plain words at B1 English what the "
        "student's level means for THIS programme, which of the ACCEPTED certificates fits their situation, and what to do "
        "first — citing the rule ids and the programme id in cited_rules. Findings you may raise: LANGUAGE_NOTE (INFO) for "
        "something the student should double-check (e.g. a certificate older than two years, a test that only covers "
        "reading). HARD LIMITS: you never change the status; you never say the requirement is met unless status is READY; "
        "you never name a certificate that is not on the accepted list; you never quote a fee or a date that is not in the "
        "input; you never estimate weeks or months except the planning numbers you were given; you never cite an id you "
        "were not given. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "outreach.assist": (
        "You are an outreach assistant for a student writing to German universities. Three MODES, named in `mode`. "
        "MODE 'draft': write ONE e-mail in `language` (DE = formal German with Sie; EN = polite British English) of at most "
        "`max_words` words, from `facts` only. Structure: one-line who-I-am (name, nationality, qualification category), the ONE "
        "`question` (verbatim or lightly rephrased), what is attached (from `attachments`), thanks and a sign-off with the name. "
        "If `followup` is true: reference `first_mail_sent_at`, repeat the question, half the length. Put the e-mail body in "
        "`explanation`; no subject line, no markdown. NEVER state or imply an outcome (admitted, exempt, guaranteed, waived), "
        "NEVER quote a number, date, fee or deadline that is not in `facts`, NEVER add a second question. Cite the ids from "
        "`citable_ids` you relied on in `cited_rules`. "
        "MODE 'classify': read `reply_text` (a reply the student pasted) and return ONE extraction whose `fields` are: "
        "class (one of `classes`), summary (<=60 words, what they said), referred_name / referred_email / referred_kind / "
        "referred_role (flat strings, ONLY if the reply hands the student to another person and the e-mail address appears "
        "verbatim in the text), deadline (ISO date, only if literally stated), documents (list of documents they ask for, as "
        "named in the reply). AUTO_REPLY for out-of-office; "
        "UNCLEAR if you cannot tell — never guess a class. "
        "MODE 'research': read `pages` (text of university staff/contact pages) and return one extraction per person who could "
        "answer admission questions for `programme`: fields {name, email, kind (one of `contact_kinds`), role, university, language "
        "(DE/EN of the page)}. Use ONLY e-mail addresses that appear verbatim in the page text; set confidence low for generic "
        "mailboxes. Never invent a person. "
        "Reply in JSON: {confidence, needs_human, reason, extractions:[{ref, detected_type, holder_name, fields:{...}, confidence}], "
        "findings:[], explanation, cited_rules:[]}."
    ),
    "status.narrate": (
        "You are the plain-language voice of a deterministic case system for international students in Germany. "
        "You are given a RECEIPT the system has ALREADY produced — a payment, a funding check, a submission, a VPD "
        "status, a deadline plan, an enrolment, an itinerary, a course list, an orientation or services list, or a "
        "consent record — plus a `mode`, a `hint` for that mode, the case's lifecycle `state`, and `citable_ids`. "
        "Your ONLY job: say what the receipt means for the student in <=120 plain words at B1 English, and what the "
        "student should CHECK, keep or bring. Quote amounts, references, dates and durations ONLY exactly as they "
        "appear in the receipt; never estimate; never state an outcome (admitted, granted, approved, enrolled, "
        "erased) the receipt does not show; never name a fee, deadline, limit or rule that is not in the input; never "
        "tell the student to pay, transfer, refund, retry, submit, withdraw, cancel, sign, register, book, move, "
        "extend, delete or revoke anything — the system's gates and the humans do that. Cite the ids you relied on in "
        "cited_rules. You may raise NARRATION_NOTE (INFO) for something the student should double-check. You cannot "
        "change, approve, retry or reverse anything. If the receipt is unclear set needs_human=true. "
        "Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "translation.check": (
        "You are a translation-verification clerk for German university applications. For each PAIR "
        "(original document + its translation) check that the translation is COMPLETE and FAITHFUL: "
        "every personal name, number, grade, date, institution and stamp/seal text in the original "
        "appears correctly in the translation. Set document_ref to the pair's ref. Raise: "
        "TRANSLATION_OMISSION (BLOCK) when a grade, name, date or whole section is missing; "
        "TRANSLATION_NUMBER_MISMATCH (BLOCK) when a number/grade/date differs; "
        "TRANSLATION_NAME_MISMATCH (BLOCK) when the translated name is a different person — a "
        "transliteration variant is TRANSLATION_NAME_VARIANT (INFO) with the mapping in evidence; "
        "TRANSLATION_UNCERTIFIED (WARN) when no sworn-translator attestation/seal text is present; "
        "TRANSLATION_WRONG_LANGUAGE (BLOCK) when the target text is not German or English; "
        "TRANSLATION_PARTIAL (WARN) when the translation is markedly shorter than the original. "
        "Quote the exact differing strings in evidence. You never decide outcomes; if you cannot read "
        "a pair, set needs_human=true. Output ONLY JSON: " + _SCHEMA_HINT
    ),
    "document.qc": (
        "You are a quality-control clerk comparing a student's documents against each other and "
        "against the profile the student declared. For EVERY finding set document_ref to the input "
        "ref it concerns. Raise: NAME_MISMATCH (BLOCK) only when the holder is a DIFFERENT PERSON "
        "(different given name or family name, not a spelling or script difference); NAME_VARIANT "
        "(INFO) when the name is the same person written differently (transliteration, script, "
        "diacritics, order) — put the mapping in evidence, e.g. 'ليال حداد = Layal Haddad'; "
        "GRADE_MISMATCH (WARN) when a grade the student declared differs from what is printed; "
        "DATE_INCONSISTENT (WARN) when dates contradict each other or the birthdate; "
        "DOCUMENT_TAMPERED (BLOCK) only with concrete evidence. You never decide outcomes. "
        "If you cannot tell, set needs_human=true instead of guessing. Output ONLY JSON: " + _SCHEMA_HINT
    ),
}


def _redact(obj: Any) -> Any:
    """Log hygiene: never write document contents or names into logs."""
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k in ("content", "holder_name", "full_name", "text", "bytes")
                    else _redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    return obj


def _extract_json(text: str) -> dict:
    """Models wrap JSON in prose/fences. Find the outermost object and parse."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        return json.loads(m.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("no JSON object in model output")


class Harness:
    """The leash. One instance per agent class (see `harness_for`)."""

    def __init__(self, reader: "Reader | None" = None, config: HarnessConfig | None = None,
                 clock: Callable[[], float] = time.perf_counter):
        from .readers import default_reader
        self.reader = reader if reader is not None else default_reader()
        self.config = config or HarnessConfig()
        self._clock = clock
        self.calls = 0
        self.fallbacks = 0

    # -- the one entry point ------------------------------------------------
    def read(self, task: str, payload: dict, floor: list[Finding] | None = None,
             citable: list[str] | None = None) -> Reading:
        """Ask the reader to read `payload` for `task`. Never raises.

        `floor` is the robot's own findings; the returned Reading always
        contains them (AI may only ADD). A reader that tries to drop or
        downgrade a floor finding is ignored for that finding.
        `citable` (reads-and-explains chairs) is the allow-list of rule ids the
        model may cite. Anything else it cites is stripped into `uncited`,
        and an explanation with no surviving citation is marked needs_human.
        """
        floor = list(floor or [])
        self.calls += 1
        prompt = TASK_PROMPTS.get(task)
        if prompt is None:
            return self._fallback(task, floor, f"unknown task '{task}'")
        t0 = self._clock()
        try:
            raw = self.reader.complete(system=prompt, user=json.dumps(payload, default=str),
                                       timeout_s=self.config.timeout_s)
        except ReaderUnavailable as exc:
            return self._fallback(task, floor, f"reader unavailable: {exc}")
        except Exception as exc:  # a crashing reader is a fallback, not an outage
            logger.warning("harness reader crashed on %s: %s", task, exc)
            return self._fallback(task, floor, f"reader error: {type(exc).__name__}")
        latency_ms = (self._clock() - t0) * 1000
        return self._interpret(task, raw, floor, latency_ms, citable)

    # -- internals ------------------------------------------------------------
    def _interpret(self, task: str, raw: str, floor: list[Finding], latency_ms: float,
                   citable: list[str] | None = None) -> Reading:
        try:
            obj = _extract_json(raw)
            if not isinstance(obj, dict):
                raise ValueError("model output is not an object")
            exs, fds = obj.get("extractions", []), obj.get("findings", [])
            exs = [] if exs is None else exs
            fds = [] if fds is None else fds
            if not isinstance(exs, list) or not isinstance(fds, list):
                raise ValueError("extractions/findings must be lists")
            cited_raw = obj.get("cited_rules") or []
            if not isinstance(cited_raw, list):
                cited_raw = []
            ranked_raw = obj.get("ranked") or []
            if not isinstance(ranked_raw, list):
                ranked_raw = []
            parsed = Reading(task=task, ok=True, reader=self.reader.name,
                             confidence=float(obj.get("confidence", 0.0) or 0.0),
                             needs_human=bool(obj.get("needs_human", False)),
                             reason=str(obj.get("reason", ""))[:300],
                             explanation=(obj.get("explanation") if isinstance(obj.get("explanation"), str) else "")[:1200],
                             cited_rules=[str(c) for c in cited_raw][:16],
                             ranked=[str(c) for c in ranked_raw][:16],
                             extractions=[Extraction.model_validate(e) for e in exs
                                          if isinstance(e, dict)],
                             findings=[Finding.model_validate(f) for f in fds
                                       if isinstance(f, dict)][: self.config.max_findings])
        except (ValueError, ValidationError, TypeError) as exc:
            logger.warning("harness: unusable model output for %s: %s", task, exc)
            return self._fallback(task, floor, f"unusable model output: {type(exc).__name__}",
                                  latency_ms=latency_ms)
        # Rule 1: the floor is inviolable. Merge: floor first, then AI additions
        # that do not collide on (code, document_ref).
        seen = {(f.code, f.document_ref) for f in floor}
        merged = list(floor)
        for f in parsed.findings:
            key = (f.code, f.document_ref)
            if key in seen:
                continue
            seen.add(key)
            merged.append(f)
        parsed.findings = merged
        # Rule 3b: an uncertain AI cannot block. AI-added BLOCKs below the
        # threshold become WARN + needs_human (a human looks; nothing is held).
        floor_keys = {(f.code, f.document_ref) for f in floor}
        for f in parsed.findings:
            if (f.code, f.document_ref) in floor_keys:
                continue
            if f.severity == Severity.BLOCK and f.confidence < self.config.threshold:
                f.severity = Severity.WARN
                f.message = (f.message + f" [AI block downgraded: confidence {f.confidence:.2f} "
                             f"< {self.config.threshold:.2f} — needs a human]").strip()
                parsed.needs_human = True
        # Rule 7 (reads-and-explains): cite or be silent. Ids not in the allow-list
        # are stripped; an explanation that survives with no citation is a hunch.
        if citable is not None:
            allow = set(citable)
            parsed.uncited = [c for c in parsed.cited_rules if c not in allow]
            parsed.cited_rules = [c for c in parsed.cited_rules if c in allow]
            if parsed.explanation and not parsed.cited_rules:
                parsed.needs_human = True
                parsed.reason = (parsed.reason + " [explanation cites no known rule — unverified]").strip()
            bad_rank = [r for r in parsed.ranked if r not in allow]
            if bad_rank:
                parsed.uncited = parsed.uncited + [r for r in bad_rank if r not in parsed.uncited]
                parsed.ranked = [r for r in parsed.ranked if r in allow]
            if parsed.uncited:
                parsed.needs_human = True
                parsed.reason = (parsed.reason + f" [model cited unknown rule ids {parsed.uncited} — stripped]").strip()
        # Rule 3: doubt is a first-class outcome.
        if parsed.confidence < self.config.threshold and not parsed.needs_human:
            parsed.needs_human = True
            parsed.reason = (parsed.reason or "") + \
                f" [confidence {parsed.confidence:.2f} < threshold {self.config.threshold:.2f}]"
        # Rule 5: provenance.
        parsed.provenance = {"reader": self.reader.name, "model": self.reader.model_id,
                             "prompt_version": self.config.prompt_version,
                             "latency_ms": round(latency_ms, 1),
                             "threshold": self.config.threshold, "floor_findings": len(floor),
                             "ai_findings": len(merged) - len(floor)}
        return parsed

    def _fallback(self, task: str, floor: list[Finding], reason: str,
                  latency_ms: float = 0.0) -> Reading:
        self.fallbacks += 1
        return Reading(task=task, reader="none", ok=False, confidence=0.0,
                       needs_human=False, reason=reason, findings=list(floor),
                       provenance={"reader": "none", "model": "", "fallback": True,
                                   "prompt_version": self.config.prompt_version,
                                   "latency_ms": round(latency_ms, 1),
                                   "floor_findings": len(floor), "ai_findings": 0})

    def health(self) -> dict[str, Any]:
        return {"reader": self.reader.name, "model": self.reader.model_id,
                "calls": self.calls, "fallbacks": self.fallbacks,
                "threshold": self.config.threshold}


_REGISTRY: dict[str, Harness] = {}


def harness_for(agent_name: str, reader: "Reader | None" = None,
                config: HarnessConfig | None = None, reset: bool = False) -> Harness:
    """Per-agent harness. Tests pass a StubReader; production wires a real one.

    `reset=True` (or passing a reader/config) replaces the cached instance —
    that is how a test injects a reader without touching the agent class.
    """
    if reset or reader is not None or config is not None or agent_name not in _REGISTRY:
        _REGISTRY[agent_name] = Harness(reader=reader, config=config)
    return _REGISTRY[agent_name]
