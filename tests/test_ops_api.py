"""HTTP surface for the two ops chairs: MonitoringAgent and EscalationAgent.

They were wired into services but had no route, so in production an embassy
operator could never run the sweep or open a ticket. These tests pin the route,
the admin boundary, and the shelf the spine puts around AI-origin escalations.
"""
from fastapi.testclient import TestClient

from nansen.api.app import ADMIN_KEY, CASES, app

client = TestClient(app)


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def new_case():
    r = client.post("/cases", json={"student": {"full_name": "Ops Case"}})
    assert r.status_code == 200
    body = r.json()
    return body["case_id"], body["owner_key"]


def test_monitor_is_admin_only_and_runs_the_watcher():
    cid, key = new_case()
    body = {"case_ids": [cid]}
    assert client.post("/ops/monitor", json=body).status_code == 401
    assert client.post("/ops/monitor", json=body, headers=bearer(key)).status_code == 403

    r = client.post("/ops/monitor", json=body, headers=bearer(ADMIN_KEY))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and "dashboard" in out and "alerts" in out


def test_monitor_clock_alert_opens_a_real_ticket_on_the_spine():
    cid, key = new_case()
    r = client.post("/ops/monitor", headers=bearer(ADMIN_KEY), json={
        "case_ids": [cid],
        "extra": {cid: {"deadline_missed": "application"}},
    })
    assert r.status_code == 200, r.text

    events = client.get(f"/case/{cid}/events", headers=bearer(key)).json()["events"]
    names = [e["event"] for e in events]
    assert "escalation.opened" in names
    assert any(e["event"] == "escalation.opened" and e["data"].get("basis", {}).get("origin") == "clock"
               for e in events)
    case = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert any(t.get("origin") == "clock" for t in case["tickets"])


def test_escalate_is_admin_only_and_opens_a_ticket():
    cid, key = new_case()
    body = {"issue": "Visa file missing APS", "severity": "P1"}
    assert client.post(f"/case/{cid}/escalate", json=body, headers=bearer(key)).status_code == 403

    r = client.post(f"/case/{cid}/escalate", json=body, headers=bearer(ADMIN_KEY))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and out["ticket"]["ticket_id"]

    case = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert case["tickets"][-1]["issue"] == "Visa file missing APS"
    assert case["status"] == "PROSPECT"        # a ticket never moves the lifecycle


def test_ai_anomaly_cannot_open_a_human_only_scope_by_http():
    cid, key = new_case()
    r = client.post(f"/case/{cid}/escalate", headers=bearer(ADMIN_KEY), json={
        "issue": "pay it",
        "severity": "P1",
        "alert": {"code": "SLA_PAYMENT", "origin": "ai-anomaly"},
    })
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] is False and "human-only" in out["error"]

    case = client.get(f"/case/{cid}", headers=bearer(key)).json()
    assert case["tickets"] == []
