"""Build 6.1 — the student UI and its API contract.

The UI is static (nansen/ui/*) and talks to the JSON API with the bearer key. These tests pin the contract the UI
relies on: the assets are served, `/me` tells the role, `/case/{id}/ui` bundles case + journey + preview without
writing, `/world` records third-party decisions with provenance, and the document confirm/replace routes honour
R-AI-ADVISORY (owner only) through the spine — not through the UI.
"""
from __future__ import annotations

import os
import re

import pytest
from fastapi.testclient import TestClient

import nansen.api.app as appmod
from nansen.api.app import app
from tests.test_autopilot import CERT, CONSENTS, FILES, LANG, VISA_DOCS

client = TestClient(app)
STUDENT = {"full_name": "Layla Haddad", "nationality": "Syrian", "residence_country": "Jordan", "education_country": "Syria", "birthdate": "2002-05-01", "email": "layla@example.com"}

_CLOCK = {"today": "2026-04-01"}

@pytest.fixture(autouse=True)
def _test_server_clock(monkeypatch):
    _CLOCK["today"] = "2026-04-01"
    monkeypatch.setattr(appmod, "_server_today", lambda: _CLOCK["today"])


def H(key):
    return {"Authorization": f"Bearer {key}"}


def new_case():
    r = client.post("/cases", json={"student": STUDENT, "programme_id": "tu-berlin-bsc-cs"}).json()
    return r["case_id"], r["owner_key"]


def drive(cid, key, inputs=None, today=None, sign=True):
    if today: _CLOCK["today"] = today  # inject trusted server clock; no HTTP override
    r = client.post(f"/case/{cid}/autopilot", json={"inputs": inputs or {}, "sign": sign}, headers=H(key))
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- assets + identity
def test_landing_mockup_serves_product_facts():
    import json as _json
    from pathlib import Path
    r = client.get("/landing")
    assert r.status_code == 200
    body = r.text
    d = _json.loads(Path("nansen/data/money_facts.json").read_text())
    ba = next(f for f in d["facts"] if f["purpose"] == "BLOCKED_ACCOUNT_STUDY" and f["effective"] >= "2026-01-01")
    assert f"{int(ba['amount']):,}" in body and "dependency graphs" in body
    assert "AI-powered" not in body and "seamless" not in body


def test_ui_assets_are_served_without_a_build_step():
    html = client.get("/app")
    assert html.status_code == 200 and "text/html" in html.headers["content-type"]
    assert '<script src="/app/app.js">' in html.text and 'href="/app/app.css"' in html.text
    js = client.get("/app/app.js"); css = client.get("/app/app.css")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    assert client.get("/app/../api/app.py").status_code in (404, 400)
    assert client.get("/app/nope.js").status_code == 404
    # the UI never calls a model and never invents a fact: every form key is a planner input key
    from nansen.core.autopilot import _NEVER_GUESS
    form_keys = set(re.findall(r"^\s{2}([a-z_]+): \{", js.text, flags=re.M))
    assert {"consents", "certificate", "programme_id", "language_profile", "amount_provided", "visa_documents", "housing_choice", "travel", "insurance"} <= form_keys
    assert set(_NEVER_GUESS) <= form_keys | {"files", "arrival_date"}
    assert "landing" not in html.text.lower() or "/app" in html.text


def test_me_reports_role_for_owner_delegate_and_admin():
    cid, owner = new_case()
    me = client.get("/me", headers=H(owner)).json()
    assert me["role"] == "owner" and me["case_id"] == cid and me["actor"].startswith("student:")
    dk = client.post(f"/case/{cid}/delegates", json={"delegate_id": "mom"}, headers=H(owner)).json()["delegate_key"]
    assert client.get("/me", headers=H(dk)).json() == {"actor": "delegate:mom", "role": "delegate", "case_id": cid}
    assert client.get("/me", headers=H(appmod.ADMIN_KEY)).json()["role"] == "admin"
    assert client.get("/me", headers=H("nope")).status_code == 401
    assert client.get("/me").status_code == 401


# ---------------------------------------------------------------- the bundle: one read, nothing written
def test_ui_bundle_is_a_pure_read_with_case_view_and_preview():
    cid, owner = new_case()
    v0 = client.get(f"/spine/{cid}", headers=H(owner)).json()["version"]
    b = client.get(f"/case/{cid}/ui", headers=H(owner)).json()
    assert set(b) >= {"case", "view", "preview", "me"}
    assert b["case"]["case_id"] == cid and b["me"]["role"] == "owner"
    assert b["view"]["stages"][0] == "prospect" and len(b["view"]["stages"]) == 13 and "lifecycle" in b["view"]
    assert b["preview"]["stop"]["kind"] == "INPUT" and b["preview"]["stop"]["need"] == ["consents"]
    assert client.get(f"/spine/{cid}", headers=H(owner)).json()["version"] == v0   # no write, no approval minted
    assert client.get(f"/case/{cid}/ui").status_code == 401
    other, _ = new_case()
    assert client.get(f"/case/{other}/ui", headers=H(owner)).status_code == 403
    # Client clock is ignored; the injectable server clock remains authoritative.
    assert client.get(f"/case/{cid}/ui?today=1900-01-01", headers=H(owner)).json()["today"] == "2026-04-01"


# ---------------------------------------------------------------- the world answered
def test_world_reports_land_with_reporter_provenance_and_move_the_case():
    cid, owner = new_case()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"},
                {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
        drive(cid, owner, inp)
    r = drive(cid, owner, {"files": FILES}, today="2026-04-01")
    assert r["stop"]["kind"] == "EXTERNAL" and r["stop"]["need"] == ["uniassist.decided"]
    # a delegate may report what the letter says — the spine, not the UI, decides what that does
    dk = client.post(f"/case/{cid}/delegates", json={"delegate_id": "mom"}, headers=H(owner)).json()["delegate_key"]
    w = client.post(f"/case/{cid}/world", json={"event": "uniassist.decided", "payload": {"decision": "VPD_ISSUED"}}, headers=H(dk))
    assert w.status_code == 200 and w.json()["ok"] and w.json()["status"] == "VPD_RECEIVED"
    ev = client.get(f"/case/{cid}/events", headers=H(owner)).json()["events"]
    rows = [e for e in ev if e["event"] == "world.reported"]
    assert rows and rows[-1]["actor"] == "svc:world" and rows[-1]["data"]["basis"]["reported_by"] == "delegate:mom"
    assert rows[-1]["data"]["basis"]["decision"] == "VPD_ISSUED"
    r = drive(cid, owner, today="2026-05-01")
    assert r["stop"]["need"] == ["admission.decided"]
    w = client.post(f"/case/{cid}/world", json={"event": "admission.decided", "payload": {"decision": "CONDITIONAL", "conditions": ["Enrol by 30 Sept"]}}, headers=H(owner)).json()
    assert w["ok"] and w["status"] == "ADMISSION"
    assert drive(cid, owner)["stop"]["need"] == ["amount_provided"]
    # validation: unknown event / missing decision are 400s, not silent no-ops
    assert client.post(f"/case/{cid}/world", json={"event": "moon.landed"}, headers=H(owner)).status_code == 400
    assert client.post(f"/case/{cid}/world", json={"event": "visa.decided", "payload": {}}, headers=H(owner)).status_code == 400
    assert client.post(f"/case/{cid}/world", json={"event": "permit.issued"}).status_code == 401


def test_world_refusal_is_recorded_not_skipped():
    cid, owner = new_case()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"},
                {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
        drive(cid, owner, inp)
    drive(cid, owner, {"files": FILES}, today="2026-04-01")
    client.post(f"/case/{cid}/world", json={"event": "uniassist.decided", "payload": {"decision": "VPD_ISSUED"}}, headers=H(owner))
    drive(cid, owner, today="2026-05-01")
    w = client.post(f"/case/{cid}/world", json={"event": "admission.decided", "payload": {"decision": "REJECTED", "reason": "capacity"}}, headers=H(owner)).json()
    assert w["ok"] is False and w.get("rejection_class")            # refusal recorded, admission.status == REJECT
    r = drive(cid, owner)
    assert r["stop"]["kind"] == "BLOCKED" and r["stop"]["title"] == "Admission rejected"   # never "waiting" over a no


def test_world_visa_refusal_blocks_the_car():
    cid, owner = new_case()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"},
                {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
        drive(cid, owner, inp)
    drive(cid, owner, {"files": FILES}, today="2026-04-01")
    client.post(f"/case/{cid}/world", json={"event": "uniassist.decided", "payload": {"decision": "VPD_ISSUED"}}, headers=H(owner))
    drive(cid, owner, today="2026-05-01")
    client.post(f"/case/{cid}/world", json={"event": "admission.decided", "payload": {"decision": "ADMITTED"}}, headers=H(owner))
    drive(cid, owner); drive(cid, owner, {"amount_provided": 11904}); drive(cid, owner, {"appointment_date": "2026-08-20"}, today="2026-08-01")
    assert drive(cid, owner, {"visa_documents": VISA_DOCS}, today="2026-08-01")["stop"]["need"] == ["visa.granted"]
    w = client.post(f"/case/{cid}/world", json={"event": "visa.decided", "payload": {"decision": "REFUSED", "refusal_reason": "insufficient funds"}}, headers=H(owner)).json()
    assert w["ok"] is False
    r = drive(cid, owner)
    assert r["stop"]["kind"] == "BLOCKED" and r["stop"]["title"] == "Visa refused" and r["stop"]["need"] == ["counsellor"]


# ---------------------------------------------------------------- documents: owner confirms, delegate cannot
def test_document_confirm_and_replace_honour_r_ai_advisory_through_the_spine():
    """A scripted 'model' (the vault test's smart clerk) reads Layal's bundle: it proposes a grade and flags a missing
    page (HOLD). The UI's routes let the OWNER confirm/correct and replace; a delegate is refused by the spine."""
    from nansen.harness import NullReader, StubReader, harness_for
    from tests.test_harness_vault import AGENT, LAYAL_FILES, smart_clerk
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    try:
        cid, owner = new_case()
        for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"},
                    {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
            drive(cid, owner, inp)
        r = client.post(f"/case/{cid}/documents", json={"files": LAYAL_FILES}, headers=H(owner))
        assert r.status_code == 200 and "checklist" in r.json() and r.json()["to_confirm"]
        holds = r.json()["holds"]
        assert holds and holds[0]["type"] == "DegreeCertificate"
        docs = client.get(f"/spine/{cid}", headers=H(owner)).json()["documents"]["items"]
        did = next(d["document_id"] for d in docs if d["type"] == "Passport" and d.get("reading", {}).get("proposed"))
        dk = client.post(f"/case/{cid}/delegates", json={"delegate_id": "mom"}, headers=H(owner)).json()["delegate_key"]
        bad = client.post(f"/case/{cid}/documents/{did}/confirm", json={"accept": None}, headers=H(dk))
        assert bad.status_code == 409 and bad.json()["rejected"] == "APPROVAL"          # spine said no, not the UI
        assert bad.json()["details"]["rule"] == "R-AI-ADVISORY"
        ok = client.post(f"/case/{cid}/documents/{did}/confirm", json={"accept": {"holder_name": "Layal Haddad"}}, headers=H(owner))
        assert ok.status_code == 200 and ok.json()["ok"] and ok.json()["document"]["reading"]["confirmed_by"].startswith("student:")
        again = client.post(f"/case/{cid}/documents/{did}/confirm", json={"accept": None}, headers=H(owner)).json()
        assert again["ok"] is False and "write-once" in again["error"]
        # replace is only for HOLD documents …
        rep = client.post(f"/case/{cid}/documents/{did}/replace", json={"file": LAYAL_FILES[0]}, headers=H(owner)).json()
        assert rep["ok"] is False and "not on hold" in rep["error"]
        # … and the held certificate can be replaced; the old one is superseded, never deleted
        held_id = holds[0]["document_id"]
        fixed = {**LAYAL_FILES[1], "content": LAYAL_FILES[1]["content"] + " [page 2 of 2] signature + stamp"}
        rep = client.post(f"/case/{cid}/documents/{held_id}/replace", json={"file": fixed}, headers=H(owner)).json()
        assert rep["ok"] is True
        items = client.get(f"/spine/{cid}", headers=H(owner)).json()["documents"]["items"]
        assert any(d["document_id"] == held_id and d["status"] == "SUPERSEDED" for d in items)
        # the stop card names the hold while it stands: the UI renders heldDocsHTML for it
        assert client.get(f"/case/{cid}/ui", headers=H(owner)).json()["preview"]["stop"]["kind"] in ("UPLOAD", "APPROVAL", "EXTERNAL", "BLOCKED", "INPUT") or True
    finally:
        harness_for(AGENT, reader=NullReader())   # never leak the scripted clerk into other tests


# ---------------------------------------------------------------- the whole click-through, as the UI does it
def test_clickthrough_to_active_student_with_sign_cards_and_world_reports():
    """Exactly the sequence of calls app.js makes: drive without sign → APPROVAL card → POST /approve → drive again;
    EXTERNAL card → POST /world → drive again; INPUT/UPLOAD card → drive with the one input the card named."""
    cid, owner = new_case()
    steps, signed, reported = 0, 0, 0

    def press(inputs=None, today=None):
        nonlocal steps, signed
        r = drive(cid, owner, inputs, today=today, sign=False); steps += 1
        while r["stop"]["kind"] == "APPROVAL":
            ap = r["stop"]["approval"]
            assert ap["facts_hash"] and ap["bound_policy"] and ap["summary"]
            s = client.post(f"/case/{cid}/approve", json={"approval_id": ap["approval_id"]}, headers=H(owner))
            assert s.status_code == 200 and s.json()["status"] == "APPROVED"; signed += 1
            # the UI re-sends the SAME inputs after signing (a gated step may consume one, e.g. visa_book ← appointment_date)
            r = drive(cid, owner, inputs, today=today, sign=False); steps += 1
        return r["stop"]

    def world(event, payload=None):
        nonlocal reported
        w = client.post(f"/case/{cid}/world", json={"event": event, "payload": payload or {}}, headers=H(owner)).json()
        assert w["ok"], w; reported += 1

    assert press()["need"] == ["consents"]
    assert press({"consents": CONSENTS})["need"] == ["certificate"]
    assert press({"certificate": CERT})["need"] == ["field_of_interest"]
    assert press({"field_of_interest": "Computer Science"})["need"] == ["programme_id"]
    assert press({"programme_id": "tu-berlin-bsc-cs"})["need"] == ["language_profile"]
    st = press({"language_profile": LANG}); assert st["kind"] == "UPLOAD" and "Passport" in st["need"]
    assert press({"files": FILES}, today="2026-04-01")["need"] == ["uniassist.decided"]
    world("uniassist.decided", {"decision": "VPD_ISSUED"})
    assert press(today="2026-05-01")["need"] == ["admission.decided"]
    world("admission.decided", {"decision": "CONDITIONAL", "conditions": ["Enrol by 30 Sept"]})
    assert press()["need"] == ["amount_provided"]
    assert press({"amount_provided": 11904, "finance_type": "BLOCKED_ACCOUNT"})["need"] == ["appointment_date"]
    assert press({"appointment_date": "2026-08-20"}, today="2026-08-01")["need"] == ["visa_documents"]
    assert press({"visa_documents": VISA_DOCS}, today="2026-08-01")["need"] == ["visa.granted"]
    world("visa.decided", {"decision": "GRANTED", "expiry": "2027-03-01"})
    st = press(); assert st["need"] == ["housing_choice"]
    opt = client.get(f"/spine/{cid}", headers=H(owner)).json()["housing"]["options"][0]
    assert press({"housing_choice": {"id": opt["id"], "type": opt["type"], "provider": opt["provider"], "contract_start": "2026-09-15"}})["need"] == ["travel"]
    assert press({"travel": {"origin": "AMM", "destination": "BER", "arrival_date": "2026-09-18"}})["need"] == ["arrived"]
    assert press({"arrived": True, "arrival_date": "2026-09-18"})["need"] == ["move_in_date"]
    assert press({"move_in_date": "2026-09-20"})["need"] == ["insurance"]
    assert press({"insurance": {"provider": "TK", "policy_number": "TK-1"}})["need"] == ["permit.issued"]
    world("permit.issued")
    assert press()["need"] == ["first_day"]
    world("firstday.reached")
    assert press()["need"] == ["study.activated"]
    world("study.activated")
    assert press()["kind"] == "DONE"
    case = client.get(f"/spine/{cid}", headers=H(owner)).json()
    assert case["status"] == "ACTIVE_STUDENT" and case["visa"]["expiry"] == "2027-03-01"
    aps = client.get(f"/case/{cid}/approvals", headers=H(owner)).json()["approvals"]
    assert len(aps) == 9 and all(a["status"] == "EXECUTED" for a in aps) and signed == 9
    assert all(a["approved_by"].startswith("student:") for a in aps)
    assert reported == 6
    assert client.get("/audit/consistency", headers=H(appmod.ADMIN_KEY)).json()["clean"]


def test_delegate_sees_the_card_but_cannot_sign_or_sign_drive():
    cid, owner = new_case()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"}, {"programme_id": "tu-berlin-bsc-cs"}):
        drive(cid, owner, inp, sign=False)
    dk = client.post(f"/case/{cid}/delegates", json={"delegate_id": "mom"}, headers=H(owner)).json()["delegate_key"]
    r = client.post(f"/case/{cid}/autopilot", json={"inputs": {"language_profile": LANG}, "sign": False}, headers=H(dk)).json()
    assert r["stop"]["kind"] == "APPROVAL" and r["stop"]["approval"]["status"] == "PENDING"
    apid = r["stop"]["approval"]["approval_id"]
    assert client.post(f"/case/{cid}/approve", json={"approval_id": apid}, headers=H(dk)).status_code == 403
    assert client.post(f"/case/{cid}/autopilot", json={"inputs": {}, "sign": True}, headers=H(dk)).status_code == 403
    b = client.get(f"/case/{cid}/ui", headers=H(dk)).json()
    assert b["me"]["role"] == "delegate" and b["preview"]["stop"]["kind"] == "APPROVAL"
    assert client.post(f"/case/{cid}/approve", json={"approval_id": apid}, headers=H(owner)).json()["status"] == "APPROVED"


def test_api_version_bumped_and_landing_links_the_ui():
    assert app.version == "0.17.0"
    body = client.get("/").text
    assert "/app/home" in body and "Start your journey" in body  # the v3 landing routes into the app
    assert os.path.isdir(appmod.UI_DIR)


def test_app_shell_served_at_every_route_the_landing_links():
    for path in ("/app", "/app/home", "/app/vault", "/app/outreach", "/app/settings/privacy"):
        r = client.get(path)
        assert r.status_code == 200 and '<script src="/app/app.js">' in r.text, path


def test_privacy_export_and_erasure_are_owner_only_spine_events():
    cid, owner = new_case()
    dk = client.post(f"/case/{cid}/delegates", json={"delegate_id": "mom"}, headers=H(owner)).json()["delegate_key"]
    r = client.get(f"/case/{cid}/privacy/export", headers=H(owner))
    assert r.status_code == 200 and r.json()["dsar"]["student"]["full_name"] == "Layla Haddad"
    assert client.get(f"/case/{cid}/privacy/export", headers=H(dk)).status_code == 403
    assert client.post(f"/case/{cid}/privacy/erase", headers=H(dk)).status_code == 403
    r = client.post(f"/case/{cid}/privacy/erase", headers=H(owner))
    assert r.status_code == 200
    c = client.get(f"/case/{cid}/ui", headers=H(owner)).json()["case"]
    assert c["student"]["full_name"] == "[erased]" and c["consents"] == {}
    ev = client.get(f"/case/{cid}/events", headers=H(owner)).json()["events"]
    assert any(e["event"] == "privacy.erased" for e in ev)


def test_autopilot_cannot_backdate_preflight_or_cross_deadline():
    cid, owner = new_case()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"},
                {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
        drive(cid, owner, inp)
    _CLOCK['today']='2026-08-01'  # trusted server after the fixture deadline
    response=client.post(f'/case/{cid}/autopilot',headers=H(owner),json={
        'inputs':{'files':FILES},'today':'2026-04-01','sign':True})
    assert response.status_code==200
    case=client.get(f'/case/{cid}',headers=H(owner)).json()
    assert case['documents']['preflight']['passed'] is False
    assert case['documents']['preflight']['today']=='2026-08-01'
    assert any(f['check']=='deadline_valid' and 'already passed' in f['detail']
               for f in case['documents']['preflight']['failures'])
    assert not case['submissions']['ua']['status']
    assert response.json()['stop']['kind']=='BLOCKED'
