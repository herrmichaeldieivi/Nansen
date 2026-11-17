"""B-01 end-to-end: forged attested writes are refused at the HTTP boundary.

These go through the real FastAPI app and real bearer keys (not CaseStore
directly), so they cover the whole path a browser/client actually uses.
"""
import pytest
from fastapi.testclient import TestClient

from nansen.api.app import app

client = TestClient(app)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def new_case():
    r = client.post("/cases", json={"student": {"full_name": "Web"}})
    assert r.status_code == 200
    return r.json()["case_id"], r.json()["owner_key"]


FORGERIES = [
    ("admission.status", "ACCEPT"),
    ("finance.status", "CONFIRMED"),
    ("insurance.m10_receipt", "M10-FORGED"),
    ("visa.appointment_date", "2026-08-20"),
    ("enrolment.matriculation_number", "999999"),
    ("route.confirmed", {"route": "DIRECT"}),
    ("documents.qc", {"status": "PASS"}),
    ("status", "ACTIVE_STUDENT"),
    ("student.student_id", "HIJACKED"),
]


@pytest.mark.parametrize("path,value", FORGERIES)
def test_owner_cannot_forge_attested_fact(path, value):
    cid, key = new_case()
    r = client.post(f"/case/{cid}/mutate", headers=bearer(key), json={
        "patch": {path: value}, "expected_version": 1})
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["details"]["rule"] == "R-WRITE-POLICY"
    assert body["details"]["path"] == path

    after = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert after["version"] == 1
    assert after["student"]["student_id"] != "HIJACKED"


def test_owner_can_still_write_declared_facts():
    cid, key = new_case()
    r = client.post(f"/case/{cid}/mutate", headers=bearer(key), json={
        "patch": {"student.full_name": "Renamed", "tickets": [{"issue": "x"}]},
        "expected_version": 1})
    assert r.status_code == 200, r.text
    after = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert after["student"]["full_name"] == "Renamed"
    assert after["tickets"] == [{"issue": "x"}]


def test_delegate_cannot_forge_attested_fact():
    cid, key = new_case()
    g = client.post(f"/case/{cid}/delegates", headers=bearer(key),
                    json={"delegate_id": "helper"})
    dkey = g.json()["delegate_key"]
    ver = client.get(f"/case/{cid}", headers=bearer(key)).json()["version"]
    r = client.post(f"/case/{cid}/mutate", headers=bearer(dkey), json={
        "patch": {"finance.status": "CONFIRMED"}, "expected_version": ver})
    assert r.status_code == 409
    assert r.json()["details"]["rule"] == "R-WRITE-POLICY"
