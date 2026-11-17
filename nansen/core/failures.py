"""Failure tree A–L + rejection taxonomy + emergency protocols (master-map §Failure Tree).

The product question is never 'Step 7: Apply.' It is: what can go wrong at
Step 7, how do we detect it, and what is the recovery path?
"""
from __future__ import annotations

FAILURES: dict[str, dict] = {
    "A": {"title": "Certificate problem (qualification not recognised)",
          "detects": ["HZB UNKNOWN", "subject restriction vs target field", "low GPA vs threshold"],
          "recovery": ["Check DAAD/anabin for exact rule", "Determine HZB category",
                       "Studienkolleg?", "Subject restriction?", "Prior university study rescue?",
                       "Alternate programme/path"],
          "escalate": "P2 counsellor review"},
    "B": {"title": "Missing document (application incomplete)",
          "detects": ["MISSING_DOCUMENT status", "vault checklist gap", "portal request"],
          "recovery": ["Identify missing item", "Check deadline", "Obtain", "Translate",
                       "Certify if required", "Upload", "Verify upload", "Monitor status"],
          "escalate": "P2 student nudge + advisor if deadline < 14d"},
    "C": {"title": "Translation problem (rejected / inconsistent)",
          "detects": ["QC name/grade mismatch", "non-certified translator", "partial translation"],
          "recovery": ["Determine required translator standard", "Obtain compliant translation",
                       "Upload original + translation", "Re-check name/grades character by character"],
          "escalate": "P2 student + translator ticket"},
    "D": {"title": "Wrong application route",
          "detects": ["direct apply where uni-assist/VPD required", "route vs programme mismatch"],
          "recovery": ["Check whether deadline remains open", "Submit immediately via correct route",
                       "Check effect of previous submission", "Contact admissions office",
                       "Log response on spine"],
          "escalate": "P1 advisor"},
    "E": {"title": "VPD delay",
          "detects": ["VPD_REQUESTED older than 6 weeks", "university deadline approaching"],
          "recovery": ["Confirm VPD application + payment", "Check status", "Calculate deadline risk",
                       "Contact uni-assist if appropriate", "Contact university if VPD risk exists",
                       "Preserve evidence of timely VPD request"],
          "escalate": "P1 advisor + uni-assist ticket"},
    "F": {"title": "Deadline missed",
          "detects": ["past-due APPLICATION deadline", "portal closed"],
          "recovery": ["Check university exception mechanism", "Otherwise plan next semester",
                       "Find programmes with later deadlines", "Preserve completed document set",
                       "Recalculate cascade"],
          "escalate": "P1 advisor (next-semester plan)"},
    "G": {"title": "Admission but no money",
          "detects": ["FINANCE INSUFFICIENT/PENDING post-admission"],
          "recovery": ["Scholarship scan", "Blocked account top-up", "Declaration of commitment",
                       "Permitted funding mechanisms", "Alternative programme", "Defer if permitted"],
          "escalate": "P1 advisor"},
    "H": {"title": "Admission but no visa appointment",
          "detects": ["NO_SLOTS", "wrong mission/category", "portal errors"],
          "recovery": ["Verify competent mission", "Use official appointment system only",
                       "Monitor availability continuously", "Keep documents ready",
                       "Avoid agencies/scams", "Preserve admission validity info"],
          "escalate": "P1 advisor"},
    "I": {"title": "Visa delayed",
          "detects": ["VISA_SUBMITTED older than SLA", "additional-doc request"],
          "recovery": ["Monitor application", "Respond immediately to doc requests",
                       "Contact mission where appropriate",
                       "Notify university if enrolment deadline threatened",
                       "Investigate deferral options"],
          "escalate": "P1 advisor + university notice"},
    "J": {"title": "Visa refused",
          "detects": ["VISA REJECTED + refusal letter"],
          "recovery": ["Classify refusal (financial/document/credibility/administrative/...)",
                       "Understand refusal reasoning", "Check correction/reapplication availability",
                       "Fix underlying problem", "Never resubmit identical material"],
          "escalate": "P0 advisor + legal info"},
    "K": {"title": "No accommodation",
          "detects": ["HOUSING still SEARCHING near semester start"],
          "recovery": ["Dormitory applications", "WG/private market", "Temporary accommodation",
                       "University/student services help", "Expand radius", "Reassess budget"],
          "escalate": "P2 advisor"},
    "L": {"title": "Can't enrol",
          "detects": ["ENROLMENT blocked near deadline"],
          "recovery": ["Admission accepted?", "Semester contribution paid?", "Insurance (M10) confirmed?",
                       "Required docs submitted?", "Deadline passed?", "Residence docs?",
                       "Language condition fulfilled?"],
          "escalate": "P0 advisor + university contact"},
}

REJECTION_CLASSES = {
    "FORMAL": "Fix form/fee/docs; reapply if deadline open.",
    "ELIGIBILITY": "HZB route wrong → Studienkolleg / other programme (Failure A).",
    "NC_COMPETITIVE": "Grades/ranking below cutoff → reapply, improve, or pick non-NC programme.",
    "MISSING_DOCUMENT": "Complete file + reapply (Failure B).",
    "LATE": "Next semester cascade (Failure F).",
    "LANGUAGE": "Retake accepted test; check conditional path.",
    "REQUIREMENT": "Programme prerequisite unmet → bridge or other programme.",
    "RANKING": "Like NC_COMPETITIVE; consider waiting-semester rules.",
    "ADMINISTRATIVE": "Clarify with admissions office; log response.",
}

VISA_REFUSAL_CLASSES = ["FINANCIAL", "DOCUMENT", "CREDIBILITY_PURPOSE", "ADMINISTRATIVE",
                        "ELIGIBILITY", "SECURITY_BACKGROUND", "INSURANCE", "OTHER"]

MISSING_DOC_PROTOCOL = [
    "REQUEST RECEIVED — parse the exact ask", "Interpret request (which doc, which standard)",
    "Identify document + source", "Determine deadline", "Obtain document",
    "Translate/certify as required", "Upload to the correct field",
    "Verify successful upload (receipt/screenshot)", "Monitor status until cleared",
]


def advise(code: str) -> dict:
    code = code.upper()
    if code not in FAILURES:
        return {"code": code, "error": f"unknown failure code '{code}'",
                "known": sorted(FAILURES)}
    return {"code": code, **FAILURES[code]}


def classify_rejection(text: str) -> dict:
    t = (text or "").lower()
    rules = [("nc", "NC_COMPETITIVE"), ("numerus", "NC_COMPETITIVE"), ("ranking", "RANKING"),
             ("cutoff", "NC_COMPETITIVE"), ("late", "LATE"), ("deadline", "LATE"),
             ("language", "LANGUAGE"), ("testdaf", "LANGUAGE"), ("dsh", "LANGUAGE"),
             ("ielts", "LANGUAGE"), ("toefl", "LANGUAGE"), ("missing", "MISSING_DOCUMENT"),
             ("incomplete", "MISSING_DOCUMENT"), ("formal", "FORMAL"), ("fee", "FORMAL"),
             ("hzb", "ELIGIBILITY"), ("qualif", "ELIGIBILITY"), ("studienkolleg", "ELIGIBILITY"),
             ("prerequisite", "REQUIREMENT"), ("requirement", "REQUIREMENT")]
    for kw, cls in rules:
        if kw in t:
            return {"class": cls, "recovery": REJECTION_CLASSES[cls], "matched": kw}
    return {"class": "ADMINISTRATIVE", "recovery": REJECTION_CLASSES["ADMINISTRATIVE"],
            "matched": None}
