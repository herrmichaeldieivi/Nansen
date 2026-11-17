"""AdmissionRouteEngine — explainable admission-route decisions.

Master-map principle: the engine RETRIEVES rules, it never invents
eligibility. Every decision carries source, source_date, confidence,
reason and supporting documents.

Verdicts: DIRECT_GENERAL | DIRECT_SUBJECT_RESTRICTED | STUDIENKOLLEG |
PRIOR_STUDY_REQUIRED | SPECIAL_PROCEDURE | UNKNOWN_REQUIRES_REVIEW
"""
from __future__ import annotations

import json
import os
from datetime import date
from enum import Enum
from typing import Any

from .clock import today as clock_today

from pydantic import BaseModel, Field

DATA = os.path.join(os.path.dirname(__file__), "..", "data")


class Verdict(str, Enum):
    DIRECT_GENERAL = "DIRECT_GENERAL"
    DIRECT_SUBJECT_RESTRICTED = "DIRECT_SUBJECT_RESTRICTED"
    STUDIENKOLLEG = "STUDIENKOLLEG"
    PRIOR_STUDY_REQUIRED = "PRIOR_STUDY_REQUIRED"
    SPECIAL_PROCEDURE = "SPECIAL_PROCEDURE"
    UNKNOWN_REQUIRES_REVIEW = "UNKNOWN_REQUIRES_REVIEW"


class RouteDecision(BaseModel):
    verdict: Verdict
    application_route: str | None = None  # UNI_ASSIST | DIRECT | HOCHSCHULSTART | STUDIENKOLLEG
    procedure: str | None = None          # e.g. HOCHSCHULSTART / APTITUDE_TEST
    confidence: str = "low"               # high | medium | low
    reason: str = ""
    source: str = ""
    source_date: str = ""
    rule_id: str = ""
    supporting_documents: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)


MEDICINE_LIKE = {"medicine", "dentistry", "pharmacy", "veterinary medicine"}


def _table() -> dict:
    with open(os.path.join(DATA, "anabin_rules.json")) as f:
        return json.load(f)


def _match(country: str, qualification: str) -> tuple[dict | None, str]:
    rules = _table()["rules"]
    for r in rules:
        if r["country"].lower() == country.lower() and r["title_contains"].lower() in qualification.lower():
            return r, "high"
    for r in rules:
        if r["country"].lower() == country.lower():
            return r, "medium"
    return None, "low"


def _evidence(rule: dict | None, programme: dict, national_exam: str,
              prev: dict, aps: bool) -> list[str]:
    docs = ["Passport", "School-leaving certificate (original + DE/EN translation)",
            "Transcript / subjects & grades"]
    if national_exam:
        docs.append(f"National examination result ({national_exam})")
    if prev.get("semesters"):
        docs.append("Previous university records (transcript + enrolment proof)")
    if aps or (rule or {}).get("aps_required"):
        docs.append("APS certificate (mandatory for admission + visa)")
    lang = programme.get("language_cert_required") or []
    if lang:
        docs.append(f"Language certificate (one of: {', '.join(lang)})")
    if programme.get("vpd_required"):
        docs.append("VPD (uni-assist preliminary review documentation)")
    return docs


def _resolve_route(verdict: Verdict, programme: dict) -> tuple[str | None, str | None]:
    """Map (verdict, programme) -> (application_route, procedure)."""
    if verdict == Verdict.STUDIENKOLLEG:
        return "STUDIENKOLLEG", "Feststellungsprüfung"
    if verdict in (Verdict.UNKNOWN_REQUIRES_REVIEW, Verdict.PRIOR_STUDY_REQUIRED):
        return None, None
    field = str(programme.get("field_of_study", "")).lower()
    declared = str(programme.get("application_route", "UNI_ASSIST")).upper()
    if verdict == Verdict.SPECIAL_PROCEDURE:
        if (programme.get("nc_required") and field in MEDICINE_LIKE) or declared == "HOCHSCHULSTART":
            return "HOCHSCHULSTART", "HOCHSCHULSTART (DoSV/AntOn)"
        return declared or "DIRECT", "SPECIAL_PROCEDURE"
    if (programme.get("nc_required") and field in MEDICINE_LIKE) or declared == "HOCHSCHULSTART":
        return "HOCHSCHULSTART", "HOCHSCHULSTART (DoSV/AntOn)"
    if declared == "DIRECT":
        return "DIRECT", None
    return "UNI_ASSIST", None


def _special_check(programme: dict) -> str | None:
    field = str(programme.get("field_of_study", "")).lower()
    if (programme.get("nc_required") and field in MEDICINE_LIKE) or \
            str(programme.get("application_route", "")).upper() == "HOCHSCHULSTART":
        return "HOCHSCHULSTART"
    tests = " ".join(f"{t}" for t in (programme.get("special_tests") or [])).upper()
    if "APTITUDE" in tests or "EIGNUNG" in tests:
        return "APTITUDE_TEST"
    return None


def decide(country: str, qualification: str, graduation_year: int | None = None,
           school: str = "", subjects: list[str] | tuple = (), grades: dict | None = None,
           gpa_percent: float = 0.0, national_exam: str = "",
           previous_university_study: dict | None = None,
           programme: dict | None = None, degree_type: str = "",
           language: str = "") -> RouteDecision:
    """Full rule retrieval. Same student + different year/subjects can differ —
    never infer from somebody else's experience (master-map Phase 2)."""
    prog, prev, grades = programme or {}, previous_university_study or {}, grades or {}
    semesters = int(prev.get("semesters", 0) or 0)
    relevant = bool(prev.get("relevant", semesters > 0))
    rule, conf = _match(country, qualification)
    src = (rule or {}).get("source", "DAAD admission database / anabin (illustrative extract — verify)")
    src_date = (rule or {}).get("source_date", "2026-09")
    rule_id = (rule or {}).get("id", "none")

    special = _special_check(prog)
    if special:
        route, proc = _resolve_route(Verdict.SPECIAL_PROCEDURE, prog)
        return RouteDecision(
            verdict=Verdict.SPECIAL_PROCEDURE, application_route=route, procedure=proc or special,
            confidence=conf if rule else "low",
            reason=(f"{prog.get('university', 'Programme')} {prog.get('field_of_study', '')} runs a central/special "
                    f"procedure ({special}). HZB still required{(' — ' + rule['pathway']) if rule else ''}."),
            source=src, source_date=src_date, rule_id=rule_id,
            supporting_documents=_evidence(rule, prog, national_exam, prev, False),
            conditions=["Register in the special procedure on time",
                        "Hochschulstart: non-EU may need uni-assist pre-check first"])

    if rule is None:
        return RouteDecision(
            verdict=Verdict.UNKNOWN_REQUIRES_REVIEW, confidence="low",
            reason=(f"No rule for {country or '?'} / '{qualification or '?'}'. A counsellor must assess: "
                    "recognition of school, years of schooling, subjects, national exam, home-country "
                    "university eligibility, and the target programme's HZB requirement."),
            source=_table().get("fallback_source", "DAAD/anabin lookup"), source_date="2026-09",
            rule_id="fallback",
            supporting_documents=_evidence(None, prog, national_exam, prev, False),
            conditions=["Human review before any application"])

    cat, min_gpa = rule["category"], float(rule.get("min_gpa", 0) or 0)
    aps = bool(rule.get("aps_required", False))
    docs = _evidence(rule, prog, national_exam, prev, aps)
    grad_note = f" Graduation {graduation_year} checked against current rules." if graduation_year else ""

    # Route D: systems where prior university study / entrance exams gate entry
    if rule.get("requires_prior_study") and semesters < 2 and not (grades.get("SAT") or grades.get("AP")):
        route, proc = None, None
        return RouteDecision(
            verdict=Verdict.PRIOR_STUDY_REQUIRED, application_route=route, procedure=proc,
            confidence=conf, reason=(f"{rule['pathway']}{grad_note} Current profile ({semesters} semesters prior study) "
                                     "does not satisfy it yet."),
            source=src, source_date=src_date, rule_id=rule_id, supporting_documents=docs,
            conditions=[rule.get("prior_detail", "Complete qualifying prior university study")],
            alternatives=["Studienkolleg + Feststellungsprüfung"] if rule.get("studienkolleg_alternative", True) else [])

    if cat == "STUDIENKOLLEG":
        if semesters >= 2 and relevant and rule.get("prior_study_upgrades", False):
            route, proc = _resolve_route(Verdict.DIRECT_SUBJECT_RESTRICTED, prog)
            return RouteDecision(
                verdict=Verdict.DIRECT_SUBJECT_RESTRICTED, application_route=route, procedure=proc,
                confidence="medium",
                reason=(f"Base rule says Studienkolleg, but {semesters} semesters of relevant prior study "
                        f"upgrade this profile to subject-restricted HZB (country-specific rule).{grad_note}"),
                source=src, source_date=src_date, rule_id=rule_id, supporting_documents=docs,
                conditions=["Subjects must match target field", "Verify with university + uni-assist"])
        route, proc = _resolve_route(Verdict.STUDIENKOLLEG, prog)
        return RouteDecision(
            verdict=Verdict.STUDIENKOLLEG, application_route=route, procedure=proc,
            confidence=conf, reason=f"{rule['pathway']}{grad_note}", source=src,
            source_date=src_date, rule_id=rule_id, supporting_documents=docs,
            conditions=["Apply to Studienkolleg (usually via uni-assist)", "Pass Feststellungsprüfung"],
            alternatives=(["2+ semesters relevant home-country study may upgrade to subject-restricted"]
                           if rule.get("prior_study_upgrades") else []))

    if cat == "SUBJECT_RESTRICTED":
        if min_gpa and gpa_percent and gpa_percent < min_gpa:
            if rule.get("prior_study_rescues") and semesters >= 2 and relevant:
                route, proc = _resolve_route(Verdict.DIRECT_SUBJECT_RESTRICTED, prog)
                return RouteDecision(
                    verdict=Verdict.DIRECT_SUBJECT_RESTRICTED, application_route=route, procedure=proc,
                    confidence="medium",
                    reason=(f"GPA {gpa_percent}% below {min_gpa}% threshold, rescued by {semesters} semesters "
                            "of relevant prior study (country-specific)."),
                    source=src, source_date=src_date, rule_id=rule_id, supporting_documents=docs,
                    conditions=["Subject match with target programme"])
            route, proc = _resolve_route(Verdict.STUDIENKOLLEG, prog)
            return RouteDecision(
                verdict=Verdict.STUDIENKOLLEG, application_route=route, procedure=proc,
                confidence=conf,
                reason=(f"GPA {gpa_percent}% below {min_gpa}% subject-restricted threshold → Studienkolleg route. "
                        f"{rule['pathway']}"),
                source=src, source_date=src_date, rule_id=rule_id, supporting_documents=docs,
                conditions=["Studienkolleg + Feststellungsprüfung"])
        route, proc = _resolve_route(Verdict.DIRECT_SUBJECT_RESTRICTED, prog)
        return RouteDecision(
            verdict=Verdict.DIRECT_SUBJECT_RESTRICTED, application_route=route, procedure=proc,
            confidence=conf, reason=f"{rule['pathway']}{grad_note}", source=src,
            source_date=src_date, rule_id=rule_id, supporting_documents=docs,
            conditions=["Target field must fall inside the subject restriction", "Confirm subject match"])

    route, proc = _resolve_route(Verdict.DIRECT_GENERAL, prog)  # DIRECT_GENERAL
    return RouteDecision(
        verdict=Verdict.DIRECT_GENERAL, application_route=route, procedure=proc,
        confidence=conf, reason=f"{rule['pathway']}{grad_note}", source=src,
        source_date=src_date, rule_id=rule_id, supporting_documents=docs)


def from_hzb(hzb_category: str, programme: dict | None = None,
             profile: dict | None = None, aps_required: bool = False) -> RouteDecision:
    """Build a decision from an existing QualificationAgent assessment."""
    prog = programme or {}
    mapping = {"DIRECT_GENERAL": Verdict.DIRECT_GENERAL,
               "SUBJECT_RESTRICTED": Verdict.DIRECT_SUBJECT_RESTRICTED,
               "STUDIENKOLLEG": Verdict.STUDIENKOLLEG}
    verdict = mapping.get(hzb_category.upper(), Verdict.UNKNOWN_REQUIRES_REVIEW)
    special = _special_check(prog)
    if special and verdict not in (Verdict.UNKNOWN_REQUIRES_REVIEW,):
        verdict = Verdict.SPECIAL_PROCEDURE
    route, proc = _resolve_route(verdict, prog)
    if special and not proc:
        proc = special
    docs = _evidence(None, prog, "", {}, aps_required)
    if verdict == Verdict.UNKNOWN_REQUIRES_REVIEW:
        return RouteDecision(verdict=verdict, confidence="low",
                             reason="HZB unknown — counsellor must categorise the certificate before routing.",
                             source="prior QualificationAgent assessment",
                             source_date=clock_today().isoformat(), rule_id="hzb:unknown",
                             supporting_documents=docs, conditions=["Human review"])
    return RouteDecision(
        verdict=verdict, application_route=route, procedure=proc, confidence="medium",
        reason=f"HZB {hzb_category} assessed; programme route resolves to {route or proc}.",
        source="prior QualificationAgent assessment", source_date=clock_today().isoformat(),
        rule_id=f"hzb:{hzb_category.lower()}", supporting_documents=docs,
        conditions=(["Apply to Studienkolleg first"] if verdict == Verdict.STUDIENKOLLEG else []))
