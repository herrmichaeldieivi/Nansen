"""Every cross-entity rule in exactly one place.

Checked on the post-patch candidate inside CaseStore.apply(). If two things
disagree about a student's state, the write is rejected here — it is never
an integration problem to shrug at.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

from pydantic import BaseModel

from .case import ApplicationCase, ApprovalStatus, MutationKind
from .clock import today as clock_today
from .lifecycle import STATES

_ENROL_IDX = STATES.index("ENROLMENT")
_VISA_ACTIVE = {"APPOINTMENT_SCHEDULED", "SUBMITTED", "GRANTED"}
_UA_ADVANCED = {"UNDER_REVIEW", "FORWARDED", "VPD_ISSUED"}
_SUBMITTED = {"SUBMITTED", "UNDER_REVIEW", "ADMITTED", "CONDITIONAL"}

Check = Callable[[ApplicationCase], str | None]


def _r_visa_gate(c: ApplicationCase) -> str | None:
    active = bool(c.visa.appointment_date) or c.visa.status in _VISA_ACTIVE
    if active and (c.admission.status not in ("ACCEPT", "CONDITIONAL")
                   or c.finance.status != "CONFIRMED"):
        return (f"visa initiation requires admission letter + confirmed finance "
                f"(admission={c.admission.status}, finance={c.finance.status})")
    return None


def _r_enrol_m10(c: ApplicationCase) -> str | None:
    if c.enrolment.matriculation_number and not (
            c.admission.letter and c.enrolment.semester_fee_tx and c.insurance.m10_receipt):
        return ("enrolment claim requires admission letter + semester-fee tx + M10 clearance; "
                "admission ≠ enrolment")
    return None


def _r_submit_gate(c: ApplicationCase) -> str | None:
    submitted = (c.submissions.ua.get("status") in ("SUBMITTED", *_UA_ADVANCED)
                 or c.submissions.portal.get("status") in _SUBMITTED)
    if not submitted:
        return None
    if not c.route.confirmed:
        return "submission requires a human-confirmed route"
    if not c.programmes.selected.get("programme_id"):
        return "submission requires a selected programme"
    if c.documents.qc.status != "PASS":
        return "submission requires QC PASS on documents"
    if not c.documents.preflight.passed:
        return "submission requires a passed preflight"
    if c.programmes.selected.get("vpd_required") and c.documents.vpd.status != "ISSUED":
        # portal submission may carry the VPD itself; ua submission without VPD is fine pre-issue
        if c.submissions.portal.get("status") in _SUBMITTED:
            return "portal submission requires an issued VPD for this programme"
    return None


def _r_route_gate(c: ApplicationCase) -> str | None:
    if c.route.confirmed and c.qualification.hzb_category in ("", "UNKNOWN"):
        return "route confirmation requires an assessed, known HZB category"
    return None


def _r_vpd_use(c: ApplicationCase) -> str | None:
    if c.submissions.portal.get("vpd_used"):
        vpd = c.documents.vpd
        if vpd.status != "ISSUED":
            return "portal submission references a VPD that was never issued"
        try:
            if vpd.expiry and date.fromisoformat(vpd.expiry) < clock_today():
                return "VPD expired (valid 1 year)"
        except ValueError:
            return "VPD expiry unparseable"
    return None


def _r_permit_gate(c: ApplicationCase) -> str | None:
    if c.residence.permit.get("status") in ("APPLIED", "ISSUED") \
            and not c.residence.anmeldung.get("certificate"):
        return "residence permit requires an Anmeldung certificate"
    return None


def _r_travel_gate(c: ApplicationCase) -> str | None:
    if c.travel.itinerary.get("booked") and c.visa.status != "GRANTED":
        return "travel booking requires a granted visa"
    return None


def _r_adm_neq_enr(c: ApplicationCase) -> str | None:
    if STATES.index(c.status) >= _ENROL_IDX and not c.enrolment.matriculation_number:
        return f"status {c.status} requires a matriculation record (admission ≠ enrolment)"
    return None


def _r_payment_match(c: ApplicationCase) -> str | None:
    """One executed payment per prepared intent, matched by `prepared_id`.

    Purpose-and-amount matching (WS4 replaced it) let two distinct intents of the
    same purpose cover one payment, and float equality decided legality.
    """
    prepared_ids = {p.prep_id for p in c.payments.prepared if p.prep_id}
    seen: set[str] = set()
    for ex in c.payments.executed:
        prep_id = ex.prepared_id
        if prep_id:
            if prep_id not in prepared_ids:
                return (f"executed payment {ex.transaction_id or ex.purpose} "
                        f"references unknown preparation '{prep_id}'")
            if prep_id in seen:
                return f"preparation '{prep_id}' was executed more than once"
            seen.add(prep_id)
            continue
        # Legacy rows written before `prepared_id` existed: fall back to a
        # purpose+amount match, but only against an intent not already consumed.
        match = [p for p in c.payments.prepared
                 if p.purpose == ex.purpose and p.amount == ex.amount
                 and p.prep_id not in seen]
        if not match:
            return (f"executed payment {ex.purpose} {ex.amount} has no matching preparation")
        seen.add(match[0].prep_id)
    return None


def _r_fee_before_ua_review(c: ApplicationCase) -> str | None:
    if c.submissions.ua.get("status") in _UA_ADVANCED:
        fees = [e for e in c.payments.executed
                if e.purpose in ("UNI_ASSIST_FEE", "VPD_FEE")
                and e.status == "CONFIRMED"]
        if not fees:
            return "uni-assist review requires a confirmed fee payment"
    return None


_VISA_OUTCOMES = {"GRANTED", "REJECTED", "REFUSED"}
_UA_SUBMITTED = {"SUBMITTED", *_UA_ADVANCED}


def commitment_units(c: ApplicationCase) -> dict[str, int]:
    """Count commitment-shaped facts per gated op. Single source of truth,
    shared by R-COVER and the migration minter so they cannot drift apart."""
    units = {"route.confirm": 0, "payment.execute": 0, "submission.execute": 0,
             "visa.execute": 0, "enrolment.execute": 0}
    if c.route.confirmed:
        units["route.confirm"] = 1
    units["payment.execute"] = len(c.payments.executed)
    if (c.submissions.ua or {}).get("status") in _UA_SUBMITTED:
        units["submission.execute"] += 1
    if (c.submissions.portal or {}).get("status") in _SUBMITTED:
        units["submission.execute"] += 1
    if c.visa.appointment_date or c.visa.status == "APPOINTMENT_SCHEDULED":
        units["visa.execute"] += 1
    if c.visa.status in ("SUBMITTED", "GRANTED"):
        units["visa.execute"] += 1
    if c.enrolment.matriculation_number:
        units["enrolment.execute"] = 1
    return units


def _r_cover(c: ApplicationCase) -> str | None:
    # Authorization lives in the data, not in the writer's choice of endpoint:
    # every commitment-shaped fact must trace to an EXECUTED approval for the
    # matching op. APPROVED-but-unexecuted covers nothing (the window between
    # approval and execution is exactly what drift-checking protects).
    # NOTE: check_all runs AFTER _check_gated in apply(), so a legitimate
    # EXECUTE already has its approval marked EXECUTED on the candidate.
    owner = f"student:{c.student.student_id}" if c.student.student_id else None
    covered: dict[str, int] = {}
    for a in c.approvals:
        # cover must be owner-signed (or migration-provenanced): an EXECUTED
        # marking alone is not authorization without a legitimate signer.
        if a.status == ApprovalStatus.EXECUTED and (
                a.origin == "legacy-migration" or (owner and a.approved_by == owner)):
            covered[a.op] = covered.get(a.op, 0) + 1
    for op, n in commitment_units(c).items():
        if n > covered.get(op, 0):
            return (f"commitment-shaped state needs a covering executed '{op}' approval "
                    f"({n} unit(s), {covered.get(op, 0)} executed approval(s))")
    return None


def _js(v) -> str:
    import json

    from pydantic import BaseModel

    if isinstance(v, BaseModel):
        v = v.model_dump(mode="json")
    return json.dumps(v, sort_keys=True, default=str)


def check_transition(case: ApplicationCase, candidate: ApplicationCase,
                     mut) -> list[dict]:
    """R-LEDGER: history cannot be rewritten. Needs (before, after, kind), so
    it is called from apply() rather than living in check_all.

    Split of duties with R-COVER: COVER authorizes the CREATION of new
    commitments (needs an executed approval); LEDGER protects EXISTING
    records (append-only, forward-only, write-once). Recorded outcomes
    (decisions, poll results) may evolve forward via plain notes; anything
    that claims or rewrites a commitment requires approved EXECUTE kind.
    """
    out: list[dict] = []

    def bad(path: str, reason: str):
        out.append({"rule": "R-LEDGER", "path": path, "message": reason})

    exe = (mut.kind == MutationKind.EXECUTE)

    # system-managed fields: the commit logic owns these; no patch may touch them.
    # (updated_at is recomputed at commit, so a patched value is dead — no rule needed.)
    for _f in ("case_id", "created_at", "events", "version", "idempotency_keys",
               "policy_versions"):
        if _js(getattr(case, _f)) != _js(getattr(candidate, _f)):
            bad(_f, f"{_f} is system-managed and cannot be patched")

    if case.student.student_id != candidate.student.student_id:
        bad("student.student_id", "student ID is system-managed and cannot be changed")

    if _js(case.documents.preflight) != _js(candidate.documents.preflight) and mut.actor != "svc:documents":
        bad("documents.preflight", "preflight results can only be recorded by the document service")

    # approvals section: only the spine's own flows may change it. PATCH/POLICY
    # writers cannot mint cover for themselves; an EXECUTE may only carry its
    # own approval's APPROVED->EXECUTED marking (written by _check_gated, not
    # by the patch); APPROVE-kind diffs are constrained to the decision edges.
    # (Raw APPROVE-kind mutations never reach here: apply() rejects them.)
    _old_ap = {a.approval_id: a for a in case.approvals}
    _new_ap = {a.approval_id: a for a in candidate.approvals}
    if mut.kind not in (MutationKind.APPROVE, MutationKind.EXECUTE):
        if _js(case.approvals) != _js(candidate.approvals):
            bad("approvals", "approval records can only change through the spine's approval flows")
    elif mut.kind == MutationKind.APPROVE:
        _added = [i for i in _new_ap if i not in _old_ap]
        _removed = [i for i in _old_ap if i not in _new_ap]
        if _removed:
            bad("approvals", "approval records cannot be deleted")
        for _aid in _added:
            if _new_ap[_aid].status != ApprovalStatus.PENDING:
                bad("approvals", "new approval records enter as PENDING or not at all")
        for _aid in _new_ap:
            if _aid in _added or _js(_new_ap[_aid]) == _js(_old_ap[_aid]):
                continue
            _o, _n = _old_ap[_aid], _new_ap[_aid]
            if (_o.status, _n.status) not in (
                    (ApprovalStatus.PENDING, ApprovalStatus.APPROVED),
                    (ApprovalStatus.PENDING, ApprovalStatus.INVALIDATED),
                    (ApprovalStatus.APPROVED, ApprovalStatus.INVALIDATED)):
                bad("approvals", f"approval {_aid}: forbidden status edge "
                                 f"{_o.status.value}->{_n.status.value}")
                continue
            _ro = _o.model_dump(exclude={"status", "approved_by", "approved_at",
                                         "invalidated_reason", "delta"})
            _rn = _n.model_dump(exclude={"status", "approved_by", "approved_at",
                                         "invalidated_reason", "delta"})
            if _js(_ro) != _js(_rn):
                bad("approvals", f"approval {_aid}: only decision fields may change")
    else:  # EXECUTE: membership fixed, and only the own-marking may differ
        if _js(sorted(_old_ap)) != _js(sorted(_new_ap)):
            bad("approvals", "an EXECUTE cannot add or remove approval records")
        else:
            for _aid, _a in _new_ap.items():
                _o = _old_ap[_aid]
                if _js(_a) == _js(_o):
                    continue
                if _aid != mut.approval_id or _o.status != ApprovalStatus.APPROVED \
                        or _a.status != ApprovalStatus.EXECUTED:
                    bad("approvals", "an EXECUTE may only mark its own approval executed")
                    continue
                _ro = _o.model_dump(exclude={"status", "executed_at"})
                _rn = _a.model_dump(exclude={"status", "executed_at"})
                if _js(_ro) != _js(_rn):
                    bad("approvals", "an EXECUTE may only mark its own approval executed")

    # payments ledger: append-only, identical prefix (correct via reversals, never rewrites)
    old_ex = list(case.payments.executed)
    new_ex = list(candidate.payments.executed)
    if len(new_ex) < len(old_ex) or any(_js(a) != _js(b) for a, b in zip(old_ex, new_ex)):
        bad("payments.executed",
            "executed payments are append-only: existing entries are immutable")

    # submission channels: creation needs approved execution; outcomes evolve
    # forward via notes; record fields immutable once set; no backwards moves
    for ch in ("ua", "portal"):
        old = getattr(case.submissions, ch) or {}
        new = getattr(candidate.submissions, ch) or {}
        os_ = old.get("status", "") or ""
        ns_ = new.get("status", "") or ""
        if not os_ and ns_ and not exe:
            bad(f"submissions.{ch}.status",
                f"claiming a submission ({ns_}) requires approved execution, not a recorded note")
        elif os_ and not ns_:
            bad(f"submissions.{ch}.status",
                "a claimed submission cannot be un-claimed")
        elif os_ and ns_ != os_ and ns_ == "SUBMITTED" and not exe:
            bad(f"submissions.{ch}.status",
                f"status cannot move backwards {os_} -> SUBMITTED without a fresh "
                f"approved execution (re-submission needs approval)")
        for k, v in new.items():
            if k != "status" and k in old and _js(old[k]) != _js(v) \
                    and old[k] not in (None, "", {}, []):
                bad(f"submissions.{ch}.{k}", "submission record fields are immutable once set")
        for k, v in old.items():
            if k != "status" and v not in (None, "", {}, []) \
                    and (k not in new or new[k] in (None, "", {}, [])):
                bad(f"submissions.{ch}.{k}", "submission record fields cannot be deleted")

    # route: any change needs approved execution (re-confirmation is a fresh approval)
    if _js(case.route.confirmed) != _js(candidate.route.confirmed) and not exe:
        bad("route.confirmed", "route confirmation can only change through approved execution")

    # visa booking facts: EXECUTE-only; only terminal outcomes may be recorded
    if (case.visa.appointment_date or "") != (candidate.visa.appointment_date or "") and not exe:
        bad("visa.appointment_date",
            "a visa appointment can only be booked or changed through approved execution")
    if (case.visa.case_id or "") != (candidate.visa.case_id or "") and not exe:
        bad("visa.case_id", "visa case id can only change through approved execution")
    ovs, nvs = case.visa.status or "", candidate.visa.status or ""
    if not ovs and nvs and not exe:
        bad("visa.status", f"claiming visa status {nvs} requires approved execution")
    elif ovs and nvs != ovs and nvs not in _VISA_OUTCOMES and not exe:
        bad("visa.status",
            f"visa status {ovs} -> {nvs} requires approved execution "
            f"(only terminal outcomes may be recorded)")

    # enrolment anchors: write-once, and creation needs approved execution
    for f in ("matriculation_number", "semester_fee_tx"):
        o, n = getattr(case.enrolment, f) or "", getattr(candidate.enrolment, f) or ""
        if o and n != o:
            bad(f"enrolment.{f}", "enrolment anchor is immutable once set")
        elif not o and n and not exe:
            bad(f"enrolment.{f}", "claiming enrolment requires approved execution")
    return out


INVARIANTS: list[tuple[str, str, Check]] = [
    ("R-VISA-GATE", "no visa initiation without admission + confirmed finance", _r_visa_gate),
    ("R-ENROL-M10", "no enrolment claim without M10 clearance", _r_enrol_m10),
    ("R-SUBMIT-GATE", "no submission without confirmed route + QC + preflight", _r_submit_gate),
    ("R-ROUTE-GATE", "no confirmed route without known HZB", _r_route_gate),
    ("R-VPD-USE", "VPD use requires issued, unexpired VPD", _r_vpd_use),
    ("R-PERMIT-GATE", "no permit without Anmeldung", _r_permit_gate),
    ("R-TRAVEL-GATE", "no travel booking without granted visa", _r_travel_gate),
    ("R-ADM-NEQ-ENR", "admission is never enrolment", _r_adm_neq_enr),
    ("R-PAYMENT-MATCH", "executed payments match a preparation", _r_payment_match),
    ("R-FEE-UA", "uni-assist review requires confirmed fee", _r_fee_before_ua_review),
    ("R-COVER", "commitment-shaped state requires a covering executed approval", _r_cover),
]


def check_all(case: ApplicationCase) -> list[dict]:
    """Return violations as [{rule, description, message}]. Empty = clean."""
    out = []
    for rid, desc, fn in INVARIANTS:
        try:
            msg = fn(case)
        except Exception as exc:  # a crashing check is itself a finding
            msg = f"check error: {exc}"
        if msg:
            out.append({"rule": rid, "description": desc, "message": msg})
    return out


_ACTOR_CLASSES = ("student", "delegate", "svc", "admin", "spine", "system", "migration")


def check_actor(case: ApplicationCase, candidate: ApplicationCase, mut,
                internal: bool = False) -> list[dict]:
    """R-ACTOR: who may speak, and on which channel.

    v1 authority model (F-1):
      - actors are classified: student:{id} | delegate:{id} | svc:{name} |
        admin (bare). Anything else is rejected. spine/system/migration are
        reserved for internal flows and never valid on raw mutations.
      - the owning student (student:{case.student.student_id}) may PATCH
        records and is the ONLY approver (approval is non-transferable in v1).
      - granted, unrevoked delegates may PATCH records (never grants, never
        approve, never execute).
      - services (svc:*) may PATCH records, request approvals, and EXECUTE
        approved work. Separation of duties: services propose, students dispose.
      - admin is policy-plane only: POLICY-kind, event-only, never case state.
    Called in apply() after the candidate is built, before any semantic
    evaluation (lifecycle/gated/invariants/ledger): authentication first.
    """
    out: list[dict] = []

    def bad(reason: str):
        out.append({"rule": "R-ACTOR", "message": reason})

    actor = mut.actor or ""
    cls, _, ident = actor.partition(":")
    if cls not in _ACTOR_CLASSES or (cls in ("student", "delegate", "svc") and not ident) \
            or (cls in ("admin", "spine", "system", "migration") and ident):
        bad(f"malformed actor '{actor}': want student:{{id}} | delegate:{{id}} | "
            f"svc:{{name}} | admin")
        return out
    if cls in ("spine", "system", "migration") and not internal:
        bad(f"actor '{actor}' is reserved for internal flows")
        return out
    if internal:
        return out  # the spine talking to itself: request/approve/invalidate flows
    if cls == "admin":
        if mut.kind != MutationKind.POLICY:
            bad("admin is policy-plane only and may not write case state")
        elif mut.patch:
            bad("POLICY mutations are event-only (policy data lives outside the case)")
        return out
    if mut.kind == MutationKind.POLICY:  # only admin reaches past the POLICY gate; defensive
        bad("policy updates require actor 'admin'")
        return out
    if mut.kind == MutationKind.APPROVE:
        return out  # internal-marker gate in apply() is authoritative
    if mut.kind == MutationKind.EXECUTE and cls != "svc":
        bad("only services may execute approved work")
        return out
    # PATCH from here on
    owner = f"student:{case.student.student_id}" if case.student.student_id else None
    touched = {p.split(".")[0] for p in (mut.patch or {})}
    if "grants" in touched:
        if actor != owner:
            bad("only the owning student may manage delegate grants")
            return out
        old_g = case.grants or []
        new_g = candidate.grants or []
        if any(not isinstance(g, dict) or not g.get("delegate_id") for g in new_g):
            bad("grants must be {delegate_id, ...} records")
        old_ids = [g.get("delegate_id") for g in old_g if isinstance(g, dict)]
        new_ids = [g.get("delegate_id") for g in new_g if isinstance(g, dict)]
        if set(old_ids) - set(new_ids):
            bad("grants cannot be deleted; revoke them instead")
        for g in new_g:
            if not isinstance(g, dict):
                continue
            o = next((x for x in old_g if isinstance(x, dict)
                      and x.get("delegate_id") == g.get("delegate_id")), None)
            if o is None:
                continue
            ro = {k: v for k, v in o.items() if k != "revoked"}
            rn = {k: v for k, v in g.items() if k != "revoked"}
            if _js(ro) != _js(rn):
                bad(f"grant '{g.get('delegate_id')}': only revocation edits are allowed")
            elif o.get("revoked") and not g.get("revoked"):
                bad(f"grant '{g.get('delegate_id')}': revoked grants stay revoked")
        return out
    if cls == "student" and actor != owner:
        bad("a student may only write their own case")
    elif cls == "delegate":
        ok = {g.get("delegate_id") for g in (case.grants or [])
              if isinstance(g, dict) and not g.get("revoked")}
        if ident not in ok:
            bad(f"delegate '{ident}' is not granted on this case")
    return out

# ---- R-AI-ADVISORY: model output is a proposal until a human confirms ------
# The harness (nansen/harness) attaches `reading` blocks to documents. Those
# are suggestions. This rule is what makes them stay suggestions when the
# spine is the one holding the pen:
#   (a) a `reading` may never be born confirmed — confirmed=True requires the
#       confirming actor to be the owning student, recorded as confirmed_by;
#   (b) a doc field the reading PROPOSED (grade/holder_name/...) may only take
#       the proposed value once the reading is confirmed — no service may copy
#       AI output onto the record on its own;
#   (c) confirmation cannot be undone or re-attributed (write-once).
# Enforced at the spine, not the agent: a clever agent has no keys anyway.
_PROPOSABLE = ("detected_type", "language", "holder_name", "issuer", "issue_date",
               "grade", "pages_seen", "pages_expected", "has_official_stamp", "has_signature")
_PROPOSED_TO_FIELD = {"detected_type": "type", "language": "original_language"}


def check_ai_advisory(case: ApplicationCase, candidate: ApplicationCase, mut) -> list[dict]:
    out: list[dict] = []

    def bad(reason: str):
        out.append({"rule": "R-AI-ADVISORY", "message": reason})

    owner = f"student:{case.student.student_id}" if case.student.student_id else None
    old_docs = {d.document_id: d.model_dump(mode="json")
                for d in (case.documents.items or [])}
    for d in (d.model_dump(mode="json") for d in (candidate.documents.items or [])):
        rd = d.get("reading")
        if not isinstance(rd, dict):
            continue
        did = d.get("document_id")
        old = old_docs.get(did) or {}
        old_rd = old.get("reading") if isinstance(old.get("reading"), dict) else {}
        # (c) write-once: an already-confirmed reading cannot change
        if old_rd.get("confirmed"):
            if not rd.get("confirmed") or rd.get("confirmed_by") != old_rd.get("confirmed_by") \
                    or _js(rd.get("proposed")) != _js(old_rd.get("proposed")):
                bad(f"document {did}: a confirmed reading is write-once")
            continue
        # (a) a confirmation must be the owner's own act, on this mutation
        if rd.get("confirmed"):
            if mut.actor != owner:
                bad(f"document {did}: only the owning student may confirm an AI reading "
                    f"(actor {mut.actor})")
            if rd.get("confirmed_by") != mut.actor:
                bad(f"document {did}: confirmed_by must be the confirming actor")
            if not rd.get("confirmed_at"):
                bad(f"document {did}: confirmation needs a timestamp")
        # (b) proposed values may only land on the record via confirmation.
        # Fires when an EXISTING record field CHANGES to the AI's value (a new
        # doc whose declared label happens to agree with the reader is fine:
        # the student declared it, the AI merely concurred).
        proposed = rd.get("proposed") if isinstance(rd.get("proposed"), dict) else {}
        for k, v in proposed.items():
            field = _PROPOSED_TO_FIELD.get(k, k)
            if not old or field not in d:
                continue
            if _js(d.get(field)) == _js(v) and _js(old.get(field)) != _js(v):
                if not rd.get("confirmed") or mut.actor != owner:
                    bad(f"document {did}: field '{field}' took the AI-proposed value "
                        f"without the owner's confirmation")
    # ---- Build 4.10: form readings (lease / Anmeldung / permit) obey the same three clauses.
    # The reading lives at <section>.<kind>_reading; its proposals may only land on the
    # neighbouring record (<section>.<kind> or housing.secured) through the owner's confirmation.
    for label, get_rd, get_rec in _FORM_READINGS:
        rd, old_rd = get_rd(candidate), get_rd(case)
        if not isinstance(rd, dict) or not rd:
            continue
        old_rd = old_rd if isinstance(old_rd, dict) else {}
        if old_rd.get("confirmed"):
            unchanged = rd.get("confirmed") and rd.get("confirmed_by") == old_rd.get("confirmed_by") \
                and _js(rd.get("proposed")) == _js(old_rd.get("proposed"))
            superseded = (not rd.get("confirmed")) and _js(rd.get("supersedes")) == _js(old_rd)
            if not (unchanged or superseded):
                bad(f"{label}: a confirmed reading is write-once (a re-read must carry it under 'supersedes')")
            if unchanged:
                continue
        if rd.get("confirmed"):
            if mut.actor != owner:
                bad(f"{label}: only the owning student may confirm an AI reading (actor {mut.actor})")
            if rd.get("confirmed_by") != mut.actor:
                bad(f"{label}: confirmed_by must be the confirming actor")
            if not rd.get("confirmed_at"):
                bad(f"{label}: confirmation needs a timestamp")
        # (b) a value the AI had ALREADY proposed on the case may land on the record only through
        # the owner's confirmation. The mutation that first records a reading is exempt: the
        # student's declared facts may happen to agree with what the reader saw (concurrence).
        rec_new, rec_old = get_rec(candidate) or {}, get_rec(case) or {}
        prior: dict = {}
        for p in old_rd.get("proposed") or []:
            if isinstance(p, dict) and isinstance(p.get("fields"), dict):
                prior.update(p["fields"])
        for k, v in prior.items():
            if v in (None, "", [], {}):
                continue
            if _js(rec_new.get(k)) == _js(v) and _js(rec_old.get(k)) != _js(v):
                if not rd.get("confirmed") or mut.actor != owner:
                    bad(f"{label}: field '{k}' took the AI-proposed value without the owner's confirmation")
    # ---- Build 5.0: outreach — proposals (research contacts, reply classes) are model output; a record may
    # only come from the owner's hand. Contacts: every entry must be confirmed by the owner (or typed by them);
    # threads: replies must carry confirmed_by = owner; nothing else may write either list.
    try:
        oc_new, oc_old = list(candidate.outreach.contacts), list(case.outreach.contacts)
        ot_new, ot_old = list(candidate.outreach.threads), list(case.outreach.threads)
    except AttributeError:
        oc_new = oc_old = ot_new = ot_old = []
    if _js(oc_new) != _js(oc_old) or _js(ot_new) != _js(ot_old):
        if mut.actor != owner:
            bad("outreach: only the owning student may change the contact book or the thread log (services propose, the student confirms)")
        for c in oc_new:
            if isinstance(c, dict) and (not c.get("confirmed") or c.get("confirmed_by") != owner):
                bad(f"outreach: contact {c.get('email', '?')} is not confirmed by the owner")
        for t in ot_new:
            for r in (t.get("replies", []) if isinstance(t, dict) else []):
                if not isinstance(r, dict) or r.get("confirmed_by") != owner:
                    bad(f"outreach: thread {t.get('thread_id', '?')} carries an unconfirmed reply")
                if len(str(r.get("text", ""))) > 0:
                    bad(f"outreach: thread {t.get('thread_id', '?')} stores reply text on the record (hash only)")

    # ---- Build 4.12: narrator voices (`<section>.voice`, `advisory: True`) are text with a receipt.
    # They propose nothing, so nothing may ever "land" from them: a voice record can never be marked
    # confirmed, and its explanation text can never appear as a fact anywhere else on the case.
    for label, get_v in _VOICES:
        v = get_v(candidate)
        if isinstance(v, BaseModel):
            v = v.model_dump()
        if not isinstance(v, dict) or not v:
            continue
        if v.get("confirmed"):
            bad(f"{label}: a narrator voice is advisory text and cannot be confirmed")
        text = str(v.get("explanation") or "").strip()
        if len(text) >= 20:
            facts = candidate.model_dump(exclude={"events", "approvals", "idempotency_keys"})
            for path, val in _walk(facts):
                if path.endswith(".explanation") or ".voice." in f".{path}." or path.endswith("narration.explanation") or ".narration." in f".{path}.":
                    continue
                if isinstance(val, str) and text in val:
                    bad(f"{label}: narration text copied onto the record at '{path}'")
                    break
    return out


def _walk(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{prefix}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{prefix}{i}.")
    else:
        yield prefix[:-1], obj


_VOICES = (
    ("payments voice", lambda c: getattr(c.payments, "voice", None)),
    ("finance voice", lambda c: getattr(c.finance, "voice", None)),
    ("travel voice", lambda c: getattr(c.travel, "voice", None)),
)


_FORM_READINGS = (
    ("housing lease reading",
     lambda c: getattr(c.housing, "lease_reading", None),
     lambda c: (getattr(c.housing, "lease", None) or {}) | (c.housing.secured or {})),
    ("anmeldung reading",
     lambda c: getattr(c.residence, "anmeldung_reading", None),
     lambda c: c.residence.anmeldung),
    ("permit reading",
     lambda c: getattr(c.residence, "permit_reading", None),
     lambda c: c.residence.permit),
    ("insurance reading",
     lambda c: getattr(c.insurance, "reading", None),
     lambda c: {k: v for k, v in c.insurance.model_dump().items() if k != "reading"}),
)
