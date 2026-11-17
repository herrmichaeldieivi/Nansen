"""OutreachService — the student's CRM on the spine (Build 5.0).

Everything here is ledger-only (`outreach.*` events never move the lifecycle), owner-driven, and split the
same way as every other chair: the robot keeps the book and the clock, the model drafts / classifies /
proposes, the student confirms and *sends with their own mail client*. There is no SMTP code anywhere.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from ..core.case import CaseMutation, MutationKind
from ..core.case_store import SpineRejected
from . import ServiceBase


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class OutreachService(ServiceBase):
    name = "outreach"

    # ---------------------------------------------------------------- helpers
    def _payload(self, case, **extra) -> dict:
        prog = case.programmes.selected or {}
        profile = {"full_name": case.student.full_name, "nationality": case.student.nationality, "education_country": case.student.education_country,
                   "hzb_category": case.qualification.hzb_category, "gpa_percent": case.student.gpa_percent,
                   "language_status": case.language.status, "certificates": [c.get("type") for c in (case.documents.items or []) if isinstance(c, dict) and c.get("type")][:8]}
        return {"contacts": list(case.outreach.contacts), "threads": list(case.outreach.threads), "programme": extra.pop("programme", None) or prog,
                "profile": profile, **extra}

    def _owner_patch(self, case_id: str, actor: str, event: str, patch: dict, basis: dict | None = None) -> dict:
        """Confirmations are written by the OWNER (student:{id}) — R-ACTOR wants the human on the line, not a service."""
        case = self.cases.get(case_id)
        try:
            out = self.cases.apply(CaseMutation(case_id=case_id, actor=actor, kind=MutationKind.PATCH, event=event, patch=patch,
                                                expected_version=case.version, basis=basis or {}))
        except SpineRejected as e:
            return {"ok": False, "error": e.message, "rejected": e.kind, "details": e.details, "case": case}
        return {"ok": True, "case": out.case}

    # ---------------------------------------------------------------- board (free, read-only + one ledger line)
    def board(self, case_id: str, today: str | None = None, record: bool = False) -> dict:
        case = self.cases.get(case_id)
        res = self._run("OutreachAgent", case_id, {"action": "board", "today": today, **self._payload(case)})
        if record:
            self._apply(case_id, "outreach.reviewed", {"outreach.rules_version": res.data["rules_version"]}, transient=res.data,
                        basis={"engine": "outreach-rules", "rules_version": res.data["rules_version"], "due": len(res.data["due"]), "parked": len(res.data["parked"])})
        return {"ok": True, **{k: res.data[k] for k in ("board", "due", "parked", "next_actions", "floor_findings", "rules_version", "today")}}

    def questions(self, case_id: str, kind: str = "ADMISSIONS_OFFICE", programme: dict | None = None) -> dict:
        case = self.cases.get(case_id)
        res = self._run("OutreachAgent", case_id, {"action": "questions", "kind": kind, **self._payload(case, programme=programme)})
        return {"ok": True, "kind": res.data["kind"], "questions": res.data["questions"], "rule": res.data["rule"]}

    # ---------------------------------------------------------------- contacts
    def add_contact(self, case_id: str, actor: str, contact: dict) -> dict:
        """A contact the student typed in themself: confirmed by construction (they are the source)."""
        case = self.cases.get(case_id)
        c = {"contact_id": f"C-{uuid.uuid4().hex[:6].upper()}", "name": str(contact.get("name") or "")[:120], "email": str(contact.get("email") or "").strip(),
             "kind": str(contact.get("kind") or "OTHER").upper(), "role": str(contact.get("role") or "")[:120], "university": str(contact.get("university") or case.university or "")[:120],
             "language": str(contact.get("language") or "")[:2].upper(), "source_url": str(contact.get("source_url") or "")[:300], "notes": str(contact.get("notes") or "")[:500],
             "confirmed": True, "confirmed_by": actor, "added_at": _now(), "origin": "student"}
        if not c["email"]:
            return {"ok": False, "error": "a contact needs an e-mail address", "case": case}
        if any(x.get("email", "").lower() == c["email"].lower() for x in case.outreach.contacts):
            return {"ok": False, "error": f"{c['email']} is already in the book", "case": case}
        out = self._owner_patch(case_id, actor, "outreach.contact_added", {"outreach.contacts": [*case.outreach.contacts, c]}, basis={"origin": "student"})
        return {**out, "contact": c} if out["ok"] else out

    def research(self, case_id: str, pages: list[dict], programme: dict | None = None) -> dict:
        """Model proposes contacts from pasted/fetched page text. Proposals land under outreach.proposals — not the book."""
        case = self.cases.get(case_id)
        res = self._run("OutreachAgent", case_id, {"action": "research", "pages": pages, **self._payload(case, programme=programme)})
        if not res.success:
            return self._err(case_id, res)
        proposals = {**case.outreach.proposals, "contacts": res.data["proposed_contacts"], "contacts_reading": res.data["reading"], "contacts_at": _now()}
        out = self._apply(case_id, "outreach.researched", {"outreach.proposals": proposals}, transient=res.data,
                          basis={"engine": "outreach-research", "reader": res.data["reading"]["reader"], "confidence": res.data["reading"]["confidence"],
                                 "needs_human": res.data["reading"]["needs_human"], "proposed": len(res.data["proposed_contacts"]), "dropped": len(res.data["dropped"]),
                                 "prompt_version": (res.data["reading"].get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "proposed_contacts": res.data["proposed_contacts"], "dropped": res.data["dropped"], "floor_findings": res.data["floor_findings"]}

    def confirm_contacts(self, case_id: str, actor: str, emails: list[str], corrections: dict[str, dict] | None = None) -> dict:
        """The student picks which proposed contacts become real (by e-mail), optionally correcting name/kind/role."""
        case = self.cases.get(case_id)
        proposed = (case.outreach.proposals or {}).get("contacts") or []
        pick = {e.lower() for e in emails}
        known = {x.get("email", "").lower() for x in case.outreach.contacts}
        added = []
        for pc in proposed:
            em = pc.get("email", "")
            if em.lower() in pick and em.lower() not in known:
                fix = (corrections or {}).get(em) or {}
                added.append({"contact_id": f"C-{uuid.uuid4().hex[:6].upper()}", "name": str(fix.get("name") or pc.get("name") or "")[:120], "email": em,
                              "kind": str(fix.get("kind") or pc.get("kind") or "OTHER").upper(), "role": str(fix.get("role") or pc.get("role") or "")[:120],
                              "university": str(fix.get("university") or pc.get("university") or "")[:120], "language": str(fix.get("language") or pc.get("language") or "")[:2].upper(),
                              "source_url": pc.get("source_url", ""), "notes": "", "confirmed": True, "confirmed_by": actor, "added_at": _now(), "origin": "research",
                              "reader_confidence": pc.get("confidence", 0.0)})
        if not added:
            return {"ok": False, "error": "nothing to confirm (unknown e-mails or already in the book)", "case": case}
        remaining = [pc for pc in proposed if pc.get("email", "").lower() not in pick]
        proposals = {**case.outreach.proposals, "contacts": remaining}
        out = self._owner_patch(case_id, actor, "outreach.contacts_confirmed", {"outreach.contacts": [*case.outreach.contacts, *added], "outreach.proposals": proposals},
                                basis={"origin": "research", "confirmed": len(added)})
        return {**out, "added": added} if out["ok"] else out

    # ---------------------------------------------------------------- threads: draft → send → reply
    def draft(self, case_id: str, contact_id: str, question: str, thread_id: str | None = None, attachments: list[str] | None = None,
              today: str | None = None, programme: dict | None = None) -> dict:
        """Model drafts one mail. Nothing is written to the case — a draft is a proposal until `mark_sent`."""
        case = self.cases.get(case_id)
        res = self._run("OutreachAgent", case_id, {"action": "draft", "contact_id": contact_id, "question": question, "thread_id": thread_id or "",
                                                   "attachments": attachments or [], "today": today, **self._payload(case, programme=programme)})
        if not res.success and res.status.value != "OK":
            return self._err(case_id, res)
        d = res.data["draft"]
        return {"ok": d["status"] in ("ok", "none"), "draft": d, "floor_findings": res.data["floor_findings"]}

    def mark_sent(self, case_id: str, actor: str, contact_id: str, question: str, subject: str, body: str, thread_id: str | None = None,
                  sent_at: str | None = None, draft_status: str = "manual", programme_id: str | None = None) -> dict:
        """The student sent it (from their own mail client). The record keeps the words count and a hash of the body — not the text."""
        case = self.cases.get(case_id)
        contact = next((c for c in case.outreach.contacts if c.get("contact_id") == contact_id), None)
        if not contact:
            return {"ok": False, "error": f"unknown contact {contact_id}", "case": case}
        threads = [dict(t) for t in case.outreach.threads]
        th = next((t for t in threads if t.get("thread_id") == thread_id), None) if thread_id else None
        touch = {"sent_at": sent_at or _now()[:10], "subject": subject[:200], "words": len(body.split()), "body_sha256": hashlib.sha256(body.encode()).hexdigest()[:16],
                 "draft_status": draft_status, "by": actor}
        if th is None:
            th = {"thread_id": f"T-{uuid.uuid4().hex[:6].upper()}", "contact_id": contact_id, "university": contact.get("university", ""),
                  "programme_id": programme_id or (case.programmes.selected or {}).get("programme_id", ""), "question": question[:300],
                  "touches": [touch], "replies": [], "opened_at": _now()}
            threads.append(th)
        else:
            th["touches"] = [*th.get("touches", []), touch]
        out = self._owner_patch(case_id, actor, "outreach.sent", {"outreach.threads": threads}, basis={"thread_id": th["thread_id"], "touch": len(th["touches"]), "draft_status": draft_status})
        return {**out, "thread": th} if out["ok"] else out

    def log_reply(self, case_id: str, thread_id: str, reply_text: str, received_at: str | None = None) -> dict:
        """Paste the reply → the model proposes a class + facts. Lands under outreach.proposals.reply, not on the thread."""
        case = self.cases.get(case_id)
        if not any(t.get("thread_id") == thread_id for t in case.outreach.threads):
            return {"ok": False, "error": f"unknown thread {thread_id}", "case": case}
        res = self._run("OutreachAgent", case_id, {"action": "classify", "thread_id": thread_id, "reply_text": reply_text, "received_at": received_at,
                                                   **self._payload(case)})
        proposals = {**case.outreach.proposals, "reply": {**res.data["proposed"], "thread_id": thread_id, "received_at": res.data["reply"]["received_at"],
                                                            "text_sha256": hashlib.sha256(reply_text.encode()).hexdigest()[:16], "emails_in_reply": res.data["reply"]["emails_in_reply"],
                                                            "reading": res.data["reading"]}}
        out = self._apply(case_id, "outreach.reply_read", {"outreach.proposals": proposals}, transient=res.data,
                          basis={"engine": "outreach-classify", "reader": res.data["reading"]["reader"], "confidence": res.data["reading"]["confidence"],
                                 "needs_human": res.data["reading"]["needs_human"], "proposed_class": res.data["proposed"]["class"],
                                 "prompt_version": (res.data["reading"].get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "case": out.case, "proposed": proposals["reply"], "floor_findings": res.data["floor_findings"]}

    def confirm_reply(self, case_id: str, actor: str, thread_id: str, reply_class: str | None = None, summary: str | None = None,
                      add_referred_contact: bool = False) -> dict:
        """The student confirms (or corrects) the class; the reply becomes a record on the thread; a referred contact
        may join the book in the same act. A confirmed reply reopens the touch counter on the thread."""
        case = self.cases.get(case_id)
        prop = (case.outreach.proposals or {}).get("reply") or {}
        if prop.get("thread_id") != thread_id:
            return {"ok": False, "error": "no reply proposal on file for this thread", "case": case}
        from ..agents.outreach import rules, _val
        classes = list(_val(rules(), "reply_classes", []) or [])
        cls = (reply_class or prop.get("class") or "").upper()
        if cls not in classes:
            return {"ok": False, "error": f"class must be one of {classes}", "case": case}
        threads = [dict(t) for t in case.outreach.threads]
        th = next(t for t in threads if t.get("thread_id") == thread_id)
        rec = {"received_at": prop.get("received_at"), "class": cls, "summary": (summary if summary is not None else prop.get("summary", ""))[:400],
               "text_sha256": prop.get("text_sha256"), "deadline": prop.get("deadline", ""), "documents": prop.get("documents", []),
               "confirmed_by": actor, "confirmed_at": _now(), "corrected": bool(reply_class and reply_class.upper() != (prop.get("class") or "").upper())}
        th["replies"] = [*th.get("replies", []), rec]
        patch = {"outreach.threads": threads, "outreach.proposals": {k: v for k, v in case.outreach.proposals.items() if k != "reply"}}
        added = None
        rc = prop.get("referred_contact")
        if add_referred_contact and rc and rc.get("email") and not any(x.get("email", "").lower() == rc["email"].lower() for x in case.outreach.contacts):
            added = {"contact_id": f"C-{uuid.uuid4().hex[:6].upper()}", "name": rc.get("name", ""), "email": rc["email"], "kind": rc.get("kind", "OTHER"), "role": rc.get("role", ""),
                     "university": th.get("university", ""), "language": "", "source_url": f"referral:{thread_id}", "notes": "", "confirmed": True, "confirmed_by": actor,
                     "added_at": _now(), "origin": "referral"}
            patch["outreach.contacts"] = [*case.outreach.contacts, added]
        out = self._owner_patch(case_id, actor, "outreach.reply_confirmed", patch, basis={"thread_id": thread_id, "class": cls, "corrected": rec["corrected"], "referred_added": bool(added)})
        return {**out, "reply": rec, "referred_contact": added} if out["ok"] else out
