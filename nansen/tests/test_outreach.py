"""Build 5.0 — OutreachAgent + OutreachService: the student's CRM on the spine.

Robot keeps the book and the clock (rules from outreach_rules.json); the model drafts / classifies / proposes;
the student sends with their own mail client and confirms everything. No SMTP anywhere.
"""
from __future__ import annotations

import json

import pytest

from nansen.agents import REGISTRY
from nansen.agents.outreach import rules, thread_clock
from nansen.core import policy
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.policy import policy_versions
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.outreach import OutreachService
from datetime import date

PROG = {"programme_id": "tu-berlin-bsc-cs", "university": "TU Berlin", "field_of_study": "Computer Science", "language": "ENGLISH",
        "deadline": "2026-07-15", "semester_start": "2026-10-01", "subject_requirements": ["Maths", "Physics"], "degree": "BSc"}
PAGE = {"url": "https://www.tu.berlin/en/studying/contact",
        "text": "Admissions Office (Studierendensekretariat) — studierendensekretariat@tu-berlin.de, Tel +49 30 314-0. "
                "Course coordinator B.Sc. Computer Science: Dr. Anna Weber, anna.weber@tu-berlin.de. International Office: international@tu-berlin.de"}
REPLY = ("Dear Ms Haddad, thank you for your message. Subject prerequisites are assessed from the transcript; there is no aptitude test. "
         "For APS questions please contact our International Office colleague Mr. Jonas Klein (jonas.klein@tu-berlin.de). "
         "Please send a certified copy of your transcript by 2026-05-01. Kind regards, Anna Weber")
RV = policy_versions()["outreach_rules"]


def voice(text, cited=lambda u: [u["citable_ids"][0]]):
    return StubReader(script=lambda u: {"confidence": 0.9, "needs_human": False, "reason": "ok", "findings": [], "extractions": [],
                                        "explanation": text(u), "cited_rules": cited(u)})


def reader(extractions, cited=lambda u: [u["citable_ids"][0]], confidence=0.88):
    return StubReader(script=lambda u: {"confidence": confidence, "needs_human": False, "reason": "ok", "findings": [], "explanation": "",
                                        "cited_rules": cited(u), "extractions": extractions(u) if callable(extractions) else extractions})


GOOD_DRAFT = lambda u: (f"Dear Dr. Weber,\n\nI am {u['facts']['full_name']}, a Syrian applicant to the BSc Computer Science at TU Berlin for the "
                        f"2026-10-01 intake. {u['question']} I attach my transcript.\n\nThank you for your time.\n\nKind regards,\n{u['facts']['full_name']}")
RESEARCH = [
    {"ref": "0", "detected_type": "COURSE_COORDINATOR", "holder_name": "Dr. Anna Weber", "confidence": 0.9,
     "fields": {"name": "Dr. Anna Weber", "email": "anna.weber@tu-berlin.de", "kind": "COURSE_COORDINATOR", "role": "Coordinator B.Sc. CS", "university": "TU Berlin", "language": "EN"}},
    {"ref": "0", "detected_type": "PROFESSOR", "holder_name": "Prof. Invented", "confidence": 0.9,
     "fields": {"name": "Prof. Invented", "email": "invented@tu-berlin.de", "kind": "PROFESSOR"}},
]
CLASSIFY = [{"ref": "reply", "detected_type": "REFERRED", "confidence": 0.9,
             "fields": {"class": "REFERRED", "summary": "Prerequisites from transcript; APS → Jonas Klein; certified transcript copy.",
                        "referred_name": "Jonas Klein", "referred_email": "jonas.klein@tu-berlin.de", "referred_kind": "INTERNATIONAL_OFFICE", "referred_role": "International Office",
                        "deadline": "2026-05-01", "documents": ["certified copy of your transcript"]}}]


@pytest.fixture(autouse=True)
def _reset():
    yield
    policy.clear_overrides()
    harness_for("OutreachAgent", reader=NullReader())


def _case():
    cases = CaseStore(bus=EventBus())
    c = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian", "residence_country": "Syria", "education_country": "Syria", "gpa_percent": 82.0})
    return cases, c.case_id, f"student:{c.student.student_id}", OutreachService(cases)


def _book(cases, cid, owner, svc):
    harness_for("OutreachAgent", reader=reader(RESEARCH))
    svc.research(cid, [PAGE], programme=PROG)
    svc.confirm_contacts(cid, owner, ["anna.weber@tu-berlin.de"])
    return next(c for c in cases.get(cid).outreach.contacts if c["email"] == "anna.weber@tu-berlin.de")


def test_registry_rules_and_versions():
    assert len(REGISTRY) == 30 and REGISTRY["OutreachAgent"].harnessed and REGISTRY["OutreachAgent"].harness_task == "outreach.assist"
    rs = rules()
    assert rs["version"] == RV and rs["followup_days"]["value"] == 7 and rs["max_touches"]["value"] == 3 and rs["never_send_automatically"]["value"] is True
    assert "outreach_rules" in policy_versions()
    import nansen.agents.outreach as mod, nansen.services.outreach as smod
    for f in (mod.__file__, smod.__file__):                       # no send path: the module never imports a mail library
        src = open(f).read()
        assert "import smtplib" not in src and "sendmail" not in src and "import imaplib" not in src


def test_clock_is_pure_and_from_rules():
    rs = rules()
    th = {"touches": [{"sent_at": "2026-03-01"}], "replies": []}
    assert thread_clock(th, rs, date(2026, 3, 4))["status"] == "WAITING"
    assert thread_clock(th, rs, date(2026, 3, 8))["status"] == "DUE" and thread_clock(th, rs, date(2026, 3, 8))["due_on"] == "2026-03-08"
    th3 = {"touches": [{"sent_at": "2026-03-01"}, {"sent_at": "2026-03-09"}, {"sent_at": "2026-03-17"}], "replies": []}
    assert thread_clock(th3, rs, date(2026, 3, 30))["status"] == "PARKED"
    ans = {"touches": [{"sent_at": "2026-03-01"}], "replies": [{"received_at": "2026-03-03"}]}
    assert thread_clock(ans, rs, date(2026, 3, 30))["status"] == "ANSWERED"
    # the numbers are data: override followup_days → clock follows
    data = json.loads(open("nansen/data/outreach_rules.json").read())
    for r in data["rules"]:
        if r["key"] == "followup_days":
            r["value"] = 3
    data["version"] = "test"
    policy.set_override("outreach_rules", data)
    assert thread_clock(th, rules(), date(2026, 3, 4))["status"] == "DUE"


def test_research_proposals_are_bounded_by_the_page_and_confirmed_by_the_owner():
    cases, cid, owner, svc = _case()
    harness_for("OutreachAgent", reader=reader(RESEARCH))
    r = svc.research(cid, [PAGE], programme=PROG)
    emails = {p["email"] for p in r["proposed_contacts"]}
    assert "anna.weber@tu-berlin.de" in emails and "invented@tu-berlin.de" not in emails and r["dropped"][0]["email"] == "invented@tu-berlin.de"
    assert any(p.get("floor_only") for p in r["proposed_contacts"] if p["email"] == "international@tu-berlin.de")   # floor keeps every real address as a candidate
    c = cases.get(cid)
    assert c.outreach.contacts == [] and len(c.outreach.proposals["contacts"]) == 3        # proposals, not the book
    assert c.events[-1].event == "outreach.researched" and c.events[-1].data["basis"]["reader"] == "stub"
    # a service cannot promote a proposal into the book; the owner can
    with pytest.raises(SpineRejected) as ex:
        cases.apply(CaseMutation(case_id=cid, actor="svc:outreach", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"outreach.contacts": [{**c.outreach.proposals["contacts"][0], "confirmed": True, "confirmed_by": owner}]}, expected_version=c.version))
    assert ex.value.details["rule"] == "R-AI-ADVISORY"
    ok = svc.confirm_contacts(cid, owner, ["anna.weber@tu-berlin.de"], corrections={"anna.weber@tu-berlin.de": {"role": "Programme coordinator"}})
    assert ok["ok"] and ok["added"][0]["role"] == "Programme coordinator" and ok["added"][0]["confirmed_by"] == owner
    c = cases.get(cid)
    assert len(c.outreach.contacts) == 1 and len(c.outreach.proposals["contacts"]) == 2
    # an unconfirmed contact can never be written, even by the owner
    with pytest.raises(SpineRejected):
        cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.PATCH, event="case.noted",
                                 patch={"outreach.contacts": [*c.outreach.contacts, {"contact_id": "C-X", "email": "x@y.de", "confirmed": False}]}, expected_version=c.version))
    # typed-in contact is confirmed by construction; duplicates refused
    assert svc.add_contact(cid, owner, {"name": "Intl Office", "email": "international@tu-berlin.de", "kind": "INTERNATIONAL_OFFICE"})["ok"]
    assert not svc.add_contact(cid, owner, {"email": "international@tu-berlin.de"})["ok"]


def test_questions_come_from_the_rulebook_filled_with_case_facts_only():
    cases, cid, owner, svc = _case()
    q = svc.questions(cid, "COURSE_COORDINATOR", programme=PROG)
    assert q["rule"] == f"rule:outreach.question_sets@{RV}" and "Maths, Physics" in q["questions"][0]
    q2 = svc.questions(cid, "ADMISSIONS_OFFICE", programme=PROG)
    assert "[hzb_category]" in q2["questions"][0]          # unknown fact stays a visible placeholder, never guessed


def test_draft_vetoes_and_the_honest_case():
    cases, cid, owner, svc = _case()
    anna = _book(cases, cid, owner, svc)
    q = svc.questions(cid, "COURSE_COORDINATOR", programme=PROG)["questions"][0]
    harness_for("OutreachAgent", reader=voice(GOOD_DRAFT, lambda u: [u["citable_ids"][0], u["citable_ids"][3]]))
    d = svc.draft(cid, anna["contact_id"], q, today="2026-03-01", programme=PROG)
    assert d["ok"] and d["draft"]["status"] == "ok" and d["draft"]["language"] == "EN" and d["draft"]["words"] <= d["draft"]["cap"] == 180
    assert d["draft"]["cited"] == [f"rule:outreach.max_words_first_email@{RV}", f"rule:outreach.never_claim@{RV}"] and d["draft"]["sent"] is False
    assert cases.get(cid).outreach.threads == []            # a draft writes nothing
    for label, txt, status in [
        ("claims", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} I understand I am exempt from the aptitude test. Kind regards", "rejected:claims_outcome"),
        ("question-as-claim ok", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} Would I be exempt from the aptitude test? Kind regards", "ok"),
        ("number", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} I know the fee is 350 EUR. Kind regards", "rejected:states_number_not_in_input"),
        ("date", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} I will apply by 2026-06-30. Kind regards", "rejected:states_date_not_in_input"),
        ("language", lambda u: f"Sehr geehrte Frau Dr. Weber, ich bin {u['facts']['full_name']} und bewerbe mich für den Studiengang. {u['question']} Vielen Dank. Mit freundlichen Grüßen", "rejected:wrong_language"),
        ("question missing", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. Could you tell me about housing in Berlin? Kind regards", "rejected:question_missing"),
        ("cap", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} " + "I would be very grateful for any information you could share. " * 20, "rejected:over_word_cap"),
    ]:
        harness_for("OutreachAgent", reader=voice(txt))
        d2 = svc.draft(cid, anna["contact_id"], q, today="2026-03-01", programme=PROG)
        assert d2["draft"]["status"] == status, (label, d2["draft"]["status"])
        assert (d2["draft"]["body"] == "") == (status != "ok")
    # uncited draft → unverified flag, body kept but needs_human
    harness_for("OutreachAgent", reader=voice(GOOD_DRAFT, lambda u: ["rule:made.up@1"]))
    d3 = svc.draft(cid, anna["contact_id"], q, today="2026-03-01", programme=PROG)
    assert d3["draft"]["reading"]["uncited"] == ["rule:made.up@1"] and d3["draft"]["reading"]["needs_human"]
    # German default when the programme is German-taught and the contact has no language
    svc.add_contact(cid, owner, {"name": "Studierendensekretariat", "email": "studsek@tu-berlin.de", "kind": "ADMISSIONS_OFFICE"})   # no language on the contact
    sek = next(c for c in cases.get(cid).outreach.contacts if c["email"] == "studsek@tu-berlin.de")
    harness_for("OutreachAgent", reader=voice(lambda u: f"Sehr geehrte Damen und Herren, ich bin {u['facts']['full_name']} und bewerbe mich für den Studiengang Informatik. {u['question']} Vielen Dank. Mit freundlichen Grüßen, {u['facts']['full_name']}"))
    d4 = svc.draft(cid, sek["contact_id"], q, today="2026-03-01", programme={**PROG, "language": "GERMAN"})
    assert d4["draft"]["language"] == "DE" and d4["draft"]["status"] == "ok" and d4["draft"]["subject"].startswith("Frage zur Bewerbung")
    # the contact's own language wins over the programme's (Anna wrote in English)
    assert svc.draft(cid, anna["contact_id"], q, today="2026-03-01", programme={**PROG, "language": "GERMAN"})["draft"]["language"] == "EN"


def test_send_clock_followup_and_parking_through_the_spine():
    cases, cid, owner, svc = _case()
    anna = _book(cases, cid, owner, svc)
    q = svc.questions(cid, "COURSE_COORDINATOR", programme=PROG)["questions"][0]
    harness_for("OutreachAgent", reader=voice(GOOD_DRAFT))
    d = svc.draft(cid, anna["contact_id"], q, today="2026-03-01", programme=PROG)
    s = svc.mark_sent(cid, owner, anna["contact_id"], q, d["draft"]["subject"], d["draft"]["body"], sent_at="2026-03-01", draft_status="ok")
    tid = s["thread"]["thread_id"]
    c = cases.get(cid)
    assert len(c.outreach.threads) == 1 and c.outreach.threads[0]["touches"][0]["words"] > 0 and "Dear Dr. Weber" not in json.dumps(c.outreach.threads)   # hash, not text
    assert c.events[-1].event == "outreach.sent" and c.status == "PROSPECT"
    # a service may not write the thread log
    with pytest.raises(SpineRejected):
        cases.apply(CaseMutation(case_id=cid, actor="svc:outreach", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"outreach.threads": [{**c.outreach.threads[0], "touches": []}]}, expected_version=c.version))
    assert svc.board(cid, today="2026-03-04")["board"][0]["status"] == "WAITING"
    harness_for("OutreachAgent", reader=voice(lambda u: f"Dear Dr. Weber, on {u['first_mail_sent_at']} I wrote to ask: {u['question']} I would be grateful for a short reply. Kind regards, {u['facts']['full_name']}"))
    early = svc.draft(cid, anna["contact_id"], q, thread_id=tid, today="2026-03-04", programme=PROG)
    assert "OUTREACH_TOO_EARLY" in [f["code"] for f in early["floor_findings"]] and early["draft"]["followup"]
    b = svc.board(cid, today="2026-03-09")
    assert b["board"][0]["status"] == "DUE" and b["next_actions"][0].startswith("follow up Dr. Anna Weber")
    fu = svc.draft(cid, anna["contact_id"], q, thread_id=tid, today="2026-03-09", programme=PROG)
    assert fu["draft"]["status"] == "ok" and fu["draft"]["cap"] == 90
    svc.mark_sent(cid, owner, anna["contact_id"], q, fu["draft"]["subject"], fu["draft"]["body"], thread_id=tid, sent_at="2026-03-09")
    svc.mark_sent(cid, owner, anna["contact_id"], q, "s", "third", thread_id=tid, sent_at="2026-03-17")
    b = svc.board(cid, today="2026-03-30")
    assert b["board"][0]["status"] == "PARKED" and "OUTREACH_PARKED" in [f["code"] for f in b["floor_findings"]]
    d4 = svc.draft(cid, anna["contact_id"], q, thread_id=tid, today="2026-03-30", programme=PROG)
    assert not d4["ok"] and d4["draft"]["status"] == "blocked:floor" and d4["draft"]["body"] == ""


def test_reply_classification_proposal_confirmation_and_referral():
    cases, cid, owner, svc = _case()
    anna = _book(cases, cid, owner, svc)
    q = "Are prerequisites assessed from the transcript?"
    s = svc.mark_sent(cid, owner, anna["contact_id"], q, "Q", "body", sent_at="2026-03-01")
    tid = s["thread"]["thread_id"]
    harness_for("OutreachAgent", reader=reader(CLASSIFY))
    lr = svc.log_reply(cid, tid, REPLY, received_at="2026-03-31")
    p = lr["proposed"]
    assert p["class"] == "REFERRED" and p["referred_contact"]["email"] == "jonas.klein@tu-berlin.de" and p["deadline"] == "2026-05-01"
    assert p["documents"] == ["certified copy of your transcript"] and p["confirmed"] is False
    c = cases.get(cid)
    assert c.outreach.threads[0]["replies"] == [] and c.outreach.proposals["reply"]["thread_id"] == tid   # proposal, not record
    assert c.events[-1].event == "outreach.reply_read" and c.events[-1].data["basis"]["proposed_class"] == "REFERRED"
    cr = svc.confirm_reply(cid, owner, tid, add_referred_contact=True)
    c = cases.get(cid)
    assert cr["ok"] and c.outreach.threads[0]["replies"][0]["class"] == "REFERRED" and c.outreach.threads[0]["replies"][0]["confirmed_by"] == owner
    assert "text" not in c.outreach.threads[0]["replies"][0] and c.outreach.threads[0]["replies"][0]["text_sha256"]
    assert any(x["email"] == "jonas.klein@tu-berlin.de" and x["origin"] == "referral" for x in c.outreach.contacts)
    assert "reply" not in c.outreach.proposals and svc.board(cid, today="2026-04-01")["board"][0]["status"] == "ANSWERED"
    # correction path: student overrides the class → recorded as corrected
    harness_for("OutreachAgent", reader=reader([{"ref": "reply", "fields": {"class": "ANSWERED", "summary": "ok"}, "confidence": 0.9}]))
    svc.log_reply(cid, tid, "Yes, from the transcript.", received_at="2026-04-02")
    cr2 = svc.confirm_reply(cid, owner, tid, reply_class="NEEDS_INFO", summary="They want the transcript first")
    assert cr2["reply"]["corrected"] and cr2["reply"]["class"] == "NEEDS_INFO"
    # invented referral address (not in the reply) is dropped with a floor finding; bad class → UNCLEAR + needs_human
    harness_for("OutreachAgent", reader=reader([{"ref": "reply", "fields": {"class": "REFERRED", "summary": "x", "referred_name": "Ghost", "referred_email": "ghost@tu-berlin.de"}, "confidence": 0.9}]))
    lr = svc.log_reply(cid, tid, "Please ask someone else.", received_at="2026-04-03")
    assert lr["proposed"]["referred_contact"] is None and "OUTREACH_REFERRAL_NOT_IN_REPLY" in [f["code"] for f in lr["floor_findings"]]
    harness_for("OutreachAgent", reader=reader([{"ref": "reply", "fields": {"class": "MAYBE"}, "confidence": 0.9}]))
    lr = svc.log_reply(cid, tid, "Hmm.", received_at="2026-04-03")
    assert lr["proposed"]["class"] == "UNCLEAR" and lr["proposed"]["reading"]["needs_human"]
    assert not svc.confirm_reply(cid, owner, tid, reply_class="WHATEVER")["ok"]
    # auto-reply markers: floor classifies even with the model silent
    harness_for("OutreachAgent", reader=NullReader())
    lr = svc.log_reply(cid, tid, "Automatische Antwort: Ich bin bis 15.04. nicht im Büro.", received_at="2026-04-04")
    assert lr["proposed"]["class"] == "AUTO_REPLY"


def test_model_down_keeps_the_crm_working():
    cases, cid, owner, svc = _case()
    harness_for("OutreachAgent", reader=NullReader())
    r = svc.research(cid, [PAGE], programme=PROG)
    assert r["ok"] and all(p.get("floor_only") for p in r["proposed_contacts"]) and len(r["proposed_contacts"]) == 3   # every address on the page, unnamed
    assert svc.confirm_contacts(cid, owner, ["anna.weber@tu-berlin.de"], corrections={"anna.weber@tu-berlin.de": {"name": "Dr. Anna Weber", "kind": "COURSE_COORDINATOR"}})["ok"]
    anna = cases.get(cid).outreach.contacts[0]
    d = svc.draft(cid, anna["contact_id"], "Is an APS required?", today="2026-03-01", programme=PROG)
    assert d["ok"] and d["draft"]["status"] == "none" and d["draft"]["body"] == "" and d["draft"]["reading"]["reader"] == "none"
    s = svc.mark_sent(cid, owner, anna["contact_id"], "Is an APS required?", "APS", "my own words", sent_at="2026-03-01", draft_status="manual")
    assert s["ok"] and svc.board(cid, today="2026-03-09")["board"][0]["status"] == "DUE"
    lr = svc.log_reply(cid, s["thread"]["thread_id"], "Yes, an APS is required for Syria.", received_at="2026-03-10")
    assert lr["proposed"]["class"] == "" and lr["proposed"]["status"] == "none"
    assert svc.confirm_reply(cid, owner, s["thread"]["thread_id"], reply_class="ANSWERED", summary="APS required")["ok"]
