"""OutreachAgent — the CRM chair (Build 5.0, Patient Null's own workflow).

What the student does by hand today: research universities for the preferred programme, find the people in
charge (admissions office, course coordinator, international office), write to a list of them, keep the
contacts and every reply in a CRM-like sheet, follow up, and not forget who said what.

The three layers, same as every chair:

  * robot floor  — the contact book and the thread log are a deterministic record on the case
                   (`outreach.contacts`, `outreach.threads`); the follow-up clock, touch limits, quiet hours,
                   one-thread-per-programme and never-claim rules come from `nansen/data/outreach_rules.json`
                   (versioned, editable, never code). The floor computes `due` (who to follow up today),
                   `parked` (threads over the touch limit) and `next_actions`.
  * AI eyes      — three bounded tasks on `outreach.assist`:
                     'draft'      : writes ONE email (first touch or follow-up) from the case facts + the
                                    chosen question, in the contact's language, within the word cap.
                     'classify'   : reads a pasted reply and proposes a class (ANSWERED / REFERRED / NEEDS_INFO /
                                    AUTO_REPLY / DECLINED / UNCLEAR), extracts a referred-to contact and any
                                    deadline / document facts AS PROPOSALS.
                     'research'   : given a university page's text the student pasted (or a fetcher fed), proposes
                                    contacts (name, role, email, source URL) — proposals until confirmed.
  * human        — the student sends every email themself (there is no SMTP path in this module), confirms every
                   proposed contact / reply class / extracted fact before it becomes a record, and can override the
                   clock. Nothing the model produces is a record until `confirm_outreach(...)`.

Vetoes on a draft (withheld, status kept): claims an outcome (admitted / guaranteed / exempt / waived …),
invents a number or date not in the case facts, exceeds the word cap, is in the wrong language, or asks a
question the student did not pick. Vetoes on a classification: a class outside the enum, an email address
not present in the pasted reply.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from ..core.base import AgentContext, AgentResult, BaseAgent
from ..core import policy as _policy
from ..harness import Finding, Severity, harness_for
from .case_voice import dates_in, parse_day
from .form_read import allowed_numbers, numbers_in, reading_dict

TASK = "outreach.assist"

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z])")
_URL = re.compile(r"https?://[^\s)>\]]+")
_DE_MARKERS = re.compile(r"\b(Sehr geehrte|Sehr geehrter|Mit freundlichen Grüßen|Bewerbung|Studiengang|Zulassung|Ich|bitte|Vielen Dank)\b")
_EN_MARKERS = re.compile(r"\b(Dear|Kind regards|Best regards|application|programme|program|admission|I am|please|Thank you)\b")


def rules() -> dict:
    data = _policy._OVERRIDES.get("outreach_rules") or _policy._load("outreach_rules.json")
    return {"version": data.get("version", "unversioned"), **{r["key"]: r for r in data.get("rules", [])}}


def rule_id(key: str, version: str) -> str:
    return f"rule:outreach.{key}@{version}"


def _val(rs: dict, key: str, default=None):
    r = rs.get(key)
    return r.get("value", default) if isinstance(r, dict) else default


def _word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text or ""))


def _language_of(text: str) -> str:
    de, en = len(_DE_MARKERS.findall(text or "")), len(_EN_MARKERS.findall(text or ""))
    if de == en == 0:
        return ""
    return "DE" if de >= en else "EN"


def thread_clock(thread: dict, rs: dict, today: date) -> dict:
    """Pure: where a thread stands under the rulebook. `touches` = messages the student sent; `replies` = logged replies."""
    touches = [t for t in thread.get("touches", []) if t.get("sent_at")]
    replies = thread.get("replies", [])
    follow_days = int(_val(rs, "followup_days", 7))
    max_touches = int(_val(rs, "max_touches", 3))
    last_sent = max((parse_day(t["sent_at"]) for t in touches if parse_day(t.get("sent_at"))), default=None)
    last_reply = max((parse_day(r.get("received_at")) for r in replies if parse_day(r.get("received_at"))), default=None)
    answered = bool(replies) and (last_reply and (not last_sent or last_reply >= last_sent))
    unanswered = 0 if answered else len([t for t in touches if not last_reply or (parse_day(t["sent_at"]) or today) > last_reply])
    parked = unanswered >= max_touches
    due_on = (last_sent + timedelta(days=follow_days)) if last_sent and not answered and not parked else None
    return {"touches": len(touches), "replies": len(replies), "unanswered": unanswered, "answered": bool(answered),
            "parked": parked, "due_on": due_on.isoformat() if due_on else "", "due": bool(due_on and due_on <= today),
            "last_sent": last_sent.isoformat() if last_sent else "", "last_reply": last_reply.isoformat() if last_reply else "",
            "status": "PARKED" if parked else ("ANSWERED" if answered else ("DUE" if due_on and due_on <= today else ("WAITING" if touches else "NEW")))}


class OutreachAgent(BaseAgent):
    """Contact book + thread log for university outreach; AI drafts and classifies; the student sends and confirms."""
    name = "OutreachAgent"
    domain = "outreach"
    responsibilities = "Research contacts, draft first mails and follow-ups, log and classify replies, keep the follow-up clock."
    key_inputs = ("action", "contacts", "threads", "programme", "profile", "today")
    key_outputs = ("contacts", "threads", "due", "parked", "next_actions", "draft", "proposed")
    integrations = ("the student's own mail client (copy/paste)", "university websites (pasted or fetched text)")
    failure_modes = ("stale-contact", "wrong-person", "over-contacting", "tone")
    harnessed = True
    harness_task = TASK

    # ---------------------------------------------------------------- floor
    def _board(self, contacts: list[dict], threads: list[dict], rs: dict, today: date) -> dict:
        by_id = {c.get("contact_id"): c for c in contacts}
        rows, due, parked, floor = [], [], [], []
        per_programme: dict[str, int] = {}
        for th in threads:
            clock = thread_clock(th, rs, today)
            c = by_id.get(th.get("contact_id"), {})
            row = {"thread_id": th.get("thread_id"), "contact_id": th.get("contact_id"), "contact": c.get("name", ""), "kind": c.get("kind", ""),
                   "university": th.get("university") or c.get("university", ""), "programme_id": th.get("programme_id", ""), "question": th.get("question", ""), **clock}
            rows.append(row)
            if clock["due"]:
                due.append(row)
            if clock["parked"]:
                parked.append(row)
            if clock["status"] in ("NEW", "WAITING", "DUE"):
                key = th.get("programme_id") or th.get("university") or ""
                per_programme[key] = per_programme.get(key, 0) + 1
        if _val(rs, "one_thread_per_programme", True):
            for key, n in per_programme.items():
                if key and n > 1:
                    floor.append(Finding(code="OUTREACH_PARALLEL_THREADS", severity=Severity.WARN, confidence=1.0,
                                         message=f"{n} open threads for {key} — {rule_id('one_thread_per_programme', rs['version'])} says one at a time"))
        for row in parked:
            floor.append(Finding(code="OUTREACH_PARKED", severity=Severity.INFO, confidence=1.0,
                                 message=f"thread {row['thread_id']} to {row['contact'] or row['contact_id']} parked after {row['touches']} unanswered touches ({rule_id('max_touches', rs['version'])})"))
        actions = [f"follow up {r['contact'] or r['contact_id']} ({r['university']}) — due since {r['due_on']}" for r in due]
        actions += [f"new thread for {c.get('university')} — {c.get('name')} ({c.get('kind')})" for c in contacts
                    if c.get("confirmed") and not any(t.get("contact_id") == c.get("contact_id") for t in threads)][:5]
        return {"board": rows, "due": due, "parked": parked, "next_actions": actions, "floor": floor}

    # ---------------------------------------------------------------- handle
    def handle(self, ctx: AgentContext) -> AgentResult:
        p = ctx.payload
        action = str(p.get("action") or "board").lower()
        rs = rules()
        today = parse_day(p.get("today")) or datetime.now(timezone.utc).date()
        contacts = [c for c in (p.get("contacts") or []) if isinstance(c, dict)]
        threads = [t for t in (p.get("threads") or []) if isinstance(t, dict)]
        programme = p.get("programme") or {}
        profile = dict(p.get("profile") or {})
        # 5.1: the question templates want the HZB category and the language status — those are other chairs'
        # decisions. If the caller handed us the raw facts instead, ask; a refused call leaves a visible [placeholder].
        if not profile.get("hzb_category") and p.get("certificate"):
            q = ctx.ask("QualificationAgent", {"certificate": p["certificate"]})
            if q.success and q.data.get("hzb_category"):
                profile["hzb_category"] = q.data["hzb_category"]; profile["aps_required"] = q.data.get("aps_required")
        if not profile.get("language_status") and programme and profile.get("language_level"):
            l = ctx.ask("LanguageAgent", {"programme": programme, "profile": {"language_level": profile["language_level"], "language": profile.get("language", ""), "certificates": profile.get("certificates", [])}})
            if l.success and l.data.get("language_status"):
                profile["language_status"] = l.data["language_status"]
        board = self._board(contacts, threads, rs, today)
        base = {"rules_version": rs["version"], "today": today.isoformat(), **{k: board[k] for k in ("board", "due", "parked", "next_actions")},
                "floor_findings": [f.model_dump(mode="json") for f in board["floor"]]}

        if action == "board":
            return self.ok(f"Outreach board: {len(threads)} threads, {len(board['due'])} due, {len(board['parked'])} parked.", data=base, next_events=["outreach.reviewed"])

        if action == "questions":
            kind = str(p.get("kind") or "ADMISSIONS_OFFICE").upper()
            qs = (_val(rs, "question_sets", {}) or {}).get(kind, [])
            facts = self._facts(programme, profile)
            filled = [self._fill(q, facts) for q in qs]
            return self.ok(f"{len(filled)} default questions for {kind}.", data={**base, "kind": kind, "questions": filled, "rule": rule_id("question_sets", rs["version"])})

        if action == "draft":
            return self._draft(ctx, base, rs, contacts, threads, programme, profile, today)
        if action == "classify":
            return self._classify(ctx, base, rs, contacts, today)
        if action == "research":
            return self._research(ctx, base, rs, contacts)
        return self.needs_input(f"unknown outreach action '{action}'", ["action"])

    # ---------------------------------------------------------------- facts the model may use
    @staticmethod
    def _facts(programme: dict, profile: dict) -> dict:
        return {k: v for k, v in {
            "full_name": profile.get("full_name"), "nationality": profile.get("nationality"), "education_country": profile.get("education_country"),
            "hzb_category": profile.get("hzb_category"), "gpa_percent": profile.get("gpa_percent"), "language_status": profile.get("language_status"),
            "certificates": profile.get("certificates"),
            "programme": programme.get("field_of_study") or programme.get("programme_id"), "programme_id": programme.get("programme_id"),
            "university": programme.get("university"), "degree": programme.get("degree"), "deadline": programme.get("deadline") or programme.get("international_deadline"),
            "intake": programme.get("semester_start"), "language": programme.get("language"), "subjects": ", ".join(programme.get("subject_requirements") or []) or None,
            "field": programme.get("field_of_study"), "vpd_required": programme.get("vpd_required"), "application_route": programme.get("application_route"),
        }.items() if v not in (None, "", [], {})}

    @staticmethod
    def _fill(template: str, facts: dict) -> str:
        def sub(m):
            v = facts.get(m.group(1))
            return str(v) if v not in (None, "") else f"[{m.group(1)}]"
        return re.sub(r"\{(\w+)\}", sub, template)

    # ---------------------------------------------------------------- draft
    def _draft(self, ctx, base, rs, contacts, threads, programme, profile, today) -> AgentResult:
        p = ctx.payload
        contact = next((c for c in contacts if c.get("contact_id") == p.get("contact_id")), None) or (p.get("contact") if isinstance(p.get("contact"), dict) else None)
        if not contact:
            return self.needs_input("draft needs a contact (contact_id on the case or an inline contact).", ["contact_id"])
        question = str(p.get("question") or "").strip()
        if not question:
            return self.needs_input("draft needs the ONE question the student picked.", ["question"])
        thread = next((t for t in threads if t.get("thread_id") == p.get("thread_id")), None)
        followup = bool(thread and thread.get("touches"))
        facts = self._facts(programme, profile)
        prog_lang = str(programme.get("language") or "").upper()
        contact_lang = str(contact.get("language") or "").upper()
        lang = "EN" if (contact_lang == "EN" or (not contact_lang and prog_lang == "ENGLISH")) else ("DE" if _val(rs, "language_default", "DE_FORMAL").startswith("DE") else "EN")
        cap = int(_val(rs, "max_words_followup" if followup else "max_words_first_email", 180))
        floor = list(base_floor(base))
        clock = thread_clock(thread, rs, today) if thread else None
        if clock and clock["parked"]:
            floor.append(Finding(code="OUTREACH_PARKED", severity=Severity.BLOCK, confidence=1.0,
                                 message=f"thread is parked after {clock['touches']} unanswered touches — no further draft ({rule_id('max_touches', rs['version'])})"))
        if clock and followup and not clock["due"] and not clock["answered"]:
            floor.append(Finding(code="OUTREACH_TOO_EARLY", severity=Severity.WARN, confidence=1.0,
                                 message=f"follow-up not due until {clock['due_on']} ({rule_id('followup_days', rs['version'])})"))
        citable = [rule_id(k, rs["version"]) for k in ("max_words_first_email", "max_words_followup", "language_default", "never_claim", "followup_days")]
        if facts.get("programme_id"):
            citable.append(f"programme:{facts['programme_id']}")
        payload = {"mode": "draft", "followup": followup, "language": lang, "max_words": cap, "question": question,
                   "contact": {k: contact.get(k) for k in ("name", "kind", "role", "university", "language") if contact.get(k)},
                   "first_mail_sent_at": (thread or {}).get("touches", [{}])[0].get("sent_at", "") if followup else "",
                   "facts": facts, "attachments": p.get("attachments") or [], "citable_ids": citable}
        reading = harness_for(self.name).read(TASK, payload, floor=floor, citable=citable)
        text = (reading.explanation or "").strip()
        status = "none" if not text else "ok"
        if text:
            status = self._draft_veto(text, question, facts, lang, cap, rs, today, (thread or {}))
        if any(f.severity == Severity.BLOCK for f in floor):
            text, status = "", "blocked:floor"
        draft = {"to": contact.get("email", ""), "subject": self._subject(question, facts, followup, lang), "language": lang, "followup": followup,
                 "body": text if status == "ok" else "", "status": status, "words": _word_count(text), "cap": cap,
                 "question": question, "contact_id": contact.get("contact_id", ""), "thread_id": (thread or {}).get("thread_id", ""),
                 "cited": list(reading.cited_rules) if status == "ok" else [], "reading": reading_dict(reading), "sent": False}
        res = self.ok(f"Draft {'follow-up' if followup else 'first mail'} to {contact.get('name') or contact.get('email')}: {status}.",
                      data={**base, "draft": draft, "floor_findings": [f.model_dump(mode='json') for f in floor]})
        res.success = status in ("ok", "none")
        return res

    def _draft_veto(self, text: str, question: str, facts: dict, lang: str, cap: int, rs: dict, today: date, thread: dict) -> str:
        low = text.lower()
        for claim in _val(rs, "never_claim", []) or []:
            if re.search(rf"\b{re.escape(str(claim).lower())}\b", low):
                # allowed only as a question ("would I be exempt…?") — keep it simple: any occurrence outside a '?' sentence is a veto
                sentences = re.split(r"(?<=[.!?])\s+", text)
                if any(str(claim).lower() in s.lower() and not s.strip().endswith("?") for s in sentences):
                    return "rejected:claims_outcome"
        if _word_count(text) > cap:
            return "rejected:over_word_cap"
        got = _language_of(text)
        if got and got != lang:
            return "rejected:wrong_language"
        known_dates = set(dates_in(" ".join(str(v) for v in facts.values()) + " " + " ".join(t.get("sent_at", "") for t in thread.get("touches", [])) + " " + today.isoformat()))
        if any(d not in known_dates for d in dates_in(text)):
            return "rejected:states_date_not_in_input"
        allowed = allowed_numbers(facts, question, today.isoformat()) | {str(today.year), str(today.year + 1)}
        for t in thread.get("touches", []):
            allowed |= allowed_numbers(t.get("sent_at", ""))
        scrubbed = re.sub(r"\d{4}-\d{2}-\d{2}", " ", text)          # ISO dates already checked above
        rogue = {n for n in numbers_in(scrubbed) if n not in allowed and len(n) >= 2}
        if rogue:
            return "rejected:states_number_not_in_input"
        # the one question must be recognisably present (first 6 significant words)
        sig = [w for w in re.findall(r"\w+", question.lower()) if len(w) > 3][:6]
        if sig and sum(1 for w in sig if w in low) < max(1, len(sig) // 2):
            return "rejected:question_missing"
        return "ok"

    @staticmethod
    def _subject(question: str, facts: dict, followup: bool, lang: str) -> str:
        prog = facts.get("programme") or "your programme"
        if lang == "DE":
            return ("Nachfrage: " if followup else "Frage zur Bewerbung: ") + f"{prog}" + (f" – {facts['university']}" if facts.get("university") else "")
        return ("Follow-up: " if followup else "Question about admission: ") + f"{prog}" + (f" – {facts['university']}" if facts.get("university") else "")

    # ---------------------------------------------------------------- classify
    def _classify(self, ctx, base, rs, contacts, today) -> AgentResult:
        p = ctx.payload
        reply = str(p.get("reply_text") or "").strip()
        if not reply:
            return self.needs_input("classify needs the pasted reply text.", ["reply_text"])
        classes = list(_val(rs, "reply_classes", []) or [])
        kinds = list(_val(rs, "contact_kinds", []) or [])
        emails_in_reply = set(_EMAIL.findall(reply))
        floor = list(base_floor(base))
        if re.search(r"\b(out of office|abwesenheit|automatische antwort|auto-?reply|nicht im b[üu]ro)\b", reply, re.I):
            floor.append(Finding(code="OUTREACH_AUTO_REPLY", severity=Severity.INFO, confidence=1.0, message="auto-reply markers present"))
        citable = [rule_id("reply_classes", rs["version"]), rule_id("contact_kinds", rs["version"])]
        payload = {"mode": "classify", "classes": classes, "contact_kinds": kinds, "reply_text": reply[:6000],
                   "thread_id": p.get("thread_id", ""), "citable_ids": citable}
        reading = harness_for(self.name).read(TASK, payload, floor=floor, citable=citable)
        proposed = {"class": "", "summary": "", "referred_contact": None, "facts": {}, "deadline": "", "documents": []}
        for ex in reading.extractions:
            f = ex.fields or {}
            cls = str(f.get("class") or ex.detected_type or "").upper()
            proposed["class"] = cls if cls in classes else ""
            proposed["summary"] = str(f.get("summary") or "")[:400]
            em = str(f.get("referred_email") or "").strip()
            rc = None
            if em:
                if em in emails_in_reply:                       # an address that is not in the reply is invented → dropped
                    kind = str(f.get("referred_kind") or "").upper()
                    rc = {"name": str(f.get("referred_name") or "")[:120], "email": em, "kind": kind if kind in kinds else "OTHER",
                          "role": str(f.get("referred_role") or "")[:120]}
                else:
                    floor.append(Finding(code="OUTREACH_REFERRAL_NOT_IN_REPLY", severity=Severity.WARN, confidence=1.0,
                                         message=f"reader proposed {em}, which does not appear in the reply — dropped"))
            proposed["referred_contact"] = rc
            dl = str(f.get("deadline") or "")
            dl_day = parse_day(dl)
            proposed["deadline"] = dl if dl_day and (dl_day.year, dl_day.month, dl_day.day) in set(dates_in(reply)) else ""
            docs = f.get("documents") if isinstance(f.get("documents"), list) else []
            proposed["documents"] = [str(d)[:80] for d in docs if str(d).lower() in reply.lower()][:10]
            break
        if any(f.code == "OUTREACH_AUTO_REPLY" for f in floor) and not proposed["class"]:
            proposed["class"] = "AUTO_REPLY"
        if not proposed["class"]:
            proposed["class"] = "UNCLEAR" if reading.reader != "none" else ""
        status = "ok" if proposed["class"] else "none"
        if proposed["class"] == "UNCLEAR":
            reading.needs_human = True
        data = {**base, "reply": {"received_at": p.get("received_at") or today.isoformat(), "thread_id": p.get("thread_id", ""), "text": reply[:6000],
                                  "emails_in_reply": sorted(emails_in_reply)},
                "proposed": {**proposed, "status": status, "confirmed": False}, "reading": reading_dict(reading),
                "floor_findings": [f.model_dump(mode='json') for f in floor]}
        return self.ok(f"Reply read: {proposed['class'] or 'no model'}{' (needs human)' if reading.needs_human else ''}.", data=data)

    # ---------------------------------------------------------------- research
    def _research(self, ctx, base, rs, contacts) -> AgentResult:
        p = ctx.payload
        pages = [pg for pg in (p.get("pages") or []) if isinstance(pg, dict) and pg.get("text")]
        if not pages:
            return self.needs_input("research needs page texts: [{url, text}] — paste the staff/contact page or let the fetcher fill it.", ["pages"])
        kinds = list(_val(rs, "contact_kinds", []) or [])
        emails_by_page = {pg.get("url", f"page-{i}"): set(_EMAIL.findall(pg["text"])) for i, pg in enumerate(pages)}
        all_emails = set().union(*emails_by_page.values()) if emails_by_page else set()
        floor = [Finding(code="OUTREACH_NO_EMAIL_ON_PAGE", severity=Severity.WARN, confidence=1.0, message=f"no e-mail address on {url}")
                 for url, ems in emails_by_page.items() if not ems]
        citable = [rule_id("contact_kinds", rs["version"])]
        payload = {"mode": "research", "contact_kinds": kinds, "programme": p.get("programme") or {},
                   "pages": [{"url": pg.get("url", ""), "text": pg["text"][:8000]} for pg in pages[:5]], "citable_ids": citable}
        reading = harness_for(self.name).read(TASK, payload, floor=floor, citable=citable)
        known = {c.get("email", "").lower() for c in contacts}
        proposed, dropped = [], []
        for ex in reading.extractions:
            f = ex.fields or {}
            em = str(f.get("email") or "").strip()
            if not em or em not in all_emails:
                dropped.append({"name": str(f.get("name") or ex.holder_name or "")[:120], "email": em, "why": "email not on the page"})
                continue
            src = next((url for url, ems in emails_by_page.items() if em in ems), "")
            kind = str(f.get("kind") or ex.detected_type or "OTHER").upper()
            proposed.append({"name": str(f.get("name") or ex.holder_name or "")[:120], "email": em, "kind": kind if kind in kinds else "OTHER",
                             "role": str(f.get("role") or "")[:120], "university": str(f.get("university") or (p.get("programme") or {}).get("university") or "")[:120],
                             "language": str(f.get("language") or "")[:2].upper(), "source_url": src, "confidence": ex.confidence,
                             "already_known": em.lower() in known, "confirmed": False})
        # floor fallback: every address on the page is at least a candidate, unnamed
        seen = {c["email"] for c in proposed}
        for url, ems in emails_by_page.items():
            for em in sorted(ems):
                if em not in seen:
                    proposed.append({"name": "", "email": em, "kind": "OTHER", "role": "", "university": str((p.get("programme") or {}).get("university") or ""),
                                     "language": "", "source_url": url, "confidence": 0.0, "already_known": em.lower() in known, "confirmed": False, "floor_only": True})
        data = {**base, "proposed_contacts": proposed, "dropped": dropped, "reading": reading_dict(reading),
                "floor_findings": [f.model_dump(mode='json') for f in floor]}
        return self.ok(f"{len(proposed)} contact candidates ({sum(1 for c in proposed if not c.get('floor_only'))} named by the reader, {len(dropped)} dropped).", data=data)


def base_floor(base: dict) -> list[Finding]:
    return [Finding(**f) for f in base.get("floor_findings", [])]
