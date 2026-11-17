"""In-memory store (stand-in for Postgres + S3). Persisted to JSON on demand."""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any


class StoreCorruptError(ValueError):
    """Raised when a store file exists but cannot be loaded as valid JSON tables."""


class Store:
    def __init__(self, path: str | None = None) -> None:
        self.path = path
        self.tables: dict[str, dict[str, Any]] = {
            "users": {}, "applications": {}, "programmes": {},
            "documents": {}, "deadlines": {}, "visas": {},
            "finances": {}, "housings": {}, "payments": {},
            "decisions": {}, "consents": {}, "translations": {},
            "vpd": {}, "enrolments": {}, "permits": {},
            "courses": {}, "tickets": {}, "metrics": {},
        }
        self.audit: list[dict[str, Any]] = []
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    blob = json.load(f)
            except (OSError, json.JSONDecodeError, UnicodeError) as e:
                raise StoreCorruptError(f"refusing to load corrupt store at {path}: {e}") from e
            if not isinstance(blob, dict):
                raise StoreCorruptError(f"refusing to load corrupt store at {path}: root must be object")
            tables = blob.get("tables", {})
            if not isinstance(tables, dict):
                raise StoreCorruptError(f"refusing to load corrupt store at {path}: tables must be object")
            self.tables.update(tables)
            audit = blob.get("audit", [])
            if not isinstance(audit, list):
                raise StoreCorruptError(f"refusing to load corrupt store at {path}: audit must be list")
            self.audit = audit

    # generic helpers
    def put(self, table: str, key: str, value: Any) -> None:
        self.tables.setdefault(table, {})[key] = (
            value.model_dump() if hasattr(value, "model_dump") else value
        )
        self._maybe_save()

    def get(self, table: str, key: str, default: Any = None) -> Any:
        return self.tables.get(table, {}).get(key, default)

    def all(self, table: str) -> list[Any]:
        return list(self.tables.get(table, {}).values())

    def find(self, table: str, **filters: Any) -> list[Any]:
        out = []
        for row in self.all(table):
            if all((row.get(k) if isinstance(row, dict) else getattr(row, k, None)) == v
                   for k, v in filters.items()):
                out.append(row)
        return out

    def append_audit(self, entry: dict[str, Any]) -> None:
        self.audit.append(entry)

    def save(self, path: str | None = None) -> str | None:
        p = path or self.path
        if not p:
            return None
        directory = os.path.dirname(os.path.abspath(p))
        os.makedirs(directory, exist_ok=True)
        payload = json.dumps({"tables": self.tables, "audit": self.audit}, indent=2)
        fd, tmp = tempfile.mkstemp(prefix=".store-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return p

    def _maybe_save(self) -> None:
        pass  # explicit save only (avoids IO churn in demos)
