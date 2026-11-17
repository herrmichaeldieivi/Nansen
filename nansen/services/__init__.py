"""Domain services — the ~5 proposing services sitting on ONE spine.

Services read the ApplicationCase, run agent compute STORAGELESS (advisors,
not authorities), and propose typed mutations. Only CaseStore.apply() can
change case state. No service owns state; disagreement is impossible by
construction, because there is exactly one thing to read.
"""
from __future__ import annotations

from typing import Any, Callable

from ..agents import REGISTRY
from ..core.base import AgentContext
from ..core.case import CaseMutation, MutationKind
from ..core.case_store import CaseStore, SpineRejected

Approver = Callable[[Any], str | None]  # Approval -> approver name, or None to decline


class ServiceBase:
    name = "base"

    def __init__(self, cases: CaseStore, bus: Any = None):
        self.cases = cases
        self.bus = bus

    # -- agent compute: always storeless, always advisory ----------------
    narrate: bool = True   # process-wide kill switch for the 4.12 narrator voice (NANSEN_NARRATE=0)

    def _run(self, agent_name: str, case_id: str, payload: dict) -> Any:
        case = self.cases.get(case_id)
        # 4.12: every agent learns the case's lifecycle state (so a voice can be checked against it)
        # and whether narration is wanted. Agents that do not narrate ignore both keys.
        import os
        extra = {}
        if "state" not in payload:
            extra["state"] = case.status
        if "narrate" not in payload:
            extra["narrate"] = self.narrate and os.environ.get("NANSEN_NARRATE", "1") not in ("0", "false", "no", "off")
        from ..core.dispatch import Dispatcher
        ctx = AgentContext(application_id=case_id, user_id=case.student.student_id,
                           payload={**payload, **extra})
        ctx.dispatcher = Dispatcher(REGISTRY, ctx, agent_name)   # 5.1: agents may ask each other, leashed
        ctx.depth = 0
        return REGISTRY[agent_name](event_bus=self.bus, store=None).run(ctx)

    # -- propose a mutation through the single write path ---------------
    def _apply(self, case_id: str, event: str, patch: dict | None = None,
               transient: dict | None = None, kind: MutationKind = MutationKind.PATCH,
               op: str = "", approval_id: str = "", basis: dict | None = None,
               key: str = ""):
        case = self.cases.get(case_id)
        basis = dict(basis or {})
        # 4.12: a narrated receipt carries its voice provenance into the ledger basis — never the text.
        calls = (transient or {}).get("calls") if isinstance(transient, dict) else None
        if isinstance(calls, dict) and calls.get("trace") and "calls" not in basis:
            basis["calls"] = {"graph_version": calls.get("graph_version"), "n": calls.get("calls"), "refused": calls.get("refused"),
                              "max_depth": calls.get("max_depth"), "needs_human": calls.get("needs_human"),
                              "tree": [{k: e.get(k) for k in ("caller", "callee", "depth", "status", "refused", "reader", "confidence")} for e in calls["trace"]]}
        n = (transient or {}).get("narration") if isinstance(transient, dict) else None
        if isinstance(n, dict) and n.get("advisory") and "narration" not in basis:
            basis["narration"] = {"mode": n.get("mode"), "receipt_id": n.get("receipt_id"), "reader": n.get("reader", "none"),
                                  "confidence": n.get("confidence", 0.0), "needs_human": n.get("needs_human", False),
                                  "explanation_status": n.get("explanation_status", "none"), "cited": n.get("explanation_cites", []),
                                  "uncited": n.get("uncited", []), "prompt_version": n.get("prompt_version", "")}
        return self.cases.apply(CaseMutation(
            case_id=case_id, actor=f"svc:{self.name}", kind=kind, op=op, event=event,
            patch=patch or {}, transient=transient or {}, approval_id=approval_id,
            expected_version=case.version, idempotency_key=key, basis=basis))

    # -- gated ops: propose -> approve -> execute ------------------------
    def _gated(self, case_id: str, scope: str, op: str, summary: str,
               bound: dict, approver: Approver, execute) -> dict:
        """Propose → approve → execute. 6.0: two-phase safe. An approval the owner ALREADY signed for exactly
        these facts (same op, same facts hash under the same policy versions, same summary words) is honoured
        without a second signature — the spine still re-checks drift at execution. A PENDING one for the same
        facts is re-offered instead of minting a duplicate. This is what lets an API client approve a stop card
        and press "continue" later."""
        from ..core.case import ApprovalStatus, approval_hash
        from ..core.policy import SCOPE_POLICIES, policy_versions
        case = self.cases.get(case_id)
        bound_policy = {k: policy_versions().get(k, "?") for k in SCOPE_POLICIES.get(scope, [])}
        h = approval_hash(dict(bound), bound_policy)
        same = [a for a in case.approvals if a.op == op and a.scope == scope and a.facts_hash == h and a.summary == summary]
        signed = next((a for a in same if a.status == ApprovalStatus.APPROVED), None)
        if signed is not None:
            return execute(signed.approval_id)  # SpineRejected propagates: the spine said no
        ap = next((a for a in same if a.status == ApprovalStatus.PENDING), None) \
            or self.cases.request_approval(case_id, scope, op, summary, bound, f"svc:{self.name}")
        who = approver(ap)
        if not who:
            return {"ok": False, "error": "declined by approver",
                    "approval_id": ap.approval_id, "case": self.cases.get(case_id)}
        try:
            self.cases.approve(case_id, ap.approval_id, by=who)
        except SpineRejected as e:
            return {"ok": False, "error": f"approval failed: {e}",
                    "approval_id": ap.approval_id, "delta": e.details.get("delta"),
                    "case": self.cases.get(case_id)}
        return execute(ap.approval_id)  # SpineRejected propagates: the spine said no

    # -- Build 4.10: the owner confirms (or corrects) an AI form reading ----
    _FORM_SECTIONS = {"lease": ("housing", "lease_reading", "lease"),
                      "anmeldung": ("residence", "anmeldung_reading", "anmeldung"),
                      "permit": ("residence", "permit_reading", "permit"),
                      "insurance": ("insurance", "reading", None)}   # None: fields land on the section itself

    def confirm_form_reading(self, case_id: str, kind: str, actor: str, accept: dict | None = None) -> dict:
        """The owning student confirms what the AI read off a lease / Meldebescheinigung / permit.
        `accept` = subset of proposed field keys, optionally corrected. Only then do the values
        land on the record next to the reading. R-AI-ADVISORY enforces this in the spine; this
        method is convenience, not authority."""
        from datetime import datetime, timezone
        from ..core.case import CaseMutation, MutationKind
        from ..core.case_store import SpineRejected
        if kind not in self._FORM_SECTIONS:
            return {"ok": False, "error": f"unknown form kind '{kind}'"}
        section, rd_key, rec_key = self._FORM_SECTIONS[kind]
        case = self.cases.get(case_id)
        sec = getattr(case, section)
        rd = dict(getattr(sec, rd_key, None) or {})
        if not rd.get("proposed"):
            return {"ok": False, "error": "nothing to confirm: no AI reading on file", "case": case}
        if rd.get("confirmed"):
            return {"ok": False, "error": "reading already confirmed (write-once)", "case": case}
        proposed: dict = {}
        for p in rd["proposed"]:
            proposed.update({k: v for k, v in (p.get("fields") or {}).items() if v not in (None, "", [], {})})
        take = dict(accept) if accept is not None else dict(proposed)
        corrections = {k: v for k, v in take.items() if k in proposed and proposed[k] != v}
        rd.update({"confirmed": True, "confirmed_by": actor, "confirmed_at": datetime.now(timezone.utc).isoformat(),
                   "accepted": take, "corrections": corrections})
        if rec_key is None:
            patch = {f"{section}.{rd_key}": rd, **{f"{section}.{k}": v for k, v in take.items() if k != rd_key}}
        else:
            rec = dict(getattr(sec, rec_key, None) or {})
            rec.update(take)
            patch = {f"{section}.{rd_key}": rd, f"{section}.{rec_key}": rec}
        try:
            # WS1: the owner is the actor because R-AI-ADVISORY requires a
            # confirmation to be the owner's own act. R-WRITE-POLICY permits
            # exactly the reading block plus the fields the AI proposed, so this
            # does not reopen the attested paths to a raw owner PATCH.
            out = self.cases.apply(CaseMutation(
                case_id=case_id, actor=actor, kind=MutationKind.PATCH, event=f"{kind}.reading_confirmed",
                patch=patch, expected_version=case.version,
                basis={"kind": kind, "accepted": sorted(take), "corrected": sorted(corrections), "reader": rd.get("reader", ""),
                       "prompt_version": rd.get("prompt_version", "")}))
        except SpineRejected as e:
            return {"ok": False, "error": str(e), "rejected": e.kind, "details": e.details, "case": case}
        return {"ok": True, "case": out.case, "accepted": take, "corrections": corrections}

    @staticmethod
    def _supersede(old_rd: dict | None, new_rd: dict) -> dict:
        """A re-read after the owner confirmed: the new reading is unconfirmed and carries the confirmed
        one verbatim (history in the case, not just the ledger). R-AI-ADVISORY accepts exactly this."""
        old_rd = dict(old_rd or {})
        if old_rd.get("confirmed"):
            return {**new_rd, "supersedes": old_rd}
        return new_rd

    @staticmethod
    def _form_basis(res_data: dict, engine: str) -> dict:
        rd = res_data.get("reading") or {}
        return {"engine": engine, "rules_version": res_data.get("rules_version", ""), "reader": rd.get("reader", "none"),
                "confidence": rd.get("confidence", 0.0), "needs_human": rd.get("needs_human", False),
                "ai_blocking": [b.get("code") for b in rd.get("ai_blocking", [])], "blocking": res_data.get("blocking", []),
                "explanation_status": rd.get("explanation_status", "none"), "cited": rd.get("explanation_cites", []),
                "prompt_version": rd.get("prompt_version", "")}

    @staticmethod
    def _err(case_id: str, res: Any, extra: dict | None = None) -> dict:
        d = {"ok": False, "error": res.summary, "status": res.status.value,
             "data": res.data}
        if extra:
            d.update(extra)
        return d


def auto_approver(owner_actor: str, tag: str = "demo-human") -> Approver:
    """Stand-in for a real human in demos. The owner approves their own case;
    production wires a UI + signature. owner_actor must be student:{owner_id}."""

    def _approve(ap: Any) -> str | None:
        print(f"    [human:{tag}] APPROVED {ap.scope}/{ap.op} ({ap.approval_id}): {ap.summary}")
        print(f"               bound to {ap.facts_hash} @ {ap.bound_policy}")
        return owner_actor

    return _approve


__all__ = ["ServiceBase", "Approver", "auto_approver", "CaseStore", "SpineRejected"]
