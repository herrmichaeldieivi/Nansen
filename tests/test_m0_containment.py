"""M0 emergency containment: env-gated routes, admin key policy, atomic store."""
from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stdout

import pytest
from fastapi.testclient import TestClient

from nansen.api import app as appmod
from nansen.api.app import resolve_admin_key
from nansen.core.store import Store, StoreCorruptError


DEV_ONLY = ("/run", "/demo", "/cases/demo", "/route/decide", "/cascade", "/preflight")


@pytest.fixture
def client():
    return TestClient(appmod.app)


def test_dev_routes_available_when_env_dev(client, monkeypatch):
    monkeypatch.setenv("NANSEN_ENV", "dev")
    # /run needs a body; unknown agent → 404 from handler (still past the env gate)
    r = client.post("/run", json={"agent": "__no_such_agent__"})
    assert r.status_code == 404
    assert "unknown agent" in r.json()["detail"]
    # cascade is reachable
    r = client.post("/cascade?anchor=2026-07-15")
    assert r.status_code == 200
    assert "nodes" in r.json()


def test_prod_hides_dev_only_routes(client, monkeypatch):
    monkeypatch.setenv("NANSEN_ENV", "prod")
    for path in DEV_ONLY:
        if path in ("/cascade",):
            r = client.post(f"{path}?anchor=2026-07-15")
        elif path == "/route/decide":
            r = client.post(path, json={})
        elif path == "/preflight":
            r = client.post(path, json={})
        elif path == "/run":
            r = client.post(path, json={"agent": "RouteAgent"})
        else:
            r = client.post(path)
        assert r.status_code == 404, (path, r.status_code, r.text)


def test_prod_requires_admin_key():
    with pytest.raises(RuntimeError, match="NANSEN_ADMIN_KEY"):
        resolve_admin_key(env="prod", key=None)
    with pytest.raises(RuntimeError, match="NANSEN_ADMIN_KEY"):
        resolve_admin_key(env="prod", key="")


def test_dev_may_generate_admin_key_without_printing():
    buf = io.StringIO()
    with redirect_stdout(buf):
        key = resolve_admin_key(env="dev", key=None)
    assert key and len(key) >= 16
    assert key not in buf.getvalue()
    assert "admin key" not in buf.getvalue().lower()


def test_store_refuses_corrupt_load(tmp_path):
    path = tmp_path / "corrupt.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreCorruptError):
        Store(path=str(path))


def test_store_refuses_non_object_root(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("[1,2,3]", encoding="utf-8")
    with pytest.raises(StoreCorruptError):
        Store(path=str(path))


def test_store_save_is_atomic_replace(tmp_path):
    path = tmp_path / "store.json"
    store = Store(path=str(path))
    store.put("users", "u1", {"id": "u1"})
    assert store.save() == str(path)
    assert path.exists()
    blob = json.loads(path.read_text(encoding="utf-8"))
    assert blob["tables"]["users"]["u1"]["id"] == "u1"
    # Second save replaces cleanly; no leftover .tmp next to the file
    store.put("users", "u2", {"id": "u2"})
    store.save()
    leftovers = [p for p in tmp_path.iterdir() if p.suffix == ".tmp" or ".store-" in p.name]
    assert leftovers == []
    blob2 = json.loads(path.read_text(encoding="utf-8"))
    assert set(blob2["tables"]["users"]) == {"u1", "u2"}


def test_health_still_public_in_prod(client, monkeypatch):
    monkeypatch.setenv("NANSEN_ENV", "prod")
    assert client.get("/health").status_code == 200
