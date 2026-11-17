"""F-4: a REAL data-file version bump invalidates a pending-period approval."""
import json, shutil
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.services.application import ApplicationService

P = "nansen/data/money_facts.json"
shutil.copy(P, P + ".f4bak")
try:
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "F4"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    ApplicationService(cases).prepare_payment(cid, "VISA_FEE")
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
        {"payments.prepared": cases.get(cid).payments.prepared}, "svc:f4")
    print("bound policy:", ap.bound_policy)
    cases.approve(cid, ap.approval_id, by=owner)
    # --- the real bump: admin edits the DATA FILE (hypothetical future update) ---
    blob = json.load(open(P)); blob["version"] = "2026.09.2"
    blob["facts"] = [dict(f, amount=365.0) if f["purpose"] == "SEMESTER_FEE" else f
                     for f in blob["facts"]]
    json.dump(blob, open(P, "w"), indent=2)
    print("file bumped to 2026.09.2 (hypothetical: semester fee 358 -> 365)")
    try:
        cases.apply(CaseMutation(case_id=cid, actor="svc:f4", kind=MutationKind.EXECUTE,
            op="payment.execute", event="payment.confirmed",
            patch={"payments.executed": [{"purpose": "VISA_FEE"}]},
            transient={"transaction_id": "TX"}, approval_id=ap.approval_id,
            expected_version=cases.get(cid).version))
        print("PROBE FAILED: gated write went through after policy bump")
    except SpineRejected as e:
        assert e.kind == "APPROVAL"
        paths = [d["path"] for d in e.details["delta"]]
        assert "policy:money_facts" in paths, paths
        bad = next(a for a in cases.get(cid).approvals if a.approval_id == ap.approval_id)
        print("delta paths:", paths)
        print("approval status:", bad.status.value)
        assert bad.status.value == "INVALIDATED"
        print("PROBE PASSED: real file bump invalidated the approval with a visible delta")
finally:
    shutil.move(P + ".f4bak", P)
    print("restored:", json.load(open(P))["version"])
