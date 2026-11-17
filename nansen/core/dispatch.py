"""Agent-to-agent calls (Build 5.1) — a switchboard, not a phone book.

The Atlas rule stands: *no agent holds a reference to another agent.* What an agent gets instead is
`ctx.ask(name, payload)`, which goes through this dispatcher. The dispatcher is the leash:

  1. **Allow-list.** `agent_graph.json` (versioned data) says who may ask whom. A missing edge is a refused call —
     the caller gets an `AgentResult(NEEDS_INPUT)` naming the edge, never an exception.
  2. **Never-callees.** PaymentAgent and PrivacyGDPRAgent cannot be called by any agent, ever. Money and consent
     are service-level acts behind a human approval; they are not side-effects of another chair's reasoning.
  3. **Depth and fan-out.** max_depth 3, max 8 sub-calls per root call. A cycle (A→B→A) is refused.
  4. **Storeless and side-effect-free.** Callees run with `store=None` and a *silent* bus — a sub-call may compute,
     never publish events or write. Only the ROOT agent's result reaches the service that writes to the case.
  5. **Provenance.** Every sub-call is recorded on the root context (`ctx.trace`) — callee, depth, status,
     duration, the callee's harness reader/confidence if it used one — and the service copies the trace into the
     ledger `basis.calls`. The ledger therefore shows the whole reasoning tree behind one event.
  6. **Inputs are explicit.** The callee sees ONLY the payload the caller hands it (plus the root's `state`, `today`,
     `narrate=False`). It cannot reach the caller's payload or the case.
  7. **AI stays advisory across the hop.** A callee's `reading` / `explanation` are proposals in the callee's output;
     the caller may *use* the callee's deterministic keys and may *quote* its explanation but a caller must never
     write a callee's proposal as a fact — the same R-AI-ADVISORY that governs services governs callers, because
     the caller's output reaches the case through the same `_apply`.

A call that would violate 1–3 is not an error: it returns a NEEDS_INPUT result naming the reason, so the caller
falls back to its own floor exactly as it does when a model is down.
"""
from __future__ import annotations

import time
from typing import Any

from .base import AgentContext, AgentResult, AgentStatus
from .policy import _load, _OVERRIDES

_GRAPH_FILE = "agent_graph.json"


def graph() -> dict:
    return _OVERRIDES.get("agent_graph") or _load(_GRAPH_FILE)


def may_call(caller: str, callee: str) -> tuple[bool, str]:
    g = graph()
    if callee in g.get("never_callees", []):
        return False, f"{callee} is never callable from another agent ({g.get('never_callees_note', '')[:80]}…)"
    allowed = g.get("edges", {}).get(caller)
    if allowed is None:
        return False, f"{caller} has no edges in agent_graph.json v{g.get('version')}"
    if callee not in allowed:
        return False, f"edge {caller} → {callee} is not in agent_graph.json v{g.get('version')}"
    return True, ""


class _SilentBus:
    """Sub-calls compute; they do not publish."""
    def publish(self, *_a, **_k):
        return None


class Dispatcher:
    """Bound to one root call. Passed to agents as `ctx.dispatcher`; agents use `ctx.ask(...)`."""

    def __init__(self, registry: dict[str, type], root_ctx: AgentContext, root_agent: str):
        self.registry = registry
        self.root_ctx = root_ctx
        self.root_agent = root_agent
        self.trace: list[dict] = []
        g = graph()
        self.max_depth = int((g.get("limits") or {}).get("max_depth", 3))
        self.max_calls = int((g.get("limits") or {}).get("max_calls_per_root", 8))
        self.graph_version = g.get("version", "unversioned")

    def ask(self, caller: str, callee: str, payload: dict, *, depth: int, chain: tuple[str, ...]) -> AgentResult:
        t0 = time.perf_counter()
        entry = {"caller": caller, "callee": callee, "depth": depth, "status": "", "refused": "", "ms": 0.0}
        self.trace.append(entry)

        def refuse(why: str) -> AgentResult:
            entry["status"] = "REFUSED"; entry["refused"] = why; entry["ms"] = round((time.perf_counter() - t0) * 1000, 2)
            return AgentResult(success=False, status=AgentStatus.NEEDS_INPUT, agent=callee,
                               summary=f"call {caller} → {callee} refused: {why}", data={"missing": [f"call:{callee}"], "refused": why})

        ok, why = may_call(caller, callee)
        if not ok:
            return refuse(why)
        if callee not in self.registry:
            return refuse(f"unknown agent {callee}")
        if depth > self.max_depth:
            return refuse(f"depth {depth} exceeds max_depth {self.max_depth}")
        if callee in chain:
            return refuse(f"cycle: {' → '.join(chain + (callee,))}")
        if sum(1 for e in self.trace if not e["refused"]) > self.max_calls:
            return refuse(f"more than {self.max_calls} sub-calls for one root call")

        sub_payload = {**payload, "state": payload.get("state", self.root_ctx.payload.get("state", "")),
                       "today": payload.get("today", self.root_ctx.payload.get("today")), "narrate": False}
        sub_ctx = AgentContext(application_id=self.root_ctx.application_id, user_id=self.root_ctx.user_id, payload=sub_payload)
        sub_ctx.dispatcher = self                       # type: ignore[attr-defined]
        sub_ctx.depth = depth                           # type: ignore[attr-defined]
        sub_ctx.chain = chain + (callee,)               # type: ignore[attr-defined]
        agent = self.registry[callee](event_bus=_SilentBus(), store=None)
        res = agent.run(sub_ctx)
        entry["status"] = res.status.value
        entry["ms"] = round((time.perf_counter() - t0) * 1000, 2)
        rd = (res.data or {}).get("reading") or (res.data or {}).get("narration") or {}
        if isinstance(rd, dict) and rd.get("reader"):
            entry["reader"] = rd.get("reader"); entry["confidence"] = rd.get("confidence"); entry["needs_human"] = rd.get("needs_human")
        entry["keys"] = sorted(k for k in (res.data or {}).keys() if k not in ("reading", "narration", "explanation"))[:12]
        return res

    def summary(self) -> dict:
        calls = [e for e in self.trace if not e["refused"]]
        return {"graph_version": self.graph_version, "calls": len(calls), "refused": len(self.trace) - len(calls),
                "max_depth": max((e["depth"] for e in calls), default=0),
                "needs_human": any(e.get("needs_human") for e in calls), "trace": self.trace}


def ask(ctx: AgentContext, caller: str, callee: str, payload: dict) -> AgentResult:
    """What `ctx.ask(...)` resolves to. Without a dispatcher (agent run bare, e.g. in old tests) every call is
    refused the same way a missing edge is — the caller must have a floor that works alone."""
    d = getattr(ctx, "dispatcher", None)
    if d is None:
        return AgentResult(success=False, status=AgentStatus.NEEDS_INPUT, agent=callee,
                           summary=f"call {caller} → {callee} refused: no dispatcher on this context",
                           data={"missing": [f"call:{callee}"], "refused": "no dispatcher"})
    depth = int(getattr(ctx, "depth", 0)) + 1
    chain = tuple(getattr(ctx, "chain", (caller,)))
    if not chain:
        chain = (caller,)
    return d.ask(caller, callee, payload, depth=depth, chain=chain)


def trace_of(ctx: AgentContext) -> dict | None:
    d = getattr(ctx, "dispatcher", None)
    return d.summary() if d is not None and d.trace else None
