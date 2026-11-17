"""DeadlineCascade — dependency-based deadline computation (master-map §Deadline Cascade).

One anchor date generates the whole upstream chain (qualification verified →
… → application) and, after admission, the downstream chain (finance → visa →
housing → enrolment). Buffers are profile parameters, never hardcoded dates.
Kinds: hard | external | recommended | buffer | milestone.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


PROFILE_VERSION = "2026.09.0"


class CascadeNode(BaseModel):
    type: str
    due_date: str
    kind: str = "recommended"  # hard | external | recommended | buffer | milestone
    depends_on: list[str] = Field(default_factory=list)  # node *types*, resolved to ids by agent
    actor: str = ""
    evidence: str = ""
    notes: str = ""
    offset_days: int = 0


# (type, offset_days, kind, actor, evidence, notes, condition)
# condition: callable(route, aps_required) -> bool, evaluated in build_cascade.
def _ua(route: str, aps: bool) -> bool:
    return route in ("UNI_ASSIST", "STUDIENKOLLEG")


def _vpd(route: str, aps: bool) -> bool:
    return route in ("UNI_ASSIST", "STUDIENKOLLEG")


def _hs(route: str, aps: bool) -> bool:
    return route == "HOCHSCHULSTART"


def _aps(route: str, aps: bool) -> bool:
    return aps


def _always(route: str, aps: bool) -> bool:
    return True


PROFILES: dict[str, dict[str, list[tuple]]] = {
    "standard": {
        "upstream": [
            ("APS_CERTIFICATE", -150, "external", "student+APS office", "APS certificate",
             "China/India/Vietnam: start APS immediately (8–12 weeks).", _aps),
            ("QUALIFICATION_VERIFIED", -105, "milestone", "student+counsellor", "HZB record",
             "Country, certificate, subjects, grades, HZB result on file.", _always),
            ("LANGUAGE_CERT", -90, "recommended", "student", "TestDaF/DSH/IELTS/TOEFL",
             "Certificate on file, or confirmed conditional-admission path.", _always),
            ("TRANSLATION_COMPLETE", -82, "recommended", "sworn translator", "certified translations",
             "Original + translation paired; names/grades compared.", _always),
            ("DOCUMENT_SUBMISSION", -75, "recommended", "student", "complete vault",
             "Every required doc present incl. country-specific extras.", _always),
            ("VPD_REQUEST", -100, "external", "uni-assist", "VPD request + fee",
             "VPD eval ~4–6 weeks; VPD valid 1 year. Request before uni-assist submission.", _vpd),
            ("UNI_ASSIST_SUBMISSION", -60, "recommended", "student", "paid MyAssist application",
             "uni-assist guidance: apply ≥8 weeks before deadline; re-processing after "
             "missing docs costs another 4–6 weeks.", _ua),
            ("HOCHSCHULSTART_REGISTRATION", -30, "external", "student", "DoSV/AntOn registration",
             "Centrally coordinated procedure; observe allocation rounds.", _hs),
            ("DOCUMENT_BUFFER", -14, "buffer", "student", "preflight report",
             "Internal freeze: run preflight, fix issues, keep correction slack.", _always),
            ("APPLICATION", 0, "hard", "portal", "submission receipt",
             "Hard university cutoff (often 15 Jul / 15 Jan — verify per programme).", _always),
        ],
        "downstream": [
            ("VISA_APPOINTMENT_BOOK", 7, "recommended", "student", "appointment reference",
             "Book immediately — demand exceeds capacity; check regularly; no agencies.", _always),
            ("FINANCE_PROOF", 14, "hard", "student+bank", "blocked-account confirmation",
             "Dated amount (see money facts); scholarship/commitment where applicable.", _always),
            ("VISA_SUBMISSION", 30, "external", "German mission", "visa file receipt",
             "Complete checklist incl. admission, finance, insurance, APS if required.", _always),
            ("HOUSING_SECURED", 60, "recommended", "student+housing provider", "signed contract",
             "Address must be Anmeldung-compatible.", _always),
            ("INSURANCE_ACTIVE", 75, "hard", "insurer", "M10 confirmation",
             "Coverage from arrival through enrolment; no M10 → no enrolment.", _always),
            ("TRAVEL_READY", 80, "milestone", "student", "itinerary + temp stay",
             "Only after visa granted: flights + first-14-nights stay.", _always),
            ("ENROLMENT", 90, "hard", "university", "matriculation number",
             "Admission + semester fee + M10 + docs before the enrolment deadline.", _always),
            ("ANMELDUNG", 100, "external", "Bürgeramt", "Meldebescheinigung",
             "Register ~1–2 weeks after move-in; needs landlord confirmation.", _always),
            ("RESIDENCE_PERMIT", 120, "external", "Ausländerbehörde", "permit card",
             "Apply before entry visa expires.", _always),
        ],
    }
}


def build_cascade(anchor: date | str, direction: str = "upstream",
                  route: str = "UNI_ASSIST", aps_required: bool = False,
                  profile: str = "standard") -> list[CascadeNode]:
    """Compute a deadline chain. `anchor` = final deadline (upstream) or
    admission date (downstream)."""
    if isinstance(anchor, str):
        anchor = date.fromisoformat(anchor)
    route = route.upper()
    spec = PROFILES.get(profile, PROFILES["standard"])[direction]
    nodes: list[CascadeNode] = []
    prev_type: str | None = None
    for (ntype, offset, kind, actor, evidence, notes, cond) in spec:
        if not cond(route, aps_required):
            continue
        due = anchor.fromordinal(anchor.toordinal() + offset)
        nodes.append(CascadeNode(type=ntype, due_date=due.isoformat(), kind=kind,
                                 depends_on=[prev_type] if prev_type else [],
                                 actor=actor, evidence=evidence, notes=notes,
                                 offset_days=offset))
        prev_type = ntype
    nodes.sort(key=lambda n: n.due_date)
    return nodes


def describe() -> dict[str, Any]:
    return {"profiles": list(PROFILES),
            "upstream_types": [t for t, *_ in PROFILES["standard"]["upstream"]],
            "downstream_types": [t for t, *_ in PROFILES["standard"]["downstream"]]}
