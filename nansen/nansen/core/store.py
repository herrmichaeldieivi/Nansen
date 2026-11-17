"""In-memory store (stand-in for Postgres + S3). Persisted to JSON on demand."""
from __future__ import annotations

import json
import os
from typing import Any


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
                with open(path) as f:
                    blob = json.load(f)
                self.tables.update(blob.get("tables", {}))
                self.audit = blob.get("audit", [])
            except Exception:
                pass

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
        os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"tables": self.tables, "audit": self.audit}, f, indent=2)
        return p

    def _maybe_save(self) -> None:
        pass  # explicit save only (avoids IO churn in demos)
