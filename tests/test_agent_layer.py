"""Agent-layer security: `/run` forwards a payload to an agent, so no agent may
treat a payload string as a filesystem path (B-01, item 1)."""
import json

from fastapi.testclient import TestClient

from nansen.api.app import app

client = TestClient(app)
SENTINEL = "PROGRAMME-FROM-ARBITRARY-FILE-9f3c"


def test_run_cannot_read_an_arbitrary_file(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps({
        "version": "stolen",
        "programmes": [{"programme_id": SENTINEL, "university": "Stolen",
                        "degree": "BACHELOR", "field_of_study": "computing"}],
    }), encoding="utf-8")

    r = client.post("/run", json={
        "agent": "ProgrammeDiscoveryAgent",
        "payload": {
            "profile": {"field_of_interest": "computer science", "degree_level": "BACHELOR"},
            "catalogue": {"path": str(secret)},
        },
    })
    assert r.status_code == 200, r.text
    assert SENTINEL not in r.text
    assert "stolen" not in r.text.lower()


def test_run_ignores_unknown_catalogue_keys(tmp_path):
    r = client.post("/run", json={
        "agent": "ProgrammeDiscoveryAgent",
        "payload": {"catalogue": {"path": str(tmp_path / "missing.json")}},
    })
    assert r.status_code == 200, r.text
