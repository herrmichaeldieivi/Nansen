"""API boundary tests: keys authenticate, the server stamps identity,
raw commitments are unreachable. (Spine re-validates everything underneath.)
"""
from fastapi.testclient import TestClient

from nansen.api.app import ADMIN_KEY, CASES, app

client = TestClient(app)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def new_case():
    r = client.post("/cases", json={"student": {"full_name": "Web"}})
    assert r.status_code == 200
    return r.json()["case_id"], r.json()["owner_key"]


def test_reads_need_case_scoped_key():
    cid, key = new_case()
    assert client.get(f"/spine/{cid}").status_code == 401
    assert client.get(f"/spine/{cid}", headers=bearer("nope")).status_code == 401
    assert client.get(f"/spine/{cid}", headers=bearer(key)).status_code == 200
    cid2, _ = new_case()
    assert client.get(f"/spine/{cid2}", headers=bearer(key)).status_code == 403
    assert client.get(f"/spine/{cid2}", headers=bearer(ADMIN_KEY)).status_code == 200


def test_server_rejects_identity_spoof_and_stamps_valid_mutation():
    cid, key = new_case()
    r = client.post(f"/case/{cid}/mutate", headers=bearer(key), json={
        "actor": "admin", "patch": {"tickets": [{"issue": "hi"}]}, "expected_version": 1})
    assert r.status_code == 422
    assert client.get(f"/case/{cid}",headers=bearer(key)).json()['version'] == 1
    r = client.post(f"/case/{cid}/mutate", headers=bearer(key), json={
        "patch": {"tickets": [{"issue": "hi"}]}, "expected_version": 1})
    assert r.status_code == 200
    ev = client.get(f"/case/{cid}/events", headers=bearer(key)).json()["events"]
    assert ev[-1]["actor"].startswith("student:") and ev[-1]["actor"] != "admin"



def test_raw_commitment_kinds_unreachable():
    cid, key = new_case()
    for kind in ["EXECUTE", "APPROVE", "POLICY", "execute"]:
        r = client.post(f"/case/{cid}/mutate", headers=bearer(key), json={
            "kind": kind, "patch": {}, "expected_version": 1})
        assert r.status_code == 422, kind


def test_approve_is_owner_only_and_key_bound():
    cid, key = new_case()
    ap = CASES.request_approval(cid, "PAYMENT", "payment.execute", "pay", {}, "svc:t")
    g = client.post(f"/case/{cid}/delegates", headers=bearer(key),
                    json={"delegate_id": "mom"})
    dkey = g.json()["delegate_key"]
    r = client.post(f"/case/{cid}/approve", headers=bearer(dkey),
                    json={"approval_id": ap.approval_id})
    assert r.status_code == 403  # delegates cannot approve
    r = client.post(f"/case/{cid}/approve", headers=bearer(key),
                    json={"approval_id": ap.approval_id, "by": "admin"})
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    assert r.json()["approved_by"].startswith("student:")  # key identity, not body


def test_delegate_grant_act_revoke():
    cid, key = new_case()
    g = client.post(f"/case/{cid}/delegates", headers=bearer(key),
                    json={"delegate_id": "mom"})
    assert g.status_code == 200
    dkey = g.json()["delegate_key"]
    assert client.get(f"/case/{cid}", headers=bearer(dkey)).status_code == 200
    m = client.post(f"/case/{cid}/mutate", headers=bearer(dkey), json={
        "patch": {"tickets": [{"issue": "from mom"}]},
        "expected_version": g.json()["version"]})
    assert m.status_code == 200
    dup = client.post(f"/case/{cid}/delegates", headers=bearer(key),
                      json={"delegate_id": "mom"})
    assert dup.status_code == 409  # ids never recycled
    rv = client.post(f"/case/{cid}/delegates/mom/revoke", headers=bearer(key))
    assert rv.status_code == 200
    assert client.get(f"/case/{cid}", headers=bearer(dkey)).status_code in (401, 403)


def test_admin_scope():
    assert client.get("/audit/consistency").status_code in (401, 403)
    cid, key = new_case()
    assert client.get("/audit/consistency",
                      headers=bearer(key)).status_code == 403
    r = client.get("/audit/consistency", headers=bearer(ADMIN_KEY))
    assert r.status_code == 200 and "clean" in r.json()


def test_demo_mints_owner_key():
    r = client.post("/cases/demo")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ACTIVE_STUDENT" and body["owner_key"]
    s = client.get(f"/spine/{body['case_id']}",
                   headers=bearer(body["owner_key"]))
    assert s.status_code == 200 and s.json()["status"] == "ACTIVE_STUDENT"


# ---- Build 4.6: programme catalogue upload (CSV / XLSX / JSON) ----
_STAFF_CSV = (b"Programme ID;Uni;Degree;Programme;Teaching language;Apply via;VPD;Deadline;Semester fee\n"
              b"tub-bsc-cs;TU Berlin;BSc;Computer Science;German;uni-assist;yes;15.07.2026;358,00\n"
              b"koeln-bsc-cs;Uni Koeln;Bachelor;Computer Science;English;Direct;no;2026-07-15;300\n")


def _reset_catalogue():
    from nansen.core import catalogue as C
    C.set_active(None)


def test_catalogue_status_and_templates_are_public_reads():
    _reset_catalogue()
    r = client.get("/catalogue")
    assert r.status_code == 200 and r.json()["format"] == "json" and r.json()["programmes"] == 6
    assert client.get("/catalogue/template.csv").status_code == 200
    x = client.get("/catalogue/template.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert client.get("/catalogue/template.pdf").status_code == 404


def test_catalogue_upload_requires_admin_and_activates_csv():
    _reset_catalogue()
    files = {"file": ("staff.csv", _STAFF_CSV, "text/csv")}
    assert client.post("/catalogue", files=files).status_code in (401, 403)
    cid, key = new_case()
    assert client.post("/catalogue", files=files, headers=bearer(key)).status_code == 403
    r = client.post("/catalogue", files=files, headers=bearer(ADMIN_KEY))
    assert r.status_code == 200 and r.json()["activated"] and r.json()["format"] == "csv" and r.json()["programmes"] == 2
    assert client.get("/catalogue").json()["version"].startswith("staff.csv@")
    try:
        assert client.get("/catalogue/programmes").json()["programmes"][0]["programme_id"] == "tub-bsc-cs"
        d = client.delete("/catalogue", headers=bearer(ADMIN_KEY))
        assert d.status_code == 200 and d.json()["format"] == "json"
    finally:
        _reset_catalogue()


def test_catalogue_upload_refuses_partial_unless_told_and_xlsx_works():
    _reset_catalogue()
    from nansen.core import catalogue as C
    bad = _STAFF_CSV + b"x1;;Master;Physics;Klingon;;;;\n"
    r = client.post("/catalogue", files={"file": ("staff.csv", bad, "text/csv")}, headers=bearer(ADMIN_KEY))
    assert r.status_code == 409 and r.json()["rejected"] == 1 and client.get("/catalogue").json()["format"] == "json"
    v = client.post("/catalogue/validate", files={"file": ("staff.csv", bad, "text/csv")}, headers=bearer(ADMIN_KEY))
    assert v.status_code == 200 and v.json()["rejected_rows"][0]["problems"] == ["university: missing"]
    r = client.post("/catalogue?allow_partial=true", files={"file": ("staff.csv", bad, "text/csv")}, headers=bearer(ADMIN_KEY))
    assert r.status_code == 200 and r.json()["programmes"] == 2 and r.json()["rejected"] == 1
    try:
        xb = C.write_xlsx(C.load_catalogue_bytes(_STAFF_CSV, "s.csv").programmes)
        r = client.post("/catalogue", files={"file": ("staff.xlsx", xb, "application/octet-stream")}, headers=bearer(ADMIN_KEY))
        assert r.status_code == 200 and r.json()["format"] == "xlsx" and r.json()["programmes"] == 2
        r = client.post("/catalogue", files={"file": ("junk.xlsx", b"nope", "application/octet-stream")}, headers=bearer(ADMIN_KEY))
        assert r.status_code == 400
    finally:
        _reset_catalogue()


def test_explain_and_what_if_are_read_only_and_scoped():
    cid, key = new_case()
    assert client.post(f"/case/{cid}/explain", json={}).status_code == 401
    r = client.post(f"/case/{cid}/explain", json={"question": "what next?", "today": "2026-09-08"}, headers=bearer(key))
    assert r.status_code == 200 and r.json()["status"] == "PROSPECT"
    assert r.json()["view"]["lifecycle"]["main_next"]["id"] == "transition:profile.created->PROFILE_CREATED"
    assert r.json()["explanation_status"] == "none"                       # no model in CI → table answer only
    w = client.post(f"/case/{cid}/what-if", json={"event": "route.decided"}, headers=bearer(key))
    assert w.status_code == 200 and w.json()["dry_run"] and w.json()["outcome"] == "held"
    case = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert case["status"] == "PROSPECT" and case["events"][-1]["event"] == "case.explained"
    assert case["events"][-1]["data"]["basis"]["engine"] == "lifecycle-table"
    cid2, _ = new_case()
    assert client.post(f"/case/{cid2}/explain", json={}, headers=bearer(key)).status_code == 403
