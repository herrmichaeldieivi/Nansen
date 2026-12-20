"""Documents service: vault ingest, QC, translation, preflight, VPD."""
from __future__ import annotations

from datetime import date, timedelta

from ..core.case import CaseMutation, MutationKind
from ..core.case_store import SpineRejected
from ..core.preflight import run_preflight
from . import ServiceBase


def _dump(items) -> list[dict]:
    """Case records are typed (WS4); agents and check functions read dicts."""
    from pydantic import BaseModel

    return [i.model_dump(mode="json") if isinstance(i, BaseModel) else dict(i)
            for i in items]


class DocumentService(ServiceBase):
    name = "documents"

    def ingest(self, case_id: str, files: list[dict]) -> dict:
        """Vault intake. Harnessed: the agent's AI reading rides along on each
        document as `reading` (a proposal). Docs with a BLOCK finding enter as
        HOLD and do not satisfy the checklist until the student resolves them."""
        case = self.cases.get(case_id)
        prior = _dump(case.documents.items)
        res = self._run("DocumentVaultAgent", case_id,
                         {"files": files, "route": case.route.route or "UNI_ASSIST",
                          "country": case.student.education_country,
                          "profile": {"full_name": case.student.full_name},
                          "prior_documents": prior})
        items = [*prior, *res.data["documents"]]
        cl = res.data["checklist"]
        event = "documents.collected" if not (cl["missing"] or cl.get("held")) else "documents.partial"
        reading = res.data.get("reading") or {}
        out = self._apply(case_id, event,
                           {"documents.items": items, "documents.checklist": cl},
                           transient=res.data,
                           basis={"reader": reading.get("reader", "none"),
                                  "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "blocking": reading.get("blocking", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "checklist": cl, "reading": reading,
                "holds": [d for d in res.data["documents"] if d.get("status") == "HOLD"],
                "to_confirm": [d["document_id"] for d in res.data["documents"]
                               if isinstance(d.get("reading"), dict) and d["reading"].get("proposed")]}

    # ---- human-in-the-loop: the student disposes of what the AI proposed ----
    def confirm_reading(self, case_id: str, document_id: str, actor: str,
                        accept: dict | None = None) -> dict:
        """The owning student confirms (or corrects) what the AI read.

        `accept` = subset of proposed keys to take as-is, optionally with
        corrected values ({"grade": "82.4%"}). Only then do the values land on
        the record. The spine (R-AI-ADVISORY) rejects any other path — this
        method is convenience, not authority.
        """
        case = self.cases.get(case_id)
        items = _dump(case.documents.items)
        doc = next((d for d in items if isinstance(d, dict) and d.get("document_id") == document_id), None)
        if doc is None:
            return {"ok": False, "error": f"unknown document {document_id}", "case": case}
        rd = dict(doc.get("reading") or {})
        if not rd.get("proposed"):
            return {"ok": False, "error": "nothing to confirm: no AI reading on this document", "case": case}
        if rd.get("confirmed"):
            return {"ok": False, "error": "reading already confirmed (write-once)", "case": case}
        proposed = dict(rd["proposed"])
        take = dict(accept) if accept is not None else dict(proposed)
        corrections = {k: v for k, v in take.items() if k in proposed and proposed[k] != v}
        from datetime import datetime, timezone
        rd.update({"confirmed": True, "confirmed_by": actor,
                   "confirmed_at": datetime.now(timezone.utc).isoformat(),
                   "accepted": take, "corrections": corrections})
        doc["reading"] = rd
        field_of = {"detected_type": "type", "language": "original_language"}
        for k, v in take.items():
            doc[field_of.get(k, k)] = v
        if "original_language" in doc:
            doc["needs_translation"] = str(doc["original_language"]).lower() not in ("de", "en")
        try:
            out = self.cases.apply(CaseMutation(
                case_id=case_id, actor=actor, kind=MutationKind.PATCH, event="documents.reading_confirmed",
                patch={"documents.items": items}, expected_version=case.version,
                basis={"document_id": document_id, "accepted": sorted(take),
                       "corrected": sorted(corrections), "reader": rd.get("reader", "")}))
        except SpineRejected as e:
            return {"ok": False, "error": str(e), "rejected": e.kind, "details": e.details, "case": case}
        return {"ok": True, "case": out.case, "document": doc, "corrections": corrections}

    def resolve_hold(self, case_id: str, document_id: str, actor: str, replacement: dict) -> dict:
        """Student re-uploads a held document (e.g. the missing page). The new
        file goes through the full harnessed intake again; the old one is
        superseded, never deleted (ledger stays honest)."""
        case = self.cases.get(case_id)
        items = _dump(case.documents.items)
        doc = next((d for d in items if isinstance(d, dict) and d.get("document_id") == document_id), None)
        if doc is None or doc.get("status") != "HOLD":
            return {"ok": False, "error": f"document {document_id} is not on hold", "case": case}
        doc["status"] = "SUPERSEDED"
        doc["superseded_at"] = __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).isoformat()
        try:
            self.cases.apply(CaseMutation(
                case_id=case_id, actor=actor, kind=MutationKind.PATCH, event="documents.hold_resolving",
                patch={"documents.items": items}, expected_version=case.version,
                basis={"document_id": document_id, "action": "supersede"}))
        except SpineRejected as e:
            return {"ok": False, "error": str(e), "rejected": e.kind, "details": e.details, "case": case}
        rep = {**replacement, "type": replacement.get("type", doc.get("type"))}
        return self.ingest(case_id, [rep])

    def validate(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        profile = {"full_name": case.student.full_name, "birthdate": case.student.birthdate,
                   "gpa_percent": case.student.gpa_percent}
        res = self._run("DocumentQCAgent", case_id,
                         {"documents": _dump(case.documents.items), "profile": profile})
        if res.status.value == "NEEDS_INPUT":
            return self._err(case_id, res)
        reading = res.data.get("reading") or {}
        qc = {"qc_status": res.data["qc_status"], "issues": res.data["issues"],
              "checked": res.data["checked"], "failure_code": res.data.get("failure_code", ""),
              "reader": reading.get("reader", "none"), "needs_human": reading.get("needs_human", False)}
        event = "documents.validated" if res.success else "documents.qc_failed"
        out = self._apply(case_id, event,
                           {"documents.items": res.data.get("documents", case.documents.items),
                            "documents.qc": qc}, transient=res.data,
                           basis={"reader": reading.get("reader", "none"),
                                  "confidence": reading.get("confidence", 0.0),
                                  "needs_human": reading.get("needs_human", False),
                                  "blocking": reading.get("blocking", []),
                                  "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": res.success, "case": out.case, "qc": qc,
                **({} if res.success else {"error": res.summary})}

    def translate(self, case_id: str, translations: list[dict] | None = None) -> dict:
        """Two modes. No `translations` ⇒ DISPATCH to sworn translators (as before).
        With `translations` (student/translator uploads: {document_id|type, content,
        translator, certified?}) ⇒ VERIFY each original↔translation pair (harnessed).
        A rejected pair records `translation.rejected` and does not advance."""
        case = self.cases.get(case_id)
        payload = {"documents": _dump(case.documents.items),
                   "profile": {"full_name": case.student.full_name}}
        if translations:
            payload["translations"] = translations
        res = self._run("TranslatorAgent", case_id, payload)
        reading = res.data.get("reading") or {}
        basis = {"mode": res.data.get("mode", "DISPATCH"), "reader": reading.get("reader", "none"),
                 "confidence": reading.get("confidence", 0.0), "needs_human": reading.get("needs_human", False),
                 "blocking": reading.get("blocking", []),
                 "prompt_version": (reading.get("provenance") or {}).get("prompt_version", "")}
        if res.status.value == "NEEDS_INPUT":
            return self._err(case_id, res)
        if not res.success:
            # record the rejection on the case (ledger), but do NOT advance
            out = self._apply(case_id, "translation.rejected",
                               {"documents.translations": [*case.documents.translations, *res.data["translations"]]},
                               transient=res.data, basis=basis)
            return {"ok": False, "case": out.case, "error": res.summary,
                    "translations": res.data["translations"], "issues": res.data.get("issues", []),
                    "failure_code": res.data.get("failure_code", ""), "reading": reading}
        out = self._apply(
            case_id, "translation.done",
            {"documents.translations": [*case.documents.translations, *res.data["translations"]],
             "documents.items": res.data.get("documents", case.documents.items)},
            transient=res.data, basis=basis)
        return {"ok": True, "case": out.case, "translations": res.data["translations"],
                "issues": res.data.get("issues", []), "reading": reading}

    def preflight(self, case_id: str, today: str = "", for_university: bool = False) -> dict:
        case = self.cases.get(case_id)
        fees = [p for p in case.payments.executed]
        bundle = {
            "profile": {"full_name": case.student.full_name,
                        "birthdate": case.student.birthdate,
                        "email": case.student.email},
            "hzb_category": case.qualification.hzb_category,
            "programme": case.programmes.selected, "route": case.route.route,
            "documents": _dump(case.documents.items),
            "translations": _dump(case.documents.translations),
            "fee_paid": any(f.status == "CONFIRMED" for f in fees),
            "vpd_id": case.documents.vpd.vpd_id,
            "final_deadline": case.programmes.selected.get("international_deadline", ""),
            "language": {"status": case.language.status,
                         "have_test": getattr(case.student, "german_test", None)
                         or getattr(case.student, "english_test", None)},
            "today": today or date.today().isoformat(),
            "for_university_application": for_university}
        pf = run_preflight(bundle)
        patch = {"documents.preflight": {"passed": pf["passed"], "failures": pf["failures"],
                                         "warnings": pf["warnings"], "checked": pf["checked"],
                                         "for_university": bool(for_university), "today": bundle["today"]}}   # 6.0: which gate this run was for
        if not pf["passed"]:
            # record the finding, but do NOT advance: submission stays gated
            out = self._apply(case_id, "preflight.failed", patch)
            return {"ok": False, "case": out.case, "preflight": pf,
                    "error": f"preflight failed: {len(pf['failures'])} blocking items"}
        try:
            out = self._apply(case_id, "application.ready", patch,
                               transient={"preflight_passed": True})
        except SpineRejected as e:
            if e.kind != "LIFECYCLE":  # invariant problems are real: surface them
                raise
            out = self._apply(case_id, "preflight.reconfirmed", patch,
                               transient={"preflight_passed": True})
        return {"ok": True, "case": out.case, "preflight": pf}

    def vpd_request(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("VPDPreparationAgent", case_id,
                         {"route": case.route.route,
                          "programme": case.programmes.selected,
                          "hzb_category": case.qualification.hzb_category,
                          "needs_vpd": bool(case.programmes.selected.get("vpd_required"))})
        if not res.data.get("vpd_required"):
            return {"ok": True, "case": case, "vpd": {"vpd_required": False}}
        out = self._apply(case_id, "vpd.submitted",
                           {"documents.vpd": {"vpd_id": res.data["vpd_id"],
                                              "status": "SUBMITTED"}},
                           transient=res.data)
        return {"ok": True, "case": out.case, "vpd_id": res.data["vpd_id"]}

    def vpd_issued(self, case_id: str) -> dict:
        case = self.cases.get(case_id)
        expiry = (date.today() + timedelta(days=365)).isoformat()
        out = self._apply(case_id, "vpd.received",
                           {"documents.vpd": {**case.documents.vpd.model_dump(mode="json"),
                                              "status": "ISSUED",
                                              "expiry": expiry}},
                           transient={"vpd_id": case.documents.vpd.vpd_id})
        return {"ok": True, "case": out.case}
