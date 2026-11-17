"""Readers — the pluggable "eyes". A reader turns (system, user) text into
model text. That is ALL it does. Parsing, gating, provenance and fallback
live in the kernel, so swapping vendors changes nothing upstream.

  NullReader     — no model configured. Always raises ReaderUnavailable so
                   the kernel falls back to the robot floor. The default.
  StubReader     — deterministic, scriptable. Tests and demos use it to
                   replay exactly the kind of output a real model gives
                   (including garbage) without network or cost.
  HttpLLMReader  — OpenAI-compatible chat/completions over httpx. Reads
                   NANSEN_LLM_URL / NANSEN_LLM_KEY / NANSEN_LLM_MODEL. Works
                   with OpenAI, Azure, Ollama, vLLM, OpenRouter, LM Studio.

Selection: `default_reader()` picks HttpLLMReader when NANSEN_LLM_URL is set,
otherwise NullReader. NANSEN_READER=stub forces the stub (CI, offline demos).
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Protocol

from .kernel import ReaderUnavailable


class Reader(Protocol):
    name: str
    model_id: str

    def complete(self, system: str, user: str, timeout_s: float) -> str: ...


class NullReader:
    name = "none"
    model_id = ""

    def complete(self, system: str, user: str, timeout_s: float) -> str:
        raise ReaderUnavailable("no reader configured (set NANSEN_LLM_URL or NANSEN_READER=stub)")


class StubReader:
    """Scriptable reader. `script` maps a substring-of-user-payload -> response,
    or pass a callable(user_json: dict) -> dict|str. Unmatched => `default`."""
    name = "stub"
    model_id = "stub-clerk-v1"

    def __init__(self, script: dict[str, Any] | Callable[[dict], Any] | None = None,
                 default: Any = None, fail: bool = False, latency_s: float = 0.0):
        self.script = script or {}
        self.default = default if default is not None else {
            "confidence": 0.9, "needs_human": False, "reason": "stub default", "extractions": [],
            "findings": []}
        self.fail = fail
        self.latency_s = latency_s
        self.calls: list[dict] = []

    def complete(self, system: str, user: str, timeout_s: float) -> str:
        self.calls.append({"system": system[:80], "user": user})
        if self.fail:
            raise ReaderUnavailable("stub configured to fail")
        if self.latency_s:
            import time
            time.sleep(self.latency_s)
        if callable(self.script):
            out = self.script(json.loads(user))
        else:
            out = next((v for k, v in self.script.items() if k in user), self.default)
        return out if isinstance(out, str) else json.dumps(out)


class HttpLLMReader:
    """OpenAI-compatible chat completions. Vendor-agnostic on purpose."""
    name = "http"

    def __init__(self, url: str = "", key: str = "", model: str = ""):
        self.url = (url or os.environ.get("NANSEN_LLM_URL", "")).rstrip("/")
        self.key = key or os.environ.get("NANSEN_LLM_KEY", "")
        self.model_id = model or os.environ.get("NANSEN_LLM_MODEL", "gpt-4o-mini")
        self.name = f"http:{self.model_id}"

    def complete(self, system: str, user: str, timeout_s: float) -> str:
        if not self.url:
            raise ReaderUnavailable("NANSEN_LLM_URL not set")
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise ReaderUnavailable(f"httpx missing: {exc}")
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        body = {"model": self.model_id, "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        try:
            r = httpx.post(f"{self.url}/chat/completions", json=body, headers=headers,
                           timeout=timeout_s)
        except httpx.HTTPError as exc:
            raise ReaderUnavailable(f"transport: {type(exc).__name__}")
        if r.status_code >= 400:
            raise ReaderUnavailable(f"HTTP {r.status_code}")
        try:
            return r.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as exc:
            raise ReaderUnavailable(f"malformed response: {type(exc).__name__}")


def default_reader() -> Reader:
    mode = os.environ.get("NANSEN_READER", "").lower()
    if mode == "stub":
        return StubReader()
    if mode == "none":
        return NullReader()
    if os.environ.get("NANSEN_LLM_URL"):
        return HttpLLMReader()
    return NullReader()
