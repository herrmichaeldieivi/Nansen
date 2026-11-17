"""Eligibility & Route service: qualification + language + route classification."""
from __future__ import annotations

from ..core.case import MutationKind
from . import ServiceBase


class EligibilityService(ServiceBase):
    name = "eligibility"

    def assess(self, case_id: str, certificate: dict) -> dict:
        """Harnessed (4.4): the engine classifies; the AI reads the certificate text
        (proposals under qualification.reading) and explains the cited rule. The
        explanation is stored with its status; a rejected/unverified one is kept
        for the audit trail but must not be shown to the student as fact."""
        res = self._run("QualificationAgent", case_id, {"certificate": certificate})
        if not res.success:
            return self._err(case_id, res)
        reading = res.data.get("reading") or {}
        stored_cert = {k: v for k, v in certificate.items() if k not in ("content", "text")}
        out = self._apply(case_id, "qualification.done",
                           {"qualification": {"certificate": stored_cert, **res.data}},
                           transient=res.data,
                           basis={"engine": "anabin-rules", "rule_id": res.data.get("rule_id", ""),
                                  "rules_version": res.data.get("rules_version", ""),
                                  "reader": reading.get("reader", "none"),
                                  "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "explanation_status": res.data.get("explanation_status", "none"),
                                  "cited": res.data.get("explanation_cites", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "hzb": res.data["hzb_category"],
                "explanation": res.data.get("explanation", ""), "explanation_status": res.data.get("explanation_status"),
                "reading": reading}

    def discover(self, case_id: str, field: str = "", degree: str = "", catalogue: dict | None = None,
                 today: str | None = None) -> dict:
        """Harnessed (4.6). `catalogue` may supply inline content
        ({"name": ..., "bytes": ...}); a filesystem `path` is never accepted, so
        a request can never make the server read an arbitrary file. Default is
        the active catalogue. The floor filter decides the shortlist; the AI may
        reorder it and explain; the ledger records which catalogue version
        produced it."""
        case = self.cases.get(case_id)
        profile = {"field_of_interest": field, "degree_level": degree or "BACHELOR",
                   "gpa_percent": case.student.gpa_percent,
                   "german_level": getattr(case.student, "german_level", None),
                   "english_level": getattr(case.student, "english_level", None)}
        payload = {"profile": profile, "hzb_category": case.qualification.hzb_category}
        if catalogue:
            payload["catalogue"] = catalogue
        if today:
            payload["today"] = today
        res = self._run("ProgrammeDiscoveryAgent", case_id, payload)
        if not res.success:
            return self._err(case_id, res)
        reading = res.data.get("reading") or {}
        out = self._apply(case_id, "programmes.discovered",
                           {"programmes.shortlist": res.data["programmes"],
                            "programmes.catalogue_version": res.data.get("catalogue_version", ""),
                            "programmes.explanation": res.data.get("explanation", ""),
                            "programmes.explanation_status": res.data.get("explanation_status", "none")},
                           transient=res.data,
                           basis={"engine": "programme-filter", "catalogue_version": res.data.get("catalogue_version", ""),
                                  "ranked_by": res.data.get("ranked_by", "floor"),
                                  "reader": reading.get("reader", "none"), "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "explanation_status": res.data.get("explanation_status", "none"),
                                  "cited": res.data.get("explanation_cites", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "programmes": res.data["programmes"],
                "catalogue": res.data.get("catalogue"), "explanation": res.data.get("explanation", ""),
                "explanation_status": res.data.get("explanation_status", "none")}

    def select(self, case_id: str, programme_id: str) -> dict:
        case = self.cases.get(case_id)
        match = next((p for p in case.programmes.shortlist
                      if p.get("programme_id") == programme_id), None)
        if match is None:
            return {"ok": False, "error": f"programme '{programme_id}' not in shortlist"}
        out = self._apply(case_id, "programmes.selected",
                           {"programmes.selected": match, "programme_id": programme_id,
                            "university": match.get("university", "")})
        return {"ok": True, "case": out.case, "programme": match}

    def record_language_profile(self, case_id: str, **levels) -> dict:
        out = self._apply(case_id, "language.recorded",
                           {f"student.{k}": v for k, v in levels.items()})
        return {"ok": True, "case": out.case}

    def check_language(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        profile = {"german_level": getattr(case.student, "german_level", "none"),
                   "english_level": getattr(case.student, "english_level", "none"),
                   "german_test": getattr(case.student, "german_test", None),
                   "english_test": getattr(case.student, "english_test", None)}
        res = self._run("LanguageAgent", case_id,
                         {"programme": case.programmes.selected, "profile": profile})
        rd = res.data.get("reading") or {}
        patch = {"language": {"status": res.data["language_status"], "required": res.data["required_certs"],
                              "plan": res.data["prep_plan"], "threshold": res.data.get("threshold", ""),
                              "rules_version": res.data.get("rules_version", ""),
                              "explanation": res.data.get("explanation", ""), "explanation_status": res.data.get("explanation_status", "none"),
                              "explanation_cites": res.data.get("explanation_cites", []),
                              "reading": ({**rd, "explanation": res.data.get("explanation", ""), "explanation_status": res.data.get("explanation_status", "none")} if rd else {})}}
        out = self._apply(case_id, "language.assessed", patch, transient=res.data,
                           basis={"engine": "language-rules", "rules_version": res.data.get("rules_version", ""), "cited": res.data.get("rules_cited", []),
                                  "reader": rd.get("reader", "none"), "confidence": rd.get("confidence", 0.0), "needs_human": rd.get("needs_human", False),
                                  "explanation_status": res.data.get("explanation_status", "none"), "prompt_version": rd.get("prompt_version", "")})
        return {"ok": True, "case": out.case, "language": res.data}

    def classify(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("AdmissionRouteAgent", case_id,
                         {"hzb_category": case.qualification.hzb_category,
                          "aps_required": case.qualification.aps_required,
                          "programme": case.programmes.selected,
                          "profile": {"education_country": case.student.education_country}})
        if not res.success:
            return self._err(case_id, res)
        reading = res.data.get("reading") or {}
        # 4.5: the proposal stays the ENGINE's decision verbatim; the explanation
        # rides alongside with its status so the UI can show it only when "ok".
        proposal = {**res.data["decision"],
                    "explanation": res.data.get("explanation", ""),
                    "explanation_status": res.data.get("explanation_status", "none"),
                    "explanation_cites": res.data.get("explanation_cites", [])}
        out = self._apply(case_id, "route.proposed", {"route.proposal": proposal},
                           transient=res.data,
                           basis={"engine": "AdmissionRouteEngine", "rule_id": res.data["decision"].get("rule_id", ""),
                                  "reader": reading.get("reader", "none"),
                                  "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "explanation_status": res.data.get("explanation_status", "none"),
                                  "cited": res.data.get("explanation_cites", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "decision": res.data["decision"],
                "explanation": res.data.get("explanation", ""),
                "explanation_status": res.data.get("explanation_status", "none")}

    def confirm_route(self, case_id: str, approver) -> dict:
        case = self.cases.get(case_id)
        prop = case.route.proposal or {}
        bound = {"route.proposal.verdict": prop.get("verdict"),
                 "route.proposal.application_route": prop.get("application_route"),
                 "qualification.hzb_category": case.qualification.hzb_category,
                 "programmes.selected.programme_id": case.programmes.selected.get("programme_id")}

        def _exec(approval_id: str) -> dict:
            route = prop.get("application_route", "UNI_ASSIST")
            out = self._apply(
                case_id, "route.decided",
                {"route.confirmed": {"route": route, "verdict": prop.get("verdict"),
                                     "reason": prop.get("reason", ""),
                                     "source": prop.get("source", ""),
                                     "approval_id": approval_id},
                 "route.route": route},
                transient={"route": route}, kind=MutationKind.EXECUTE,
                op="route.confirm", approval_id=approval_id,
                basis={"decision": prop.get("rule_id", "")})
            return {"ok": True, "case": out.case, "route": route, "approval_id": approval_id}

        return self._gated(case_id, "ROUTE", "route.confirm",
                            f"Confirm {prop.get('verdict')} via {prop.get('application_route')} "
                            f"for {case.programmes.selected.get('university')}",
                            bound, approver, _exec)
