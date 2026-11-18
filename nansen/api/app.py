"""Nansen control plane — spine-first, key-scoped auth (F-1 prototype).

Authentication model (prototype-grade, honest about it):
  - POST /cases mints an owner key (bearer). Case-scoped reads/writes require
    the owner key, a delegate key, or the admin key.
  - The server stamps every mutation with the authenticated identity.
    Client-supplied actor/by values are IGNORED. The spine re-validates
    everything (defense in depth: a compromised endpoint still faces R-ACTOR).
  - Raw /mutate accepts PATCH (notes/records) only. EXECUTE/APPROVE flow
    through service calls + POST /approve. There is no raw path to commitments.
  - Keys live in process memory: a restart invalidates them (documented
    limitation; production wires a real identity store — see FOLLOW_UP.md F-1).

Run:  uvicorn nansen.api.app:app --host 0.0.0.0 --port 8000
Try:   POST /cases  ->  use owner_key as `Authorization: Bearer <key>`
"""
from __future__ import annotations

import os
import secrets
from datetime import date, datetime, timezone
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, field_validator

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore, SpineRejected


def nansen_env() -> str:
    """Runtime environment. Unset defaults to prod (fail closed)."""
    return (os.environ.get("NANSEN_ENV") or "prod").strip().lower() or "prod"


_ADMIN_KEY_UNSET = object()


def resolve_admin_key(
    env: str | None = None,
    key: str | None | object = _ADMIN_KEY_UNSET,
) -> str:
    """Admin credential policy: required in prod; ephemeral allowed in dev (never printed)."""
    env_name = (env if env is not None else nansen_env())
    if key is _ADMIN_KEY_UNSET:
        admin = os.environ.get("NANSEN_ADMIN_KEY")
    else:
        admin = key  # type: ignore[assignment]
    if env_name == "prod":
        if not admin:
            raise RuntimeError(
                "NANSEN_ADMIN_KEY is required when NANSEN_ENV=prod "
                "(or when NANSEN_ENV is unset)"
            )
        return str(admin)
    return str(admin) if admin else secrets.token_urlsafe(24)


def _require_dev() -> None:
    if nansen_env() != "dev":
        raise HTTPException(status_code=404, detail="not found")


app = FastAPI(title="Nansen Spine API", version="0.17.0")
BUS = EventBus()
CASES = CaseStore(bus=BUS)
KEYS: dict[str, dict] = {}  # key -> {"case_id", "role", "actor"}
ADMIN_KEY = resolve_admin_key()


def _mint(case_id: str, role: str, actor: str) -> str:
    key = secrets.token_urlsafe(24)
    KEYS[key] = {"case_id": case_id, "role": role, "actor": actor}
    return key


def _owner_of(case_id: str) -> str:
    return f"student:{CASES.get(case_id).student.student_id}"


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "missing bearer key")
    return token


def _auth(request: Request, case_id: str | None = None,
          owner_only: bool = False) -> str:
    """Resolve the authenticated actor. Admin bypasses case scoping."""
    token = _bearer(request)
    if token == ADMIN_KEY:
        return "admin"
    ident = KEYS.get(token)
    if ident is None:
        raise HTTPException(401, "unknown key")
    if case_id is not None and ident["case_id"] != case_id:
        raise HTTPException(403, "key is not scoped to this case")
    if owner_only and ident["role"] != "owner":
        raise HTTPException(403, "owner key required")
    return ident["actor"]


def _admin(request: Request) -> None:
    if _bearer(request) != ADMIN_KEY:
        raise HTTPException(403, "admin key required")


def _rejected(e: SpineRejected):
    return JSONResponse(status_code=409, content={"rejected": e.kind,
                                                  "message": str(e), "details": e.details})


def _server_today() -> str:
    """Trusted server clock; injectable by internal tests, never from requests."""
    return date.today().isoformat()


class RunRequest(BaseModel):
    agent: str
    application_id: str = "api-app-001"
    user_id: str = "api-user"
    payload: dict[str, Any] = {}


class CreateCaseRequest(BaseModel):
    student: dict[str, Any] = {}
    university: str = ""
    programme_id: str = ""
    model_config = {"extra": "forbid"}

    @field_validator("student")
    @classmethod
    def student_identity_is_server_managed(cls, student):
        if "student_id" in student:
            raise ValueError("student_id is server-managed")
        return student


class MutationRequest(BaseModel):
    patch: dict[str, Any]
    expected_version: int
    model_config = {"extra": "forbid"}


class ApproveRequest(BaseModel):
    approval_id: str


class DelegateRequest(BaseModel):
    delegate_id: str


@app.get("/health")
def health():
    return {"ok": True, "services": ["eligibility", "documents", "application",
                                     "postadmission", "enrolment", "platform"],
            "advisory_agents": 29, "cases": len(CASES.cases),
            "auth": "bearer keys (process-memory prototype)"}


# ---------------- public: advisory compute + reference data ----------------
@app.get("/harness")
def harness_status():
    """Which agents wear the leash, which eyes they use, and how often they fell back."""
    from nansen.agents import REGISTRY
    from nansen.harness import harness_for
    out = {}
    for name, cls in REGISTRY.items():
        if getattr(cls, "harnessed", False):
            out[name] = {"task": getattr(cls, "harness_task", ""), **harness_for(name).health()}
    return {"harnessed": out, "rule": "R-AI-ADVISORY",
            "note": "model output is a proposal until student:{owner} confirms; see docs/harness/README.md"}


@app.get("/agents")
def agents():
    from nansen.agents import REGISTRY
    return {"count": len(REGISTRY), "mode": "advisory compute — stateless, cannot write",
            "agents": [{"name": n, "domain": c.domain,
                        "responsibilities": c.responsibilities} for n, c in REGISTRY.items()]}


@app.post("/run")
def run(req: RunRequest):
    """Advisory compute only: runs an agent STORAGELESS and returns its proposal."""
    _require_dev()
    from nansen.agents import REGISTRY
    from nansen.core.base import AgentContext
    cls = REGISTRY.get(req.agent)
    if not cls:
        raise HTTPException(404, f"unknown agent '{req.agent}'")
    res = cls(event_bus=BUS, store=None).run(
        AgentContext(application_id=req.application_id, user_id=req.user_id,
                     payload=req.payload))
    out = res.model_dump()
    out["_note"] = "proposal only — nothing was written. Mutate via POST /case/{id}/mutate."
    return out


@app.post("/route/decide")
def route_decide(req: dict):
    _require_dev()
    from nansen.core.route_engine import decide
    return decide(**req).model_dump()


@app.post("/cascade")
def cascade(anchor: str, direction: str = "upstream", route: str = "UNI_ASSIST",
            aps_required: bool = False):
    _require_dev()
    from nansen.core.cascade import build_cascade
    return {"nodes": [n.model_dump() for n in
                      build_cascade(anchor, direction, route, aps_required)]}


@app.post("/preflight")
def preflight(bundle: dict):
    _require_dev()
    from nansen.core.preflight import run_preflight
    return run_preflight({**bundle, "today": _server_today()})


@app.get("/failures")
def failures():
    from nansen.core.failures import FAILURES
    return {"codes": {k: v["title"] for k, v in FAILURES.items()}}


@app.get("/failures/{code}")
def failure(code: str):
    from nansen.core.failures import advise
    return advise(code)


@app.post("/failures/classify-rejection")
def classify_rejection(payload: dict):
    from nansen.core.failures import classify_rejection as classify
    return classify(payload.get("text", ""))


@app.get("/lifecycle")
def lifecycle():
    from nansen.core.lifecycle import describe
    return describe()


# ---------------- programme catalogue (JSON / CSV / XLSX) ----------------
@app.get("/catalogue")
def catalogue_status():
    """Which catalogue discovery reads right now: source, format, content-hash version, rejected rows."""
    from nansen.core import catalogue as C
    return C.active().summary()


@app.get("/catalogue/programmes")
def catalogue_programmes():
    from nansen.core import catalogue as C
    cat = C.active()
    return {"version": cat.version, "programmes": cat.programmes}


@app.get("/catalogue/template.{fmt}")
def catalogue_template(fmt: str):
    """Download the current catalogue as a CSV or XLSX template staff can edit and re-upload."""
    from nansen.core import catalogue as C
    cat = C.active()
    if fmt == "csv":
        return Response(C.write_csv(cat.programmes), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=programmes.csv"})
    if fmt == "xlsx":
        return Response(C.write_xlsx(cat.programmes),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename=programmes.xlsx"})
    raise HTTPException(404, "template format must be csv or xlsx")


@app.post("/catalogue/validate")
async def catalogue_validate(request: Request, file: UploadFile = File(...), sheet: str | None = None):
    """Dry run: parse a CSV/XLSX/JSON catalogue and report what would load. Admin only. Changes nothing."""
    _admin(request)
    from nansen.core import catalogue as C
    data = await file.read()
    try:
        cat = C.load_catalogue_bytes(data, name=file.filename or "upload", sheet=sheet)
    except Exception as exc:
        raise HTTPException(400, f"unreadable catalogue: {type(exc).__name__}: {exc}")
    return {**cat.summary(), "rejected_rows": cat.rejected, "columns_seen": cat.columns_seen,
            "preview": cat.programmes[:3]}


@app.post("/catalogue")
async def catalogue_upload(request: Request, file: UploadFile = File(...), sheet: str | None = None,
                           allow_partial: bool = False):
    """Make an uploaded CSV/XLSX/JSON catalogue the active one. Admin only.
    Rejected rows never enter. By default a file with ANY rejected row is refused
    (409) so a typo cannot silently shrink the catalogue; pass allow_partial=true
    to load the valid rows anyway. The version (name@sha) lands in every
    shortlist's ledger basis from now on."""
    _admin(request)
    from nansen.core import catalogue as C
    data = await file.read()
    try:
        cat = C.load_catalogue_bytes(data, name=file.filename or "upload", sheet=sheet)
    except Exception as exc:
        raise HTTPException(400, f"unreadable catalogue: {type(exc).__name__}: {exc}")
    if not cat.programmes:
        raise HTTPException(400, {"error": "no valid programmes", "rejected_rows": cat.rejected})
    if cat.rejected and not allow_partial:
        return JSONResponse(status_code=409, content={"error": "catalogue has rejected rows; fix them or pass allow_partial=true",
                                                      **cat.summary(), "rejected_rows": cat.rejected})
    C.set_active(cat)
    BUS.publish("catalogue.activated", {"version": cat.version, "programmes": len(cat.programmes),
                                        "rejected": len(cat.rejected), "by": "admin"})
    return {"activated": True, **cat.summary(), "rejected_rows": cat.rejected}


@app.delete("/catalogue")
def catalogue_reset(request: Request):
    """Back to the file on disk (`nansen/data/programmes.json`). Admin only."""
    _admin(request)
    from nansen.core import catalogue as C
    C.set_active(None)
    BUS.publish("catalogue.reset", {"by": "admin"})
    return C.active().summary()


@app.get("/policy/versions")
def policy_versions():
    from nansen.core.policy import policy_versions as pv
    return pv()


# ---------------- the spine (key-scoped) ----------------
@app.post("/cases")
def create_case(req: CreateCaseRequest):
    case = CASES.create(student=req.student, university=req.university,
                        programme_id=req.programme_id)
    actor = f"student:{case.student.student_id}"
    return {"case_id": case.case_id, "status": case.status, "version": case.version,
            "owner_key": _mint(case.case_id, "owner", actor)}


@app.get("/case/{case_id}")
def get_case(case_id: str, request: Request):
    _auth(request, case_id)
    try:
        return CASES.get(case_id).model_dump()
    except SpineRejected as e:
        return _rejected(e)


@app.get("/spine/{case_id}")
def get_spine(case_id: str, request: Request):
    """THE test: one coherent object, all nested entities, a single status enum."""
    return get_case(case_id, request)


@app.post("/case/{case_id}/mutate")
def mutate(case_id: str, mutation: MutationRequest, request: Request):
    actor = _auth(request, case_id)
    try:
        out = CASES.apply({"case_id": case_id, "actor": actor, "kind": "PATCH",
                           "patch": mutation.patch, "expected_version": mutation.expected_version})
    except SpineRejected as e:
        return _rejected(e)
    return {"duplicate": out.duplicate, "moved": out.moved,
            "transition": out.transition, "case": out.case.model_dump()}



@app.post("/case/{case_id}/approve")
def approve(case_id: str, req: ApproveRequest, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    try:
        ap = CASES.approve(case_id, req.approval_id, by=actor)
    except SpineRejected as e:
        return _rejected(e)
    return ap.model_dump()


@app.get("/case/{case_id}/events")
def events(case_id: str, request: Request):
    _auth(request, case_id)
    try:
        return {"events": [e.model_dump() for e in CASES.get(case_id).events]}
    except SpineRejected as e:
        return _rejected(e)


class ExplainRequest(BaseModel):
    question: str = ""
    today: str | None = None
    record: bool = True


class WhatIfRequest(BaseModel):
    event: str
    payload: dict[str, Any] = {}
    today: str | None = None
    record: bool = True


@app.post("/case/{case_id}/explain")
def explain_case(case_id: str, req: ExplainRequest, request: Request):
    """'Where is my application and what happens next?' — read-only, from the spine.
    Owner, delegate or admin may ask. The only write is a `case.explained` ledger entry."""
    _auth(request, case_id)
    from nansen.services.application import ApplicationService
    try:
        out = ApplicationService(CASES).tracking(case_id, question=req.question, today=_server_today(), record=req.record)
    except SpineRejected as e:
        return _rejected(e)
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/what-if")
def what_if(case_id: str, req: WhatIfRequest, request: Request):
    """Dry run: what would `event` do to this case right now? Nothing is applied."""
    _auth(request, case_id)
    from nansen.services.platform import PlatformService
    try:
        out = PlatformService(CASES).explain_transition(case_id, req.event, req.payload, today=_server_today(), record=req.record)
    except SpineRejected as e:
        return _rejected(e)
    out.pop("case", None)
    return out


# ---------------------------------------------------------------- Build 5.0: outreach (the student's CRM)
class ContactIn(BaseModel):
    name: str = ""
    email: str
    kind: str = "OTHER"
    role: str = ""
    university: str = ""
    language: str = ""
    source_url: str = ""
    notes: str = ""


class ResearchIn(BaseModel):
    pages: list[dict] = []          # [{url, text}] pasted by the student …
    urls: list[str] = []            # … or fetched server-side (public university pages only; see fetch_pages)
    programme: dict | None = None


class ConfirmContactsIn(BaseModel):
    emails: list[str]
    corrections: dict[str, dict] = {}


class DraftIn(BaseModel):
    contact_id: str
    question: str
    thread_id: str | None = None
    attachments: list[str] = []
    today: str | None = None
    programme: dict | None = None


class SentIn(BaseModel):
    contact_id: str
    question: str
    subject: str
    body: str
    thread_id: str | None = None
    sent_at: str | None = None
    draft_status: str = "manual"


class ReplyIn(BaseModel):
    thread_id: str
    reply_text: str
    received_at: str | None = None


class ConfirmReplyIn(BaseModel):
    thread_id: str
    reply_class: str | None = None
    summary: str | None = None
    add_referred_contact: bool = False


def _outreach():
    from nansen.services.outreach import OutreachService
    return OutreachService(CASES)


@app.get("/case/{case_id}/outreach")
def outreach_board(case_id: str, request: Request, today: str | None = None):
    """The CRM board: every thread with its clock (NEW / WAITING / DUE / ANSWERED / PARKED), what to do today."""
    _auth(request, case_id)
    out = _outreach().board(case_id, today=_server_today())
    case = CASES.get(case_id)
    return {**out, "contacts": case.outreach.contacts, "proposals": case.outreach.proposals}


@app.get("/case/{case_id}/outreach/questions")
def outreach_questions(case_id: str, request: Request, kind: str = "ADMISSIONS_OFFICE"):
    _auth(request, case_id)
    return _outreach().questions(case_id, kind=kind)


@app.post("/case/{case_id}/outreach/contacts")
def outreach_add_contact(case_id: str, body: ContactIn, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    out = _outreach().add_contact(case_id, actor, body.model_dump())
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/outreach/research")
def outreach_research(case_id: str, body: ResearchIn, request: Request):
    """Model proposes contacts from page text. Pages may be pasted or fetched from public URLs; proposals until confirmed."""
    _auth(request, case_id)
    pages = list(body.pages)
    if body.urls:
        from nansen.agents.outreach_fetch import fetch_pages
        pages += fetch_pages(body.urls)
    out = _outreach().research(case_id, pages, programme=body.programme)
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/outreach/contacts/confirm")
def outreach_confirm_contacts(case_id: str, body: ConfirmContactsIn, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    out = _outreach().confirm_contacts(case_id, actor, body.emails, corrections=body.corrections)
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/outreach/draft")
def outreach_draft(case_id: str, body: DraftIn, request: Request):
    """A draft is a proposal: nothing is written. The student copies it into their own mail client."""
    _auth(request, case_id)
    return _outreach().draft(case_id, body.contact_id, body.question, thread_id=body.thread_id, attachments=body.attachments,
                             today=_server_today(), programme=body.programme)


@app.post("/case/{case_id}/outreach/sent")
def outreach_sent(case_id: str, body: SentIn, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    out = _outreach().mark_sent(case_id, actor, body.contact_id, body.question, body.subject, body.body, thread_id=body.thread_id,
                                sent_at=body.sent_at, draft_status=body.draft_status)
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/outreach/reply")
def outreach_reply(case_id: str, body: ReplyIn, request: Request):
    _auth(request, case_id)
    out = _outreach().log_reply(case_id, body.thread_id, body.reply_text, received_at=body.received_at)
    out.pop("case", None)
    return out


@app.post("/case/{case_id}/outreach/reply/confirm")
def outreach_confirm_reply(case_id: str, body: ConfirmReplyIn, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    out = _outreach().confirm_reply(case_id, actor, body.thread_id, reply_class=body.reply_class, summary=body.summary,
                                    add_referred_contact=body.add_referred_contact)
    out.pop("case", None)
    return out


# ---- Build 6.0: Autopilot — one button ------------------------------------------------------------------
class AutopilotIn(BaseModel):
    """Facts the student hands the car for THIS drive. Anything the planner needs and does not find here or on the
    case becomes a stop card. Keys: consents, certificate, field_of_interest, degree_level, programme_id,
    language_profile, files, translations, amount_provided, finance_type, appointment_date, visa_documents, budget,
    housing_choice, travel, arrived, arrival_date, move_in_date, insurance."""
    inputs: dict[str, Any] = {}
    today: str | None = None
    sign: bool = False          # owner key only: sign the gates met on this drive in-process (else each gate is a stop card)
    max_steps: int = 40


def _autopilot(max_steps: int = 40):
    from nansen.services.autopilot import AutopilotService
    return AutopilotService(CASES, max_steps=max_steps)


@app.post("/case/{case_id}/autopilot")
def autopilot_drive(case_id: str, body: AutopilotIn, request: Request):
    """Drive the case to the next place a human is needed. Every step is a normal service call on the spine (same events,
    same approvals, same rules); the drive itself lands as one `autopilot.drove` ledger row. Gates: with `sign=false`
    (default) a gate mints a PENDING approval and stops — sign it with POST /approve, then drive again. With `sign=true`
    (owner key required) the gates met on this drive are signed by the key's identity as they are reached."""
    actor = _auth(request, case_id, owner_only=bool(body.sign))
    approver = (lambda ap: actor) if body.sign else None
    try:
        return _autopilot(max(1, min(body.max_steps, 60))).drive(case_id, body.inputs, approver=approver, today=_server_today())
    except SpineRejected as e:
        return _rejected(e)


@app.post("/case/{case_id}/autopilot/preview")
def autopilot_preview(case_id: str, body: AutopilotIn, request: Request):
    """What would the car do next? Pure read: nothing is written, no approval is minted."""
    _auth(request, case_id)
    return _autopilot().preview(case_id, body.inputs, today=_server_today())


@app.get("/case/{case_id}/approvals")
def approvals(case_id: str, request: Request):
    _auth(request, case_id)
    try:
        return {"approvals": [a.model_dump() for a in CASES.get(case_id).approvals]}
    except SpineRejected as e:
        return _rejected(e)


@app.post("/case/{case_id}/delegates")
def grant_delegate(case_id: str, req: DelegateRequest, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    did = (req.delegate_id or "").strip()
    if not did or ":" in did:
        raise HTTPException(400, "delegate_id must be a non-empty string without ':'")
    try:
        case = CASES.get(case_id)
    except SpineRejected as e:
        return _rejected(e)
    used = {g.get("delegate_id") for g in (case.grants or []) if isinstance(g, dict)}
    if did in used:
        raise HTTPException(409, "delegate id already used "
                                 "(ids are never recycled, even revoked ones)")
    entry = {"delegate_id": did,
             "granted_at": datetime.now(timezone.utc).isoformat(),
             "granted_by": actor, "revoked": False}
    try:
        out = CASES.apply({"case_id": case_id, "actor": actor, "event": "delegate.granted",
                           "patch": {"grants": [*(case.grants or []), entry]},
                           "expected_version": case.version})
    except SpineRejected as e:
        return _rejected(e)
    key = _mint(case_id, "delegate", f"delegate:{did}")
    return {"delegate_id": did, "delegate_key": key, "version": out.case.version}


@app.post("/case/{case_id}/delegates/{delegate_id}/revoke")
def revoke_delegate(case_id: str, delegate_id: str, request: Request):
    actor = _auth(request, case_id, owner_only=True)
    try:
        case = CASES.get(case_id)
    except SpineRejected as e:
        return _rejected(e)
    grants = [dict(g, revoked=True) if isinstance(g, dict)
              and g.get("delegate_id") == delegate_id else g
              for g in (case.grants or [])]
    if grants == (case.grants or []):
        raise HTTPException(404, "unknown delegate")
    try:
        out = CASES.apply({"case_id": case_id, "actor": actor, "event": "delegate.revoked",
                           "patch": {"grants": grants},
                           "expected_version": case.version})
    except SpineRejected as e:
        return _rejected(e)
    for k, ident in list(KEYS.items()):  # burn the delegate's keys
        if ident["case_id"] == case_id and ident["actor"] == f"delegate:{delegate_id}":
            del KEYS[k]
    return {"revoked": delegate_id, "version": out.case.version}


@app.post("/cases/demo")
def demo_saga():
    """Run the full saga through the services, then GET /spine/{case_id}."""
    _require_dev()
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from demo.demo_spine import run_saga
    try:
        out = run_saga(cases=CASES, verbose=False)
    except SpineRejected as e:
        return _rejected(e)
    out["owner_key"] = _mint(out["case_id"], "owner", _owner_of(out["case_id"]))
    return out


@app.post("/demo")
def demo():
    _require_dev()
    return demo_saga()


class MonitorIn(BaseModel):
    """An ops sweep across cases. `extra` may carry facts the sweep should see
    (e.g. `{case_id: {"deadline_missed": "application"}}`); it never writes."""
    case_ids: list[str] = []
    agents_health: list[dict] = []
    extra: dict[str, dict] = {}
    today: str | None = None


class EscalateIn(BaseModel):
    issue: str
    severity: str = "P2"
    history: list = []
    alert: dict[str, Any] = {}


@app.post("/ops/monitor")
def ops_monitor(body: MonitorIn, request: Request):
    """Admin sweep: run MonitoringAgent over the given cases (clock alerts become
    tickets, anomalies become proposals). Nothing is mutated outside the spine."""
    _admin(request)
    from nansen.services.platform import PlatformService
    today = _server_today()
    try:
        return PlatformService(CASES).check_monitoring(
            body.case_ids, body.agents_health, today=today, extra=body.extra)
    except SpineRejected as e:
        return _rejected(e)


@app.post("/case/{case_id}/escalate")
def escalate_case(case_id: str, body: EscalateIn, request: Request):
    """Admin: open a real ticket on a case (EscalationAgent drafts the body).
    Human-only scopes are still refused by the spine; an ops clerk cannot route
    money/submission around it."""
    _admin(request)
    from nansen.services.platform import PlatformService
    try:
        out = PlatformService(CASES).open_ticket(
            case_id, body.issue, body.severity, history=body.history, alert=body.alert)
    except SpineRejected as e:
        return _rejected(e)
    out.pop("case", None)
    return out


@app.get("/audit/consistency")
def consistency(request: Request):
    _admin(request)
    return CASES.consistency_scan()


@app.get("/events")
def bus_events(request: Request, name: str | None = None):
    _admin(request)
    return {"count": len(BUS.events(name)),
            "events": [e.model_dump() for e in BUS.events(name)][-100:]}


# ---------------- Build 6.1: the UI's contract ----------------
UI_DIR = os.path.join(os.path.dirname(__file__), "..", "ui")
LANDING_HTML = os.path.join(os.path.dirname(__file__), "..", "..", "landing", "index.html")
LANDING_V3 = os.path.join(os.path.dirname(__file__), "..", "ui", "landing_v3.html")


@app.get("/landing", response_class=HTMLResponse, include_in_schema=False)
async def landing_mockup():
    """Build-6.2 landing mockup (docs/landing/BRIEF_v2.md). Regenerate with landing/build.py."""
    with open(LANDING_HTML, encoding="utf-8") as fh:
        return HTMLResponse(fh.read())
_UI_ASSETS = {"app.js": "application/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8"}


def _read_ui(name: str) -> str:
    with open(os.path.join(UI_DIR, name), encoding="utf-8") as fh:
        return fh.read()


@app.get("/app", response_class=HTMLResponse)
def ui_index():
    """The student UI (Build 6.1): one static page, no build step, talks to this JSON API with the bearer key."""
    return _read_ui("index.html")


@app.get("/app/{rest:path}")
def ui_asset(rest: str):
    """The app shell at every /app/* path the landing links to (home, vault, outreach,
    settings/privacy, …). Known assets are served; other dotted names 404; everything else
    gets the shell and the client router picks the view."""
    if rest in _UI_ASSETS:
        return Response(_read_ui(rest), media_type=_UI_ASSETS[rest])
    if "." in rest:
        raise HTTPException(404, "unknown asset")
    return HTMLResponse(_read_ui("index.html"))


@app.get("/case/{case_id}/privacy/export")
def privacy_export(case_id: str, request: Request):
    """DSAR export, owner only: the whole case as JSON, fulfilled by reading the only place data lives."""
    _auth(request, case_id, owner_only=True)
    from nansen.services.platform import PlatformService
    return PlatformService(CASES).export_data(case_id)


@app.post("/case/{case_id}/privacy/erase")
def privacy_erase(case_id: str, request: Request):
    """Right to erasure, owner only: redacts name/e-mail/birthdate and revokes consents; the event stays on the ledger."""
    actor = _auth(request, case_id, owner_only=True)
    from nansen.services.platform import PlatformService
    return PlatformService(CASES).erase_data(case_id, actor=actor)


@app.get("/me")
def me(request: Request):
    """Who does this key make me? The UI uses it to show/hide the Sign button (owner only) and the Ops view (admin)."""
    token = _bearer(request)
    if token == ADMIN_KEY:
        return {"actor": "admin", "role": "admin", "case_id": None}
    ident = KEYS.get(token)
    if ident is None:
        raise HTTPException(401, "unknown key")
    return {"actor": ident["actor"], "role": ident["role"], "case_id": ident["case_id"]}


@app.get("/case/{case_id}/ui")
def ui_bundle(case_id: str, request: Request, today: str | None = None):
    """Everything the UI needs in one read: the case, the journey view, the autopilot preview (what the car would do
    next — pure read, nothing minted) and who you are. Nothing here writes to the spine."""
    actor = _auth(request, case_id)
    from nansen.services.application import ApplicationService
    try:
        case = CASES.get(case_id)
    except SpineRejected as e:
        return _rejected(e)
    today = _server_today()
    view = ApplicationService(CASES).tracking(case_id, "", today=today, record=False).get("view", {})
    preview = _autopilot().preview(case_id, {}, today=today)
    role = "admin" if actor == "admin" else KEYS.get(_bearer(request), {}).get("role", "")
    return {"case": case.model_dump(), "view": view, "preview": preview, "today": today,
            "me": {"actor": actor, "role": role, "case_id": case_id}}


class WorldIn(BaseModel):
    """The world answered. `event` ∈ WorldService.EVENTS (uniassist.decided, admission.decided, vpd.issued, visa.decided,
    permit.issued, firstday.reached, study.activated); `payload` carries the decision the letter/portal shows."""
    event: str
    payload: dict[str, Any] = {}


@app.post("/case/{case_id}/world")
def world_report(case_id: str, body: WorldIn, request: Request):
    """Record what a third party decided (uni-assist, the university, the mission, the Ausländerbehörde). Runs the same
    service method a portal webhook would, then writes a `world.reported` ledger row naming the reporter — a reported
    decision is a claim by the reporter, never an observation by Nansen. Any case key may report; the spine's rules
    still apply (a refusal lands as a refusal, nothing is skipped)."""
    actor = _auth(request, case_id)
    from nansen.services.world import WorldService
    try:
        out = WorldService(CASES).record(case_id, body.event, body.payload, reported_by=actor)
    except SpineRejected as e:
        return _rejected(e)
    if not out.get("ok") and out.get("error", "").startswith(("unknown world event", body.event + " needs")):
        raise HTTPException(400, out["error"])
    return out


class FilesIn(BaseModel):
    files: list[dict[str, Any]]   # [{type, language, certified, content}] — dicts in the beta (F-22: bytes come with encrypted uploads)


class ConfirmReadingIn(BaseModel):
    accept: dict[str, Any] | None = None   # subset of the proposed keys, optionally corrected; None = accept all


class ReplaceIn(BaseModel):
    file: dict[str, Any]


@app.post("/case/{case_id}/documents")
def documents_ingest(case_id: str, body: FilesIn, request: Request):
    """Vault intake outside the autopilot loop (extra files, replacements). Same harnessed intake, same checklist."""
    _auth(request, case_id)
    from nansen.services.documents import DocumentService
    try:
        out = DocumentService(CASES).ingest(case_id, body.files)
    except SpineRejected as e:
        return _rejected(e)
    case = out.pop("case", None)
    return {**out, "status": case.status if case is not None else CASES.get(case_id).status}


@app.post("/case/{case_id}/documents/{document_id}/confirm")
def documents_confirm(case_id: str, document_id: str, body: ConfirmReadingIn, request: Request):
    """The owner confirms (or corrects) what the AI read on a document. R-AI-ADVISORY: only the owning student may;
    a delegate's attempt is rejected by the spine, not merely hidden by the UI."""
    actor = _auth(request, case_id)
    from nansen.services.documents import DocumentService
    try:
        out = DocumentService(CASES).confirm_reading(case_id, document_id, actor, accept=body.accept)
    except SpineRejected as e:
        return _rejected(e)
    out.pop("case", None)
    if not out.get("ok") and out.get("rejected"):
        return JSONResponse(status_code=409, content={"rejected": out["rejected"], "message": out.get("error", ""), "details": out.get("details", {})})
    return out


@app.post("/case/{case_id}/documents/{document_id}/replace")
def documents_replace(case_id: str, document_id: str, body: ReplaceIn, request: Request):
    """Re-upload a HELD document; the old one is superseded, never deleted."""
    actor = _auth(request, case_id)
    from nansen.services.documents import DocumentService
    try:
        out = DocumentService(CASES).resolve_hold(case_id, document_id, actor, body.file)
    except SpineRejected as e:
        return _rejected(e)
    out.pop("case", None)
    return out


_LANDING_BRIDGE = r"""
<script>
/* Build 6.3 bridge: the landing's own router owns /app/* in-page, but the real app lives in
   the server-rendered shell. Any client-side navigation to /app/* becomes a full page load. */
(function () {
  var hijack = function (orig) {
    return function (state, title, url) {
      var m = String(url || "").match(/^#?\/?#?(\/app(?:\/[^?#]*)?)/);
      if (m) { window.location.assign(m[1]); return; }   /* the real app is server-rendered */
      return orig.apply(this, arguments);
    };
  };
  window.history.pushState = hijack(window.history.pushState);
  window.history.replaceState = hijack(window.history.replaceState);
})();
</script>
"""


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def landing():
    """The landing page (v3 design). The API overview for devs lives at /dashboard."""
    with open(LANDING_V3, encoding="utf-8") as fh:
        html = fh.read()
    return HTMLResponse(html.replace("</body>", _LANDING_BRIDGE + "</body>"))


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    return """<!doctype html><html><head><meta charset=utf-8><title>Nansen — One Spine</title>
<style>body{font-family:system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
code{background:#f2f2f2;padding:1px 6px;border-radius:4px}table{border-collapse:collapse;width:100%}
td,th{border:1px solid #ddd;padding:6px 8px;font-size:13px;text-align:left}th{background:#f4f4f4}
.flow{background:#f8f8ff;border:1px solid #ccd;padding:10px 14px;border-radius:8px}</style></head>
<body><h1>🧭 Nansen — One Spine, Five Services</h1>
<p class=flow><b>propose</b> (services, storeless) → <b>validate</b> (schema · actor ·
lifecycle · invariants · ledger) → <b>approve</b> (owner only, version-bound) →
<b>execute</b> (services only). Nothing else writes, and no one else signs.</p>
<p>Auth: <code>POST /cases</code> mints an owner key — send it as
<code>Authorization: Bearer &lt;key&gt;</code>. Client actor names are ignored; the
server stamps your identity and the spine re-validates it. Delegates via
<code>POST /case/{id}/delegates</code> (owner only; ids never recycled).
Click through it: <a href="/app"><b>/app</b></a> (Build 6.1 student UI). Try it: <code>POST /cases/demo</code> then <code>GET /spine/{case_id}</code> — or one button:
<code>POST /cases</code> then <code>POST /case/{case_id}/autopilot</code> and follow the stop cards.</p>
<table><tr><th>Service</th><th>Proposes</th></tr>
<tr><td>eligibility</td><td>qualification · programmes (catalogue JSON/CSV/XLSX via /catalogue) · language · route (gated confirm)</td></tr>
<tr><td>documents</td><td>vault · QC · translations · preflight · VPD</td></tr>
<tr><td>application</td><td>deadline cascade · payments (gated) · submissions (gated) · decisions</td></tr>
<tr><td>postadmission</td><td>finance · consular routing · visa (gated) · insurance/M10 · housing · travel</td></tr>
<tr><td>enrolment</td><td>Anmeldung · residence permit · matriculation (gated) · courses · orientation</td></tr>
<tr><td>platform</td><td>monitoring · escalation tickets · consent/export/erasure</td></tr></table>
<p>Guards on every write: R-COVER (commitments carry owner-signed cover) ·
R-LEDGER (append-only history, approvals spoken only by the spine) ·
R-ACTOR (classified actors, owner-only approval, svc-only execution).
Audit (admin): <code>GET /audit/consistency</code>.</p></body></html>"""
