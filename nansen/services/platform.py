"""Platform service: monitoring, escalation, privacy — all against the spine."""
from __future__ import annotations

from ..core.case import CaseMutation, MutationKind
from . import ServiceBase


class PlatformService(ServiceBase):
    name = "platform"

    def snapshot(self, case_id: str, today: str | None = None) -> dict:
        """What the watcher may see about one case: state, time in state, event trail (names + dates,
        no payloads), open deadlines, pending approvals and prepared payments with ages. No documents,
        no names, no ledger bodies."""
        from ..core.case import ApprovalStatus
        c = self.cases.get(case_id)
        entered = next((e.ts for e in reversed(c.events) if f"→ {c.status})" in e.summary and not e.summary.endswith(f"({c.status} → {c.status})")), c.created_at)
        trail = [{"event": e.event, "ts": e.ts, "to": e.summary.rsplit("→ ", 1)[-1].rstrip(")") if "→" in e.summary else ""} for e in c.events[-12:]]
        return {"application_id": case_id, "status": c.status, "since": entered,
                "trail": trail,
                "deadlines_open": [d for d in c.deadlines if isinstance(d, dict) and not d.get("completed")][:8],
                "approvals_pending": [{"approval_id": a.approval_id, "scope": a.scope, "requested_at": a.requested_at}
                                      for a in c.approvals if a.status == ApprovalStatus.PENDING],
                "payments_prepared": [{"purpose": p.purpose,
                                       "prepared_at": p.prepared_at.isoformat() if p.prepared_at else ""}
                                      for p in c.payments.prepared
                                      if p.status == "PREPARED"
                                      and not any(x.purpose == p.purpose for x in c.payments.executed)],
                "deadline_missed": next((d.get("type") for d in c.deadlines if isinstance(d, dict) and not d.get("completed")
                                         and today and str(d.get("due_date", "9999")) < today[:10]), None) if today else None,
                "tickets_open": len([t for t in c.tickets if isinstance(t, dict) and t.get("status", "OPEN") == "OPEN"])}

    def check_monitoring(self, case_ids: list[str], agents_health: list | None = None,
                         today: str | None = None, extra: dict | None = None) -> dict:
        """The sweep. Clocks raise alerts → tickets (as before). The harnessed watcher adds
        ANOMALIES (patterns) — recorded on the case as proposals (`monitoring.anomaly`), never
        auto-ticketed; a human triages them with `escalate_anomaly()`. Money / submission scopes are
        never opened from an anomaly at all."""
        snapshot = []
        for cid in case_ids:
            try:
                snapshot.append({**self.snapshot(cid, today), **((extra or {}).get(cid) or {})})
            except Exception:
                continue
        res = self._run("MonitoringAgent", case_ids[0] if case_ids else "none",
                         {"agents_health": agents_health or [], "cases": snapshot, "today": today})
        tickets = []
        opened = set()
        for a in res.data.get("alerts_structured", []):
            cid = a.get("case_id")
            if not cid or cid not in case_ids or (a["code"], cid) in opened:
                continue
            opened.add((a["code"], cid))
            t = self.open_ticket(cid, a["text"], a.get("severity", "P2"),
                                 alert={"code": a["code"], "clock": a.get("clock", ""), "days_in_state": a.get("days"),
                                        "scope": a.get("scope", "case"), "origin": "clock", "today": today})
            tickets.append(t.get("ticket", {}).get("ticket_id"))
        rd = res.data.get("reading") or {}
        by_case: dict[str, list] = {}
        for an in res.data.get("anomalies", []):
            by_case.setdefault(an["case_id"], []).append(an)
        for cid, ans in by_case.items():
            if cid not in case_ids:
                continue
            case = self.cases.get(cid)
            self._apply(cid, "monitoring.anomaly",
                        {"tickets": [*case.tickets, *[{"issue": f"anomaly proposal: {an['code']} — {an['message']}", "severity": an["proposed_priority"],
                                                        "status": "PROPOSED", "origin": "ai-anomaly", "code": an["code"], "confidence": an["confidence"],
                                                        "confirmed": False} for an in ans]]},
                        basis={"engine": "sla-clocks", "sla_profile": res.data.get("sla_profile_version", ""), "reader": rd.get("reader", "none"),
                               "confidence": rd.get("confidence", 0.0), "needs_human": rd.get("needs_human", False),
                               "anomalies": [an["code"] for an in ans], "prompt_version": (rd.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "alerts": res.data.get("alerts", []), "alerts_structured": res.data.get("alerts_structured", []),
                "anomalies": res.data.get("anomalies", []), "digest": res.data.get("digest", ""),
                "digest_status": res.data.get("digest_status", "none"),
                "dashboard": res.data.get("dashboard", {}), "tickets": tickets, "reading": rd}

    def escalate_anomaly(self, case_id: str, index: int, by: str, severity: str | None = None) -> dict:
        """A human turns an AI anomaly proposal into a real ticket (or not). Money / submission
        scopes still cannot be opened this way — those tickets come from the clocks or a human directly."""
        case = self.cases.get(case_id)
        props = [t for t in case.tickets if isinstance(t, dict) and t.get("origin") == "ai-anomaly" and t.get("status") == "PROPOSED"]
        if index < 0 or index >= len(props):
            return {"ok": False, "error": f"no anomaly proposal #{index}"}
        prop = props[index]
        return self.open_ticket(case_id, prop["issue"].replace("anomaly proposal: ", "", 1), severity or prop.get("severity", "P3"),
                                alert={"code": prop.get("code", "ANOMALY_OTHER"), "origin": f"ai-anomaly confirmed by {by}", "scope": "case"})

    def explain_transition(self, case_id: str, event: str, payload: dict | None = None,
                           today: str | None = None, record: bool = True) -> dict:
        """What would `event` do to this case right now? — a DRY RUN through the state machine,
        narrated by the harnessed CaseManagerAgent. Nothing is applied: the case is passed as a
        snapshot (`state` + facts) and the agent's outcome (moved / held / paused / observed) is
        returned with the explanation. The only write is a `case.explained` ledger entry."""
        from ..core.case_store import case_facts
        case = self.cases.get(case_id)
        res = self._run("CaseManagerAgent", case_id,
                         {"event": event, "case": {"state": case.status, "facts": case_facts(case)},
                          **(payload or {}), "explain": True, "today": today})
        rd = res.data.get("reading") or {}
        if record:
            self._apply(case_id, "case.explained", {}, basis={
                "engine": "lifecycle-table", "state": case.status, "event": event,
                "outcome": res.data.get("outcome", ""), "would_move_to": res.data.get("state", ""),
                "lifecycle_version": res.data.get("lifecycle_version", ""),
                "reader": rd.get("reader", "none"), "confidence": rd.get("confidence", 0.0),
                "needs_human": rd.get("needs_human", False),
                "explanation_status": res.data.get("explanation_status", "none"),
                "cited": res.data.get("explanation_cites", []),
                "floor": [f.get("code") for f in rd.get("findings", [])],
                "prompt_version": (rd.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "dry_run": True, "outcome": res.data.get("outcome", ""),
                "would_move_to": res.data.get("state", ""), "missing": res.data.get("missing", []),
                "next_actions": res.data.get("next_actions", []), "summary": res.summary,
                "explanation": res.data.get("explanation", ""),
                "explanation_status": res.data.get("explanation_status", "none"),
                "reading": rd, "case": self.cases.get(case_id)}

    def open_ticket(self, case_id: str, issue: str, severity: str = "P2",
                    history: list | None = None, alert: dict | None = None) -> dict:
        """Open a ticket. `alert` (code, clock, scope, origin, days_in_state, today) lets the harnessed
        EscalationAgent draft the body from the case state; the floor ticket is what gets recorded.
        An AI-origin alert may not open a money / submission-scoped ticket."""
        from ..core.policy import get_sla_profile
        alert = dict(alert or {})
        prof = get_sla_profile()
        scope = alert.get("scope") or prof.get("scopes", {}).get(str(alert.get("code", "")).upper(), "case")
        if str(alert.get("origin", "clock")).startswith("ai") and scope in set(prof.get("human_only_scopes", [])):
            return {"ok": False, "error": f"scope '{scope}' is human-only; an AI anomaly cannot open it", "case": self.cases.get(case_id)}
        case = self.cases.get(case_id)
        res = self._run("EscalationAgent", case_id,
                         {"issue": issue, "severity": severity, "history": history or [], "state": case.status, **alert, "scope": scope})
        rec = {k: v for k, v in res.data.items() if k != "reading"}
        out = self._apply(case_id, "escalation.opened",
                           {"tickets": [*case.tickets, rec]}, transient=res.data,
                           basis={"engine": "sla-clocks", "code": alert.get("code", ""), "clock": alert.get("clock", ""), "scope": scope,
                                  "origin": alert.get("origin", "clock"), "severity": severity,
                                  "reader": res.data.get("reading", {}).get("reader", "none"),
                                  "confidence": res.data.get("reading", {}).get("confidence", 0.0),
                                  "draft_status": res.data.get("draft_status", "none"), "proposed_severity": res.data.get("proposed_severity", ""),
                                  "cited": res.data.get("draft_cites", []),
                                  "prompt_version": (res.data.get("reading", {}).get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "ticket": rec}

    def grant_consent(self, case_id: str, consents: dict) -> dict:
        res = self._run("PrivacyGDPRAgent", case_id,
                         {"action": "grant", "consents": consents})
        out = self._apply(case_id, "privacy.consent_updated",
                           {"consents": res.data["consent"]}, transient=res.data)
        return {"ok": True, "case": out.case}

    def export_data(self, case_id: str) -> dict:
        """DSAR export fulfilled by reading the case — the only place data lives."""
        case = self.cases.get(case_id)
        blob = case.model_dump(exclude={"idempotency_keys"})
        return {"ok": True, "records": len(blob), "dsar": blob}

    def erase_data(self, case_id: str, actor: str = "human:student") -> dict:
        """Erasure = redaction mutation on the spine (logged, versioned)."""
        case = self.cases.get(case_id)
        self.cases.apply(CaseMutation(
            case_id=case_id, actor=actor, kind=MutationKind.PATCH, event="privacy.erased",
            patch={"student.full_name": "[erased]", "student.email": "[erased]",
                   "student.birthdate": "[erased]", "consents": {}},
            expected_version=case.version))
        return {"ok": True, "case": self.cases.get(case_id)}
