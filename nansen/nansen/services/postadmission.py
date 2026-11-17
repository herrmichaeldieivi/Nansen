"""Post-Admission Logistics service: finance, visa, insurance, housing, travel."""
from __future__ import annotations

from ..core.case import MutationKind
from ..core.failures import classify_rejection
from . import ServiceBase


class PostAdmissionService(ServiceBase):
    name = "postadmission"

    def record_finance(self, case_id: str, amount_provided: float,
                       ftype: str = "BLOCKED_ACCOUNT") -> dict:
        res = self._run("FinanceAgent", case_id,
                         {"type": ftype, "amount_provided": amount_provided})
        confirmed = res.data.get("status") == "CONFIRMED"
        event = "finance.confirmed" if confirmed else "finance.pending"
        rec = {k: v for k, v in res.data.items() if k != "narration"}
        out = self._apply(case_id, event, {"finance": rec, **({"finance.voice": res.data["narration"]} if res.data.get("narration") else {})}, transient=res.data)
        return {"ok": confirmed, "case": out.case, "finance": res.data,
                **({} if confirmed else {"error": res.summary})}

    def route_consular(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("ConsularRoutingAgent", case_id, {"profile": {
            "nationality": case.student.nationality,
            "residence_country": case.student.residence_country}})
        if not res.success:
            return self._err(case_id, res)
        reading = res.data.get("reading") or {}
        out = self._apply(case_id, "consulate.routed",
                           {"visa.mission": res.data["mission"],
                            "visa.route": res.data["route"],
                            "visa.booking": res.data.get("booking", ""),
                            "visa.mission_entry": res.data.get("entry_id", ""),
                            "visa.mission_explanation": res.data.get("explanation", ""),
                            "visa.mission_explanation_status": res.data.get("explanation_status", "none")},
                           transient=res.data,
                           basis={"engine": "consular-table", "entry_id": res.data.get("entry_id", ""),
                                  "consular_version": res.data.get("consular_version", ""),
                                  "reader": reading.get("reader", "none"), "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "explanation_status": res.data.get("explanation_status", "none"),
                                  "cited": res.data.get("explanation_cites", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "mission": res.data["mission"],
                "explanation": res.data.get("explanation", ""), "explanation_status": res.data.get("explanation_status", "none")}

    @staticmethod
    def _dossier_basis(res_data: dict) -> dict:
        d = res_data.get("dossier") or {}
        rd = d.get("reading") or {}
        return {"checklist_version": d.get("checklist_version", ""), "missing": d.get("missing", []),
                "reader": rd.get("reader", "none"), "confidence": rd.get("confidence", 0.0),
                "needs_human": rd.get("needs_human", False), "ai_blocking": [b.get("code") for b in d.get("ai_blocking", [])],
                "explanation_status": d.get("explanation_status", "none"), "cited": d.get("explanation_cites", []),
                "money_facts": [f.get("id") for f in d.get("money_facts", [])],
                "prompt_version": (rd.get("provenance") or {}).get("prompt_version", "")}

    def visa_review(self, case_id: str, documents: list[dict], today: str | None = None) -> dict:
        """Dry run of the dossier eyes: no gate, no state change, nothing booked.
        The student sees what is missing / mismatched BEFORE asking for an appointment."""
        case = self.cases.get(case_id)
        res = self._run("VisaAgent", case_id,
                         {"admission": True, "finance_proof": True, "action": "review", "documents": documents,
                          "visa_case_id": case.visa.case_id or "VISA-REVIEW", "today": today,
                          "applicant": {"full_name": case.student.full_name, "nationality": case.student.nationality},
                          "aps_required": case.qualification.aps_required})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "visa.reviewed", {"visa.dossier_review": {
                              k: (res.data.get("dossier") or {}).get(k) for k in
                              ("checklist_version", "missing", "present", "per_item", "ai_blocking", "proposed",
                               "explanation", "explanation_status", "explanation_cites", "reading")}},
                           transient=res.data, basis={"engine": "visa-checklist", **self._dossier_basis(res.data)})
        return {"ok": True, "case": out.case, "dossier": res.data.get("dossier"), "missing": res.data.get("checklist_missing", [])}

    def visa_book(self, case_id: str, appointment_date: str, approver, documents: list[dict] | None = None,
                  today: str | None = None) -> dict:
        case = self.cases.get(case_id)
        if case.admission.status not in ("ACCEPT", "CONDITIONAL") \
                or case.finance.status != "CONFIRMED":
            return {"ok": False, "error": "visa booking needs admission + confirmed finance "
                                           "(the spine would reject this too)"}
        bound = {"visa.mission": case.visa.mission, "admission.status": case.admission.status,
                 "finance.status": case.finance.status}

        def _exec(approval_id: str) -> dict:
            payload = {"admission": True, "finance_proof": True, "mission": case.visa.mission,
                       "appointment_date": appointment_date, "action": "book", "today": today,
                       "applicant": {"full_name": case.student.full_name, "nationality": case.student.nationality},
                       "aps_required": case.qualification.aps_required}
            if documents is not None:
                payload["documents"] = documents
            res = self._run("VisaAgent", case_id, payload)
            if not res.success:
                return self._err(case_id, res)
            out = self._apply(
                case_id, "visa.appointment_booked",
                {"visa.case_id": res.data["visa_case_id"],
                 "visa.status": "APPOINTMENT_SCHEDULED",
                 "visa.appointment_date": res.data["appointment_date"],
                 "visa.checklist_version": res.data.get("checklist_version", "")},
                transient=res.data, kind=MutationKind.EXECUTE, op="visa.execute",
                approval_id=approval_id, basis={"engine": "visa-checklist", **self._dossier_basis(res.data)})
            return {"ok": True, "case": out.case, "visa": res.data}

        return self._gated(case_id, "VISA", "visa.execute",
                            f"Book visa appointment at {case.visa.mission} on {appointment_date}",
                            bound, approver, _exec)

    def visa_submit(self, case_id: str, documents_submitted: list[str], approver,
                    documents: list[dict] | None = None, today: str | None = None) -> dict:
        case = self.cases.get(case_id)
        bound = {"visa.mission": case.visa.mission,
                 "visa.appointment_date": case.visa.appointment_date,
                 "finance.status": case.finance.status}

        def _exec(approval_id: str) -> dict:
            payload = {"visa_case_id": case.visa.case_id, "action": "submit",
                       "documents_submitted": documents_submitted, "today": today,
                       "applicant": {"full_name": case.student.full_name, "nationality": case.student.nationality},
                       "aps_required": case.qualification.aps_required}
            if documents is not None:
                payload["documents"] = documents
            res = self._run("VisaAgent", case_id, payload)
            if not res.success:
                # the checklist (or an AI BLOCK the human must look at) stopped the submit:
                # the approval was signed but nothing is committed; recorded, not silent
                self._apply(case_id, "visa.submit_blocked",
                            {"visa.dossier_review": {k: (res.data.get("dossier") or {}).get(k) for k in
                                                     ("checklist_version", "missing", "per_item", "ai_blocking",
                                                      "explanation", "explanation_status", "reading")}},
                            transient=res.data, basis={"engine": "visa-checklist", **self._dossier_basis(res.data)})
                return self._err(case_id, res)
            out = self._apply(case_id, "visa.submitted",
                               {"visa.status": "SUBMITTED"}, transient=res.data,
                               kind=MutationKind.EXECUTE, op="visa.execute",
                               approval_id=approval_id, basis={"engine": "visa-checklist", **self._dossier_basis(res.data)})
            return {"ok": True, "case": out.case}

        return self._gated(case_id, "VISA", "visa.execute",
                            f"Submit visa file {case.visa.case_id} ({len(documents_submitted)} docs)",
                            bound, approver, _exec)

    def visa_poll(self, case_id: str, decision: str = "GRANTED", refusal_reason: str = "", expiry: str | None = None) -> dict:
        """F-17: `expiry` is the validity end printed on the visa sticker (ISO). It lands on `visa.expiry` with
        the grant and is what `permit_review` measures the Ausländerbehörde appointment against."""
        case = self.cases.get(case_id)
        res = self._run("VisaAgent", case_id,
                         {"visa_case_id": case.visa.case_id, "action": "poll",
                          "simulate_decision": decision, "refusal_reason": refusal_reason})
        if not res.success:
            cls = classify_rejection(refusal_reason or decision)
            out = self._apply(
                case_id, "visa.rejected",
                {"visa.status": "REJECTED", "visa.refusal_class": cls["class"],
                 "tickets": [*case.tickets, {"issue": f"visa refused ({cls['class']})",
                                             "severity": "P0", "recovery": cls["recovery"]}]},
                transient=res.data)
            return {"ok": False, "case": out.case, "error": res.summary}
        patch = {"visa.status": "GRANTED"}
        if expiry:
            patch["visa.expiry"] = str(expiry)
        out = self._apply(case_id, "visa.granted", patch, transient=res.data)
        return {"ok": True, "case": out.case}

    def _insurance_facts(self, case, today: str | None = None) -> dict:
        return {"full_name": case.student.full_name, "birthdate": case.student.birthdate,
                "semester_start": case.programmes.selected.get("semester_start") or "",
                "arrival_date": getattr(case.travel, "arrival_date", "") or (case.travel.itinerary or {}).get("arrival_date", ""),
                "university": case.university, "today": today}

    def insurance_review(self, case_id: str, documents: list[dict], policy: dict | None = None, today: str | None = None) -> dict:
        """Insurance letter review (4.11): floor checks the DECLARED policy (type accepted for enrolment,
        age vs student-rate limit, cover gap, private-without-exemption) against `form_rules.json`
        `insurance.*`; the AI reads the letter into `insurance.reading` proposals. No M10 here."""
        case = self.cases.get(case_id)
        res = self._run("InsuranceAgent", case_id, {"action": "review", "documents": documents, "policy": policy or {},
                                                    "facts": self._insurance_facts(case, today), "today": today})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "insurance.reviewed",
                           {"insurance.declared": {**(policy or {}), "blocking": res.data["blocking"], "enrolment_ready": res.data["enrolment_ready"]},
                            "insurance.reading": self._supersede(getattr(case.insurance, "reading", None), res.data["reading"])},
                           transient=res.data, basis=self._form_basis(res.data, "form-rules"))
        return {"ok": True, "case": out.case, "review": res.data, "blocking": res.data["blocking"], "enrolment_ready": res.data["enrolment_ready"]}

    def record_insurance(self, case_id: str, provider: str, policy_number: str, human_override: str = "") -> dict:
        """Unchanged legacy act (M10 recorded) — refused while an insurance review has blocking issues,
        unless a named human overrides (recorded)."""
        case = self.cases.get(case_id)
        declared = dict(getattr(case.insurance, "declared", None) or {})
        review = None
        if declared:
            rd = dict(getattr(case.insurance, "reading", None) or {})
            review = {"blocking": declared.get("blocking", []), "reader": rd.get("reader"), "confidence": rd.get("confidence"),
                      "needs_human": rd.get("needs_human"), "explanation_status": rd.get("explanation_status"),
                      "rules_version": "", "confirmed": rd.get("confirmed", False)}
        res = self._run("InsuranceAgent", case_id,
                         {"provider": provider, "policy_number": policy_number,
                          "university": case.university, "review": review, "human_override": human_override})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "insurance.confirmed",
                           {"insurance.provider": res.data["provider"], "insurance.policy_start": res.data["policy_start"],
                            "insurance.m10_receipt": res.data["m10_receipt"]},
                           transient=res.data,
                           basis=({"engine": "form-rules", "insurance_review": review, "human_override": human_override} if review else {}))
        return {"ok": True, "case": out.case, "m10": res.data["m10_receipt"]}

    def housing_search(self, case_id: str, budget: float = 500.0) -> dict:
        case = self.cases.get(case_id)
        city = case.programmes.selected.get("city", "Berlin")
        res = self._run("HousingAgent", case_id,
                         {"city": city, "budget": budget, "action": "search"})
        out = self._apply(case_id, "housing.options",
                           {"housing.options": res.data["options"]}, transient=res.data)
        return {"ok": True, "case": out.case, "options": res.data["options"]}

    def housing_review(self, case_id: str, documents: list[dict], lease: dict | None = None,
                       today: str | None = None) -> dict:
        """Lease review (4.10): the floor checks the DECLARED lease facts against the versioned form
        rules; the AI reads the contract and proposes fields + findings. Records `housing.lease`
        (declared) and `housing.lease_reading` (proposals, unconfirmed). Nothing is secured."""
        case = self.cases.get(case_id)
        res = self._run("HousingAgent", case_id,
                         {"action": "review", "documents": documents, "lease": lease or {},
                          "city": case.programmes.selected.get("city", "Berlin"),
                          "applicant": {"full_name": case.student.full_name},
                          "semester_start": case.programmes.selected.get("semester_start") or (case.deadlines[-1].get("due_date") if case.deadlines and isinstance(case.deadlines[-1], dict) else None),
                          "today": today})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "housing.reviewed",
                           {"housing.lease": {**(lease or {}), "blocking": res.data["blocking"], "securable": res.data["securable"]},
                            "housing.lease_reading": self._supersede(getattr(case.housing, "lease_reading", None), res.data["reading"])},
                           transient=res.data, basis=self._form_basis(res.data, "form-rules"))
        return {"ok": True, "case": out.case, "review": res.data, "blocking": res.data["blocking"], "securable": res.data["securable"]}

    def housing_secure(self, case_id: str, housing_case_id: str, htype: str = "DORM",
                       provider: str = "", contract_start: str = "", human_override: str = "") -> dict:
        """The student's declared act. Refused while a lease review has blocking issues, unless a
        named human overrides (recorded)."""
        case = self.cases.get(case_id)
        lease = dict(getattr(case.housing, "lease", None) or {})
        review = None
        if lease:
            rd = dict(getattr(case.housing, "lease_reading", None) or {})
            review = {"blocking": lease.get("blocking", []), "reader": rd.get("reader"), "confidence": rd.get("confidence"),
                      "needs_human": rd.get("needs_human"), "explanation_status": rd.get("explanation_status"),
                      "rules_version": rd.get("provenance", {}).get("rules_version", ""), "confirmed": rd.get("confirmed", False)}
        res = self._run("HousingAgent", case_id,
                         {"city": case.programmes.selected.get("city", "Berlin"),
                          "housing_case_id": housing_case_id, "action": "secure",
                          "type": htype, "provider": provider,
                          "contract_start": contract_start, "review": review, "human_override": human_override})
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "housing.secured", {"housing.secured": res.data},
                           transient=res.data,
                           basis=({"engine": "form-rules", "lease_review": review, "human_override": human_override} if review else {}))
        return {"ok": True, "case": out.case, "housing": res.data}

    def travel_plan(self, case_id: str, origin: str, destination: str,
                    semester_start: str | None = None, arrival_date: str | None = None) -> dict:
        """F-18: `semester_start` defaults to the selected programme's catalogue value; `arrival_date`
        (the flight the student actually booked, ISO) lands on `travel.arrival_date` for insurance + Anmeldung."""
        case = self.cases.get(case_id)
        sem = semester_start or case.programmes.selected.get("semester_start") or ""
        if not sem:
            return {"ok": False, "case": case, "error": "semester_start unknown: not in the programme catalogue and not supplied"}
        res = self._run("TravelAgent", case_id,
                         {"visa_granted": case.visa.status == "GRANTED",
                          "semester_start": sem, "origin": origin,
                          "destination": destination, "arrival_date": arrival_date or "",
                          "city": case.programmes.selected.get("city", "Berlin")})
        if not res.success:
            return self._err(case_id, res)
        patch = {"travel.itinerary": {**res.data["itinerary"], "booked": True, **({"arrival_date": arrival_date} if arrival_date else {})},
                 **({"travel.voice": res.data["narration"]} if res.data.get("narration") else {})}
        if arrival_date:
            patch["travel.arrival_date"] = str(arrival_date)
        out = self._apply(case_id, "travel.planned", patch, transient=res.data)
        return {"ok": True, "case": out.case, "itinerary": res.data["itinerary"]}

    def arrival(self, case_id: str, arrival_date: str | None = None) -> dict:
        """The student is in Germany. `arrival_date` (ISO) confirms or corrects the planned one."""
        patch = {"travel.arrival_date": str(arrival_date)} if arrival_date else {}
        out = self._apply(case_id, "arrival.confirmed", patch)
        return {"ok": True, "case": out.case}
