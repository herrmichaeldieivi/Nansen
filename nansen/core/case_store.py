"""CaseStore — the single write path for all truth (manifesto Part IV).

Every change to an ApplicationCase flows through apply():
  schema-validate -> concurrency-check -> lifecycle-gate ->
  invariant-check -> approval-check -> commit (version bump + event).

Returns the updated case, or raises SpineRejected. There is no other
way to change case state — that is the entire point.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import secrets
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ValidationError

from .case import (GATED_OPS, ApplicationCase, Approval, ApprovalStatus,
                   CaseEvent, CaseMutation, MutationKind, _now, _uid,
                   approval_hash)
from .invariants import (check_actor, check_ai_advisory, check_all, check_transition,
                         commitment_units)
from .clock import iso_now
from .store import StoreCorruptError
from .migrations import upgrade
from .lifecycle import merge_facts, step
from .policy import SCOPE_POLICIES, policy_versions
from .write_policy import check_write_policy


def _utcnow() -> str:
    return iso_now()


class SpineRejected(Exception):
    def __init__(self, kind: str, message: str, details: dict | None = None):
        self.kind = kind  # SCHEMA|NOT_FOUND|VERSION|LIFECYCLE|INVARIANT|APPROVAL|POLICY|DUPLICATE_OP
        self.details = details or {}
        super().__init__(f"[{kind}] {message}")


class ApplyResult(BaseModel):
    case: ApplicationCase
    duplicate: bool = False
    moved: bool = False
    transition: dict = {}


def _jsonable(value: Any) -> Any:
    """Normalise typed values to JSON-safe primitives for hashing/drift.

    An approval may be minted with model objects (services and tests both do);
    binding them as objects would make ``approval_hash`` depend on ``repr`` and
    drift comparison would never match the dumped case.
    """
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _get_path(obj: dict, path: str, default: Any = None) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def _set_path(obj: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        if part not in cur or not isinstance(cur[part], dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def case_facts(case: ApplicationCase) -> dict[str, Any]:
    """Flatten case sections into the keys lifecycle gates require."""
    c = case
    txs = [t.transaction_id for t in c.payments.executed if t.transaction_id]
    sem = [t for t in c.payments.executed
           if t.purpose == "SEMESTER_FEE" and t.status == "CONFIRMED"]
    return {
        "full_name": c.student.full_name, "nationality": c.student.nationality,
        "residence_country": c.student.residence_country,
        "hzb_category": c.qualification.hzb_category,
        "route": (c.route.confirmed or {}).get("route", "") if isinstance(c.route.confirmed, dict) else "",
        "programmes": c.programmes.shortlist,
        "required_docs": c.documents.checklist.required,
        "qc_status": c.documents.qc.status.value,
        "preflight_passed": c.documents.preflight.passed,
        "transaction_id": txs[-1] if txs else "",
        "uni_assist_id": c.submissions.ua.get("uni_assist_id", ""),
        "submission_id": c.submissions.portal.get("submission_id", ""),
        "ua_status": c.submissions.ua.get("status", ""),
        "vpd_id": c.documents.vpd.vpd_id,
        "finance_status": c.finance.status,
        "mission": c.visa.mission,
        "appointment_date": c.visa.appointment_date,
        "visa_case_id": c.visa.case_id,
        "visa_status": c.visa.status,
        "housing_case_id": (c.housing.secured or {}).get("housing_case_id", ""),
        "itinerary": c.travel.itinerary,
        "certificate": c.residence.anmeldung.get("certificate", ""),
        "m10_receipt": c.insurance.m10_receipt,
        "permit_id": c.residence.permit.get("permit_id", ""),
        "admission_letter": c.admission.letter,
        "semester_fee_paid": bool(sem or c.enrolment.semester_fee_tx),
        "registered_courses": c.enrolment.courses,
        "orientation_schedule": c.enrolment.orientation,
        "matriculation_number": c.enrolment.matriculation_number,
    }


class CaseStore:
    def __init__(self, bus: Any = None, path: str | None = None):
        self.cases: dict[str, ApplicationCase] = {}
        # Process-local only: cross-process atomicity requires a transactional DB.
        self._cases_lock = threading.RLock()
        self._case_locks: dict[str, Any] = {}
        self.bus = bus
        self.path = path
        if path and os.path.exists(path):
            self._load(path)

    # ---------------- durable snapshot (WS3) ----------------
    def _load(self, path: str) -> None:
        try:
            with open(path, encoding="utf-8") as f:
                blob = json.load(f)
        except (OSError, json.JSONDecodeError, UnicodeError) as e:
            raise StoreCorruptError(f"refusing to load corrupt case store at {path}: {e}") from e
        if not isinstance(blob, dict) or not isinstance(blob.get("cases", {}), dict):
            raise StoreCorruptError(
                f"refusing to load corrupt case store at {path}: cases must be an object")
        for cid, raw in (blob.get("cases") or {}).items():
            try:
                self.cases[cid] = ApplicationCase.model_validate(upgrade(raw))
            except (ValidationError, ValueError) as e:
                raise StoreCorruptError(
                    f"refusing to load corrupt case store at {path}: case {cid}: {e}") from e
            self._case_locks[cid] = threading.RLock()

    def save(self, path: str | None = None) -> str | None:
        p = path or self.path
        if not p:
            return None
        directory = os.path.dirname(os.path.abspath(p))
        os.makedirs(directory, exist_ok=True)
        payload = json.dumps(
            {"version": 1, "cases": {cid: c.model_dump() for cid, c in self.cases.items()}},
            indent=2, default=str)
        fd, tmp = tempfile.mkstemp(prefix=".cases-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return p

    def _persist(self) -> None:
        if self.path:
            self.save()

    def _lock_for(self, case_id: str):
        with self._cases_lock:
            if case_id not in self.cases:
                raise SpineRejected("NOT_FOUND", f"unknown case '{case_id}'")
            return self._case_locks.setdefault(case_id, threading.RLock())

    # ---------------- create / read ----------------
    def create(self, student: dict, university: str = "",
               programme_id: str = "", case_id: str = "") -> ApplicationCase:
        cid = case_id or f"CASE-{secrets.token_hex(16)}"
        now = _utcnow()
        case = ApplicationCase(
            case_id=cid, student={**student, "student_id": student.get("student_id") or _uid("STU-")},
            university=university, programme_id=programme_id, status="PROSPECT", version=1,
            policy_versions=policy_versions(), created_at=now, updated_at=now,
            events=[CaseEvent(seq=1, ts=now, actor="system", kind="CREATE",
                              event="case.created", summary="Case opened.",
                              version=1)])
        with self._cases_lock:
            if cid in self.cases:
                raise SpineRejected("DUPLICATE_CASE", f"case '{cid}' already exists")
            self._case_locks[cid] = threading.RLock()
            self.cases[cid] = case
        self._persist()
        return case

    def get(self, case_id: str) -> ApplicationCase:
        try:
            return self.cases[case_id]
        except KeyError:
            raise SpineRejected("NOT_FOUND", f"unknown case '{case_id}'")

    # ---------------- the write path ----------------
    def apply(self, mutation: CaseMutation | dict,
              _internal_approve: bool = False) -> ApplyResult:
        try:
            mut = mutation if isinstance(mutation, CaseMutation) else CaseMutation.model_validate(mutation)
        except ValidationError as exc:
            raise SpineRejected("SCHEMA", "mutation failed schema validation",
                                {"errors": exc.errors()})
        # Hold the same reentrant lock from reading the version through commit.
        # Reentrant because approval drift can internally apply an invalidation.
        with self._lock_for(mut.case_id):
            return self._apply_locked(mut, _internal_approve)

    def _apply_locked(self, mut: CaseMutation, _internal_approve: bool) -> ApplyResult:
        case = self.get(mut.case_id)

        if mut.idempotency_key and mut.idempotency_key in case.idempotency_keys:
            return ApplyResult(case=case, duplicate=True)

        if mut.expected_version != case.version:
            raise SpineRejected("VERSION",
                                f"stale write: expected v{mut.expected_version}, current v{case.version}",
                                {"expected": mut.expected_version, "current": case.version})

        if mut.kind == MutationKind.POLICY and mut.actor != "admin":
            raise SpineRejected("POLICY", "policy updates require actor 'admin'")

        # candidate = current + patch
        raw: dict = case.model_dump()
        for path, value in (mut.patch or {}).items():
            _set_path(raw, path, value)

        # lifecycle gate (transient agent outputs join candidate facts, like the old feed)
        facts_before = case_facts(case)
        try:
            candidate = ApplicationCase.model_validate(raw)
        except ValidationError as exc:
            raise SpineRejected("SCHEMA", "patch produces an invalid case",
                                {"errors": exc.errors()[:3]})

        # actor gate (R-ACTOR): authentication before any semantic evaluation
        actor_problems = check_actor(case, candidate, mut, _internal_approve)
        if actor_problems:
            raise SpineRejected("APPROVAL", f"{len(actor_problems)} actor violation(s)",
                                {"rule": "R-ACTOR", "violations": actor_problems})

        # R-WRITE-POLICY (S2 default-deny): authorization, so it runs after the
        # actor gate. A user actor may only PATCH paths the versioned write policy
        # permits. Service/admin actors and the internal APPROVE/EXECUTE flows are
        # governed by R-COVER and R-LEDGER instead, so this scopes to PATCH by
        # non-service users.
        if mut.kind == MutationKind.PATCH and not _internal_approve \
                and mut.actor != "admin" and not mut.actor.startswith("svc:"):
            for path in (mut.patch or {}).keys():
                verdict = check_write_policy(path, mut.actor,
                                             _get_path(case.model_dump(), path),
                                             mut.patch)
                if verdict is not None:
                    raise SpineRejected("POLICY", verdict["message"],
                                        {"rule": "R-WRITE-POLICY",
                                         "path": path,
                                         "fact_class": verdict["fact_class"]})
        # AI-advisory gate (R-AI-ADVISORY): model readings stay proposals until
        # the owning student confirms; no actor may copy them onto the record
        if not _internal_approve:
            ai_problems = check_ai_advisory(case, candidate, mut)
            if ai_problems:
                raise SpineRejected("APPROVAL", f"{len(ai_problems)} AI-advisory violation(s)",
                                    {"rule": "R-AI-ADVISORY", "violations": ai_problems})
        avail = {**case_facts(candidate), **(mut.transient or {})}
        res = step(mut.event or "case.noted", case.status, avail, facts_before)
        if res.get("held") or res.get("missing"):
            raise SpineRejected("LIFECYCLE", res["message"],
                                {"missing": res.get("missing", []),
                                 "expected": res.get("expected", [])})
        new_status = res["state"]
        candidate.status = new_status

        # EXECUTE: gated-op approval check (with drift detection + invalidation)
        if mut.kind == MutationKind.EXECUTE:
            self._check_gated(case, candidate, mut)

        # APPROVE: human decision — internal to the spine only. Raw APPROVE-kind
        # mutations are rejected: approval records cannot be spoken into
        # existence from outside (that would let anyone mint their own cover).
        if mut.kind == MutationKind.APPROVE and not _internal_approve:
            raise SpineRejected("APPROVAL", "APPROVE-kind mutations are internal to the spine",
                                {"rule": "R-LEDGER"})
        if mut.kind == MutationKind.APPROVE:
            self._apply_approve(case, candidate, mut)

        # invariants on the candidate (runs after _check_gated, so a legitimate
        # EXECUTE already carries its approval as EXECUTED: R-COVER sees the cover)
        violations = check_all(candidate)
        if violations:
            raise SpineRejected("INVARIANT", f"{len(violations)} invariant violation(s)",
                                {"violations": violations})

        # ledger: history cannot be rewritten (R-LEDGER is an authorization
        # failure: claiming or rewriting commitments needs approved execution)
        ledger = check_transition(case, candidate, mut)
        if ledger:
            raise SpineRejected("APPROVAL", f"{len(ledger)} ledger violation(s)",
                                {"rule": "R-LEDGER", "violations": ledger})

        # commit
        candidate.version = case.version + 1
        candidate.updated_at = _utcnow()
        if mut.idempotency_key:
            candidate.idempotency_keys = [*case.idempotency_keys, mut.idempotency_key]
        spec = res.get("spec")
        candidate.events = [*case.events, CaseEvent(
            seq=len(case.events) + 1, ts=_utcnow(), actor=mut.actor, kind=mut.kind.value,
            event=mut.event or "case.noted",
            summary=f"{mut.kind.value} by {mut.actor}: {mut.event or 'record'} "
                    f"({case.status} → {new_status})",
            data={"mutation_id": mut.mutation_id, "basis": mut.basis,
                  "actor detail": (spec.actor if spec else "")},
            mutation_id=mut.mutation_id, version=candidate.version)]
        self.cases[case.case_id] = candidate
        self._persist()
        if self.bus:
            try:
                self.bus.publish("case.mutated", {"case_id": case.case_id,
                                                  "version": candidate.version,
                                                  "event": mut.event, "actor": mut.actor})
                if mut.event:
                    self.bus.publish(mut.event, {"case_id": case.case_id,
                                                 "version": candidate.version})
            except Exception:
                pass
        return ApplyResult(case=candidate, moved=new_status != case.status,
                           transition={"from": case.status, "to": new_status,
                                       "event": mut.event})

    # ---------------- approvals ----------------
    def request_approval(self, case_id: str, scope: str, op: str, summary: str,
                         bound_paths: dict, actor: str) -> Approval:
        if actor.partition(":")[0] != "svc":
            raise SpineRejected("APPROVAL", "only services may request approvals "
                                "(separation of duties: services propose, students dispose)",
                                {"rule": "R-ACTOR"})
        if op not in GATED_OPS:
            raise SpineRejected("APPROVAL", f"'{op}' is not a gated op", {"gated": sorted(GATED_OPS)})
        case = self.get(case_id)
        bound_policy = {k: policy_versions().get(k, "?") for k in SCOPE_POLICIES.get(scope, [])}
        safe_paths = _jsonable(dict(bound_paths))
        ap = Approval(approval_id=_uid("APR-"), case_id=case_id, scope=scope, op=op,
                      summary=summary, bound_paths=safe_paths, bound_policy=bound_policy,
                      facts_hash=approval_hash(safe_paths, bound_policy),
                      status=ApprovalStatus.PENDING, requested_by=actor, requested_at=_utcnow())
        self.apply(CaseMutation(case_id=case_id, actor=actor, kind=MutationKind.APPROVE,
                                event="approval.requested",
                                patch={"approvals": [*case.approvals, ap]},
                                expected_version=case.version,
                                basis={"scope": scope, "op": op}),
                     _internal_approve=True)
        return ap

    def approve(self, case_id: str, approval_id: str, by: str) -> Approval:
        case = self.get(case_id)
        owner = f"student:{case.student.student_id}" if case.student.student_id else None
        if by != owner:
            raise SpineRejected("APPROVAL", "only the owning student may approve "
                                "(v1: approval is non-transferable)",
                                {"rule": "R-ACTOR"})
        ap = next((a for a in case.approvals if a.approval_id == approval_id), None)
        if ap is None:
            raise SpineRejected("APPROVAL", f"unknown approval '{approval_id}'")
        if ap.status != ApprovalStatus.PENDING:
            raise SpineRejected("APPROVAL", f"approval is {ap.status.value}, not PENDING")
        drift = self._drift(case, ap)
        new_list = []
        for a in case.approvals:
            if a.approval_id != approval_id:
                new_list.append(a)
                continue
            if drift:
                new_list.append(a.model_copy(update={
                    "status": ApprovalStatus.INVALIDATED,
                    "invalidated_reason": "facts changed between request and approval",
                    "delta": drift}))
            else:
                new_list.append(a.model_copy(update={
                    "status": ApprovalStatus.APPROVED, "approved_by": by,
                    "approved_at": _utcnow()}))
        self.apply(CaseMutation(case_id=case_id, actor=by, kind=MutationKind.APPROVE,
                                event="approval.decided", patch={"approvals": new_list},
                                expected_version=case.version,
                                basis={"approval_id": approval_id}),
                     _internal_approve=True)
        updated = next(a for a in self.get(case_id).approvals if a.approval_id == approval_id)
        if updated.status == ApprovalStatus.INVALIDATED:
            raise SpineRejected("APPROVAL", "approval invalidated by fact drift before signing",
                                {"delta": updated.delta})
        return updated

    def _approval_by_id(self, case: ApplicationCase, approval_id: str) -> Approval | None:
        return next((a for a in case.approvals if a.approval_id == approval_id), None)

    def _drift(self, case: ApplicationCase, ap: Approval) -> list[dict]:
        raw = case.model_dump()
        delta = []
        for path, bound in (ap.bound_paths or {}).items():
            current = _get_path(raw, path, "<absent>")
            if current == "<absent>":  # 6.1.1: a fact absent at sign time equals a fact bound as null at mint
                current = None
            if json_dumps(current) != json_dumps(_jsonable(bound)):
                delta.append({"path": path, "bound": bound, "current": current})
        current_pol = policy_versions()
        for name, bound_v in (ap.bound_policy or {}).items():
            if current_pol.get(name) != bound_v:
                delta.append({"path": f"policy:{name}", "bound": bound_v,
                              "current": current_pol.get(name)})
        return delta

    def _check_gated(self, case: ApplicationCase, candidate: ApplicationCase,
                     mut: CaseMutation) -> None:
        if mut.op not in GATED_OPS:
            raise SpineRejected("APPROVAL", f"'{mut.op}' is not a gated op")
        ap = self._approval_by_id(case, mut.approval_id)
        if ap is None:
            raise SpineRejected("APPROVAL", f"unknown approval '{mut.approval_id}'")
        if ap.status != ApprovalStatus.APPROVED:
            raise SpineRejected("APPROVAL", f"approval is {ap.status.value}, not APPROVED",
                                {"approval_id": ap.approval_id})
        if ap.op != mut.op:
            raise SpineRejected("APPROVAL", f"approval covers '{ap.op}', not '{mut.op}'")
        # NOTE: drift is measured against the PRE-mutation case. The execute
        # mutation's own patch legitimately changes facts (consuming the prep
        # it was approved to consume); what must not change is everything ELSE
        # between approval and execution.
        drift = self._drift(case, ap)
        if drift:
            # facts changed under a signed approval: invalidate (logged, versioned),
            # reject the execute. The student is asked again, with the delta shown.
            bad = [a.model_copy(update={"status": ApprovalStatus.INVALIDATED,
                                         "invalidated_reason":
                                             "facts changed between approval and execution",
                                         "delta": drift})
                   if a.approval_id == ap.approval_id else a for a in case.approvals]
            self.apply(CaseMutation(case_id=case.case_id, actor="spine",
                                    kind=MutationKind.APPROVE, event="approval.invalidated",
                                    patch={"approvals": bad},
                                    expected_version=case.version,
                                    basis={"approval_id": ap.approval_id, "delta": drift}),
                         _internal_approve=True)
            raise SpineRejected("APPROVAL", "signed facts drifted — approval invalidated",
                                {"delta": drift, "approval_id": ap.approval_id})
        # mark executed on the candidate
        candidate.approvals = [
            a.model_copy(update={"status": ApprovalStatus.EXECUTED,
                                  "executed_at": _utcnow()})
            if a.approval_id == ap.approval_id else a for a in candidate.approvals]

    def _apply_approve(self, case: ApplicationCase, candidate: ApplicationCase,
                       mut: CaseMutation) -> None:
        # APPROVE-kind mutations may only touch the approvals section.
        touched = {p.split(".")[0] for p in (mut.patch or {})}
        if touched - {"approvals"}:
            raise SpineRejected("APPROVAL", "APPROVE mutations may only touch approvals",
                                {"touched": sorted(touched)})

    # ---------------- proof + migration ----------------
    def consistency_scan(self) -> dict:
        """Prove the spine holds: one scalar status, monotonic versions,
        clean invariants, coherent approvals — for every case."""
        out: list[dict] = []
        for cid, c in self.cases.items():
            if not isinstance(c.status, str):
                out.append({"case": cid, "problem": "status is not a single scalar"})
            if c.version != len(c.events):
                out.append({"case": cid, "problem": "version/event-log divergence",
                            "version": c.version, "events": len(c.events)})
            for v in check_all(c):
                out.append({"case": cid, "problem": "invariant", **v})
            for a in c.approvals:
                if a.status == ApprovalStatus.EXECUTED and not a.approved_at:
                    out.append({"case": cid, "problem": "executed-without-approval",
                                "approval": a.approval_id})
        return {"cases": len(self.cases), "clean": not out, "violations": out}

    def migrate_legacy(self, legacy: Any, app_id: str, user_id: str) -> ApplicationCase:
        """Migration pipeline, not an event: legacy flat tables become ONE case.
        The legacy store stays readable (source/index layer); the case is canonical."""
        prof = legacy.get("users", user_id, {}) or {}
        old_case = legacy.get("applications", app_id, {}) or {}
        route = legacy.get("applications", f"{app_id}:route", {}) or {}
        case = self.create(student={
            "student_id": user_id, "full_name": prof.get("full_name", ""),
            "nationality": prof.get("nationality", ""),
            "residence_country": prof.get("residence_country", ""),
            "birthdate": prof.get("birthdate", ""), "email": prof.get("email", ""),
            "education_country": prof.get("education_country", ""),
            "gpa_percent": prof.get("gpa_percent", 0.0)},
            university=(legacy.get("users", f"{user_id}:selected", {}) or {}).get("university", ""),
            programme_id=(legacy.get("users", f"{user_id}:selected", {}) or {}).get("programme_id", ""))
        with self._lock_for(case.case_id):
            if self.get(case.case_id).version != case.version:
                raise SpineRejected("VERSION", "case changed during legacy migration")
            raw = case.model_dump()
            hzb = legacy.get("users", f"{user_id}:hzb", {}) or {}
            raw["qualification"] = {"hzb_category": hzb.get("hzb_category", ""),
                                    "pathway": hzb.get("pathway", ""),
                                    "aps_required": hzb.get("aps_required", False),
                                    "date_checked": hzb.get("date_checked", "")}
            raw["programmes"] = {"shortlist": legacy.get("users", f"{user_id}:programmes", []) or [],
                                 "selected": legacy.get("users", f"{user_id}:selected", {}) or {}}
            raw["route"] = {"proposal": route.get("decision", {}),
                            "confirmed": ({"route": route["route"],
                                           "instructions": route.get("instructions", [])}
                                          if route.get("route") else None),
                            "route": route.get("route", "")}
            docs = [d for d in legacy.all("documents")
                    if isinstance(d, dict) and d.get("application_id") == app_id]
            raw["documents"] = {"items": docs, "checklist": {},
                                "translations": legacy.all("translations"),
                                "qc": {}, "preflight": {}, "vpd": {}}
            raw["deadlines"] = [d for d in legacy.all("deadlines")
                                if isinstance(d, dict) and d.get("application_id") == app_id]
            raw["payments"] = {"prepared": [], "executed": [
                p for p in legacy.all("payments")
                if isinstance(p, dict) and p.get("application_id") == app_id]}
            raw["finance"] = next((f for f in legacy.all("finances")
                                   if isinstance(f, dict) and f.get("application_id") == app_id),
                                  FinanceState().model_dump())
            visas = [v for v in legacy.all("visas")
                     if isinstance(v, dict) and v.get("application_id") == app_id]
            if visas:
                v = visas[-1]
                raw["visa"] = {"case_id": v.get("visa_case_id", ""), "mission": v.get("mission", ""),
                               "status": v.get("visa_status", ""), **v}
            raw["housing"] = {"options": [], "secured": next(
                (h for h in legacy.all("housings") if isinstance(h, dict)), {})}
            raw["residence"] = {"anmeldung": {}, "permit": next(
                (p for p in legacy.all("permits") if isinstance(p, dict)), {})}
            raw["enrolment"] = legacy.get("enrolments", app_id, {}) or {}
            raw["consents"] = legacy.get("consents", user_id, {}) or {}
            raw["status"] = str(old_case.get("state", "PROSPECT")).upper()
            if raw["status"] not in STATES_UPPER:
                raw["status"] = "PROSPECT"
            # honest mapping: the semester-fee tx really happened (legacy kept the receipt)
            for _p in raw["payments"]["executed"]:
                if _p.get("purpose") == "SEMESTER_FEE" and _p.get("transaction_id") \
                        and not raw["enrolment"].get("semester_fee_tx"):
                    raw["enrolment"] = {**raw["enrolment"],
                                        "semester_fee_tx": _p["transaction_id"]}
            # provenance, not exemption: every legacy commitment gets a covering
            # EXECUTED approval stamped origin=legacy-migration, counted by the
            # SAME unit function R-COVER enforces with — minter and checker agree.
            _scopes = {"route.confirm": "ROUTE", "payment.execute": "PAYMENT",
                       "submission.execute": "SUBMISSION", "visa.execute": "VISA",
                       "enrolment.execute": "ENROLMENT"}
            raw = upgrade(raw)
            _provisional = ApplicationCase.model_validate(raw)
            _minted = []
            for _op, _n in commitment_units(_provisional).items():
                for _ in range(_n):
                    _minted.append(Approval(
                        approval_id=_uid("APR-LEGACY-"), case_id=_provisional.case_id,
                        scope=_scopes[_op], op=_op,
                        summary=("Legacy commitment grandfathered by migration provenance "
                                 "(predates spine approvals; see migration-gap tickets)."),
                        bound_paths={}, bound_policy={}, facts_hash="legacy",
                        status=ApprovalStatus.EXECUTED,
                        requested_by="migration", requested_at=_utcnow(),
                        approved_by="migration", approved_at=_utcnow(),
                        executed_at=_utcnow(), origin="legacy-migration"))
            raw["approvals"] = [a.model_dump() for a in _minted]
            migrated = ApplicationCase.model_validate(raw)
            # residual gaps become first-class findings on the case, not silence
            raw["tickets"] = [{"issue": f"migration gap [{v['rule']}]: {v['message']}",
                               "severity": "P2", "origin": "legacy-migration"}
                              for v in check_all(migrated)]
            migrated = ApplicationCase.model_validate(raw)
            migrated.events.append(CaseEvent(
                seq=len(migrated.events) + 1, ts=_utcnow(), actor="migration",
                kind="MIGRATE", event="legacy.migrated",
                summary=f"Migrated from legacy flat store (app {app_id}).",
                version=migrated.version))
            self.cases[migrated.case_id] = migrated
            return migrated


def json_dumps(v: Any) -> str:
    import json as _j
    try:
        return _j.dumps(v, sort_keys=True, default=str)
    except Exception:
        return str(v)


from .case import FinanceState  # noqa: E402  (kept local: import cycle guard)
from .lifecycle import STATES as _STATES  # noqa: E402

STATES_UPPER = set(_STATES)
