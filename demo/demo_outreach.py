"""Build 5.0 demo — OutreachAgent: the student's CRM. Robot keeps the book and the clock; the model drafts and
classifies; the student sends and confirms.  Run: PYTHONPATH=. python demo/demo_outreach.py"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus                              # noqa: E402
from nansen.core.case import CaseMutation, MutationKind           # noqa: E402
from nansen.core.case_store import CaseStore, SpineRejected       # noqa: E402
from nansen.harness import NullReader, StubReader, harness_for    # noqa: E402
from nansen.services.outreach import OutreachService              # noqa: E402
from tests.test_outreach import CLASSIFY, GOOD_DRAFT, PAGE, PROG, REPLY, RESEARCH, reader, voice   # noqa: E402


def hr(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


cases = CaseStore(bus=EventBus())
c = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian", "residence_country": "Syria", "education_country": "Syria", "gpa_percent": 82.0})
cid, owner = c.case_id, f"student:{c.student.student_id}"
svc = OutreachService(cases)

hr("1. Research — the model reads the contact page; only addresses ON the page survive")
harness_for("OutreachAgent", reader=reader(RESEARCH))
r = svc.research(cid, [PAGE], programme=PROG)
for p in r["proposed_contacts"]:
    print(f"  proposed  {p['email']:40s} {p['kind']:20s} {'(floor: unnamed address on page)' if p.get('floor_only') else p['name']}")
for d in r["dropped"]:
    print(f"  DROPPED   {d['email']:40s} {d['why']}")
print(f"  book: {len(cases.get(cid).outreach.contacts)} (proposals are not the book)")
try:
    cur = cases.get(cid)
    cases.apply(CaseMutation(case_id=cid, actor="svc:outreach", kind=MutationKind.PATCH, event="case.noted",
                             patch={"outreach.contacts": [{**cur.outreach.proposals["contacts"][0], "confirmed": True, "confirmed_by": owner}]}, expected_version=cur.version))
except SpineRejected as ex:
    print(f"  a service tries to promote a proposal → REJECTED {ex.details['rule']}")
ok = svc.confirm_contacts(cid, owner, ["anna.weber@tu-berlin.de"])
anna = ok["added"][0]
print(f"  student confirms → book: {[(x['name'], x['kind']) for x in cases.get(cid).outreach.contacts]}")

hr("2. Questions from the rulebook, filled with case facts only")
qs = svc.questions(cid, "COURSE_COORDINATOR", programme=PROG)
for q in qs["questions"]:
    print(f"  · {q}")
question = qs["questions"][0]

hr("3. Draft — one mail, one question, the contact's language, within the cap; vetoes")
harness_for("OutreachAgent", reader=voice(GOOD_DRAFT, lambda u: [u["citable_ids"][0], u["citable_ids"][3]]))
d = svc.draft(cid, anna["contact_id"], question, today="2026-03-01", programme=PROG)
print(f"  status={d['draft']['status']} lang={d['draft']['language']} words={d['draft']['words']}/{d['draft']['cap']} cites={d['draft']['cited']}")
print("  " + d["draft"]["body"].replace("\n", "\n  "))
for label, txt in [
    ("claims 'exempt'", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} I understand I am exempt from the aptitude test. Kind regards"),
    ("invents a fee", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. {u['question']} I know the fee is 350 EUR. Kind regards"),
    ("wrong language", lambda u: f"Sehr geehrte Frau Dr. Weber, ich bin {u['facts']['full_name']} und bewerbe mich. {u['question']} Vielen Dank. Mit freundlichen Grüßen"),
    ("drops the question", lambda u: f"Dear Dr. Weber, I am {u['facts']['full_name']}. Could you tell me about housing in Berlin? Kind regards"),
]:
    harness_for("OutreachAgent", reader=voice(txt))
    print(f"  veto {label:20s} → {svc.draft(cid, anna['contact_id'], question, today='2026-03-01', programme=PROG)['draft']['status']}")

hr("4. The student sends (own mail client) — the clock runs from the rulebook")
s = svc.mark_sent(cid, owner, anna["contact_id"], question, d["draft"]["subject"], d["draft"]["body"], sent_at="2026-03-01", draft_status="ok")
tid = s["thread"]["thread_id"]
for day in ("2026-03-04", "2026-03-09"):
    b = svc.board(cid, today=day)
    print(f"  {day}: {b['board'][0]['status']:8s} due_on={b['board'][0]['due_on']}  next={b['next_actions']}")
harness_for("OutreachAgent", reader=voice(lambda u: f"Dear Dr. Weber, on {u['first_mail_sent_at']} I wrote to ask: {u['question']} I would be grateful for a short reply. Kind regards, {u['facts']['full_name']}"))
fu = svc.draft(cid, anna["contact_id"], question, thread_id=tid, today="2026-03-09", programme=PROG)
print(f"  follow-up draft: status={fu['draft']['status']} words={fu['draft']['words']}/{fu['draft']['cap']}")
svc.mark_sent(cid, owner, anna["contact_id"], question, fu["draft"]["subject"], fu["draft"]["body"], thread_id=tid, sent_at="2026-03-09")
svc.mark_sent(cid, owner, anna["contact_id"], question, "s", "third", thread_id=tid, sent_at="2026-03-17")
b = svc.board(cid, today="2026-03-30")
print(f"  after 3 unanswered touches: {b['board'][0]['status']} → 4th draft: {svc.draft(cid, anna['contact_id'], question, thread_id=tid, today='2026-03-30', programme=PROG)['draft']['status']}")

hr("5. A reply arrives — the model proposes; the student confirms; the referral joins the book")
harness_for("OutreachAgent", reader=reader(CLASSIFY))
lr = svc.log_reply(cid, tid, REPLY, received_at="2026-03-31")
p = lr["proposed"]
print(f"  proposed class={p['class']} referred={p['referred_contact']['email']} deadline={p['deadline']} documents={p['documents']}")
print(f"  thread replies before confirm: {len(cases.get(cid).outreach.threads[0]['replies'])}")
cr = svc.confirm_reply(cid, owner, tid, add_referred_contact=True)
print(f"  confirmed: class={cr['reply']['class']} referral added={cr['referred_contact']['name']} → book={len(cases.get(cid).outreach.contacts)}")
print(f"  board: {svc.board(cid, today='2026-04-01')['board'][0]['status']}  next={svc.board(cid, today='2026-04-01')['next_actions']}")

hr("6. Model down — the CRM keeps working")
harness_for("OutreachAgent", reader=NullReader())
d = svc.draft(cid, anna["contact_id"], question, today="2026-04-02", programme=PROG)
print(f"  draft: status={d['draft']['status']} (student writes it)  board ok={svc.board(cid, today='2026-04-02')['ok']}")
lr = svc.log_reply(cid, tid, "Automatische Antwort: bis 15.04. nicht im Büro.", received_at="2026-04-03")
print(f"  auto-reply by floor rule: {lr['proposed']['class']}")
print(f"\n  events: {[e.event for e in cases.get(cid).events if e.event.startswith('outreach')]}")
print(f"  lifecycle untouched: {cases.get(cid).status}")
print("\ndone.")
