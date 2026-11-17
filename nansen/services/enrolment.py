"""Enrollment service: Anmeldung, residence permit, matriculation, first semester."""
from __future__ import annotations

from ..core.case import MutationKind
from . import ServiceBase


class EnrolmentService(ServiceBase):
    name = "enrolment"

    def _person_facts(self, case) -> dict:
        parts = (case.student.full_name or "").split()
        return {"family_name": parts[-1] if parts else "", "given_names": " ".join(parts[:-1]) if len(parts) > 1 else "",
                "full_name": case.student.full_name, "birthdate": case.student.birthdate, "nationality": case.student.nationality,
                "address": (case.housing.secured or {}).get("address", ""), "landlord": (case.housing.secured or {}).get("provider", ""),
                "move_in_date": (case.housing.secured or {}).get("contract_start", "") or getattr(case.travel, "arrival_date", "") or "",
                "arrival_date": getattr(case.travel, "arrival_date", "") or "",
                "semester_start": case.programmes.selected.get("semester_start") or ""}

    def anmeldung_prefill(self, case_id: str, move_in_date: str | None = None, today: str | None = None) -> dict:
        """Deterministic: the Anmeldung form drafted from CONFIRMED case facts + the versioned rules
        (deadline, documents to bring). No model. Nothing registered; recorded as `residence.anmeldung_prefill`."""
        case = self.cases.get(case_id)
        res = self._run("AnmeldungAgent", case_id, {"action": "prefill", "facts": self._person_facts(case), "move_in_date": move_in_date, "today": today})
        out = self._apply(case_id, "anmeldung.prefilled", {"residence.anmeldung_prefill": res.data},
                           basis={"engine": "form-rules", "rules_version": res.data.get("rules_version", ""), "cited": res.data.get("rules_cited", []), "source": "case facts"})
        return {"ok": res.success, "case": out.case, "form": res.data.get("form"), "missing": res.data.get("missing_fields", []),
                "deadline": res.data.get("deadline"), "bring": res.data.get("bring", [])}

    def anmeldung_review(self, case_id: str, documents: list[dict], today: str | None = None) -> dict:
        """The AI reads the Meldebescheinigung back and compares with case facts. Proposals only
        (`residence.anmeldung_reading`); the certificate on record stays what the office issued."""
        case = self.cases.get(case_id)
        res = self._run("AnmeldungAgent", case_id, {"action": "review", "documents": documents, "facts": self._person_facts(case), "today": today})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "anmeldung.reviewed", {"residence.anmeldung_reading": self._supersede(getattr(case.residence, "anmeldung_reading", None), res.data["reading"])},
                           transient=res.data, basis=self._form_basis(res.data, "form-rules"))
        return {"ok": True, "case": out.case, "review": res.data, "mismatches": res.data["mismatches"], "blocking": res.data["blocking"]}

    def permit_review(self, case_id: str, documents: list[dict], permit: dict | None = None, today: str | None = None,
                      visa_expiry: str | None = None) -> dict:
        """Reads the appointment letter / Fiktionsbescheinigung / permit card. Floor: renewal window
        + validity from DECLARED dates; AI: field proposals, conditions verbatim, holder check."""
        case = self.cases.get(case_id)
        declared = {**{k: v for k, v in case.residence.permit.items() if k in ("permit_id", "valid_from", "valid_until", "appointment_date", "status")}, **(permit or {})}
        facts = {**self._person_facts(case), "visa_expiry": visa_expiry or getattr(case.visa, "expiry", "") or ""}
        res = self._run("ResidencePermitAgent", case_id, {"action": "review", "documents": documents, "permit": declared, "facts": facts, "today": today})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "permit.reviewed",
                           {"residence.permit_reading": self._supersede(getattr(case.residence, "permit_reading", None), res.data["reading"]),
                            "residence.permit": {**case.residence.permit, **{k: v for k, v in res.data["permit"].items() if k in ("valid_from", "valid_until", "appointment_date", "renew_by")}}},
                           transient=res.data, basis=self._form_basis(res.data, "form-rules"))
        return {"ok": True, "case": out.case, "review": res.data, "conditions": res.data["conditions"], "blocking": res.data["blocking"]}

    def anmeldung(self, case_id: str, move_in_date: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("AnmeldungAgent", case_id,
                         {"housing_secured": bool(case.housing.secured),
                          "city": case.programmes.selected.get("city", "Berlin"),
                          "move_in_date": move_in_date})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "anmeldung.registered",
                           {"residence.anmeldung": res.data}, transient=res.data)
        return {"ok": True, "case": out.case, "anmeldung": res.data}

    def permit_apply(self, case_id: str, appointment: str = "2026-10-10") -> dict:
        case = self.cases.get(case_id)
        res = self._run("ResidencePermitAgent", case_id,
                         {"meldebescheinigung": case.residence.anmeldung.get("certificate", ""),
                          "action": "apply", "appointment": appointment})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "permit.applied",
                           {"residence.permit": {**res.data, "status": "APPLIED"}},
                           transient=res.data)
        return {"ok": True, "case": out.case}

    def permit_issue(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("ResidencePermitAgent", case_id,
                         {"meldebescheinigung": case.residence.anmeldung.get("certificate", ""),
                          "permit_id": case.residence.permit.get("permit_id", ""),
                          "action": "issue"})
        out = self._apply(case_id, "permit.issued",
                           {"residence.permit": {**case.residence.permit, **res.data,
                                                 "status": "ISSUED"}}, transient=res.data)
        return {"ok": True, "case": out.case, "permit": res.data}

    def confirm_enrolment(self, case_id: str, approver, semester: str = "WiSe 2026/27") -> dict:
        case = self.cases.get(case_id)
        bound = {"admission.letter": case.admission.letter,
                 "enrolment.semester_fee_tx": case.enrolment.semester_fee_tx,
                 "insurance.m10_receipt": case.insurance.m10_receipt}

        def _exec(approval_id: str) -> dict:
            res = self._run("EnrolmentAgent", case_id,
                             {"admission_letter": True, "semester_fee_paid": True,
                              "m10_receipt": case.insurance.m10_receipt,
                              "semester": semester})
            if not res.success:
                return self._err(case_id, res)
            out = self._apply(
                case_id, "enrolment.completed",
                {"enrolment.matriculation_number": res.data["matriculation_number"],
                 "enrolment.semester": semester,
                 "enrolment.approval_id": approval_id},
                transient={"admission_letter": True, "semester_fee_paid": True,
                           "m10_receipt": case.insurance.m10_receipt},
                kind=MutationKind.EXECUTE, op="enrolment.execute",
                approval_id=approval_id)
            return {"ok": True, "case": out.case, "matriculation": res.data["matriculation_number"]}

        return self._gated(case_id, "ENROLMENT", "enrolment.execute",
                            f"Confirm enrolment (M10 {case.insurance.m10_receipt}, "
                            f"fee tx {case.enrolment.semester_fee_tx})",
                            bound, approver, _exec)

    def register_courses(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("CourseRegistrationAgent", case_id,
                         {"matriculation_number": case.enrolment.matriculation_number,
                          "field": case.programmes.selected.get("field_of_study", "")})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "courses.registered",
                           {"enrolment.courses": res.data["registered_courses"]},
                           transient=res.data)
        return {"ok": True, "case": out.case, "courses": res.data["registered_courses"]}

    def orientation(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("OrientationAgent", case_id,
                         {"university": case.university,
                          "city": case.programmes.selected.get("city", "Berlin")})
        out = self._apply(case_id, "orientation.planned",
                           {"enrolment.orientation": res.data["orientation_schedule"]},
                           transient=res.data)
        return {"ok": True, "case": out.case}

    def link_services(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("StudentServicesAgent", case_id,
                         {"matriculation_number": case.enrolment.matriculation_number,
                          "university": case.university})
        out = self._apply(case_id, "services.linked",
                           {"enrolment.services": res.data["services"]}, transient=res.data)
        return {"ok": True, "case": out.case}

    def first_day(self, case_id: str) -> dict:
        out = self._apply(case_id, "firstday.reached", {})
        return {"ok": True, "case": out.case}

    def activate(self, case_id: str) -> dict:
        out = self._apply(case_id, "study.activated", {})
        return {"ok": True, "case": out.case}
