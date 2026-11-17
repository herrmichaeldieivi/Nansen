"""Base agent contract for all Nansen atomic + orchestrator agents.

Every agent in the report (Section 2 atomic table + Section 3 orchestrators)
implements this interface: well-defined inputs, outputs, integrations,
failure modes, retries with backoff, structured logging and audit trail.
"""
from __future__ import annotations

import logging
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("nansen")


class AgentStatus(str, Enum):
    OK = "OK"
    NEEDS_INPUT = "NEEDS_INPUT"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_BLOCKED = "FAILED_BLOCKED"
    ESCALATED = "ESCALATED"


class AgentContext(BaseModel):
    """What every agent receives. `payload` carries agent-specific inputs.

    Build 5.1: `ctx.ask(callee, payload)` lets an agent ask another agent for a sub-answer — through the
    dispatcher (allow-listed edges, depth/fan-out limits, never Payment/Privacy, storeless, traced), never
    by reference. Without a dispatcher every ask is refused as NEEDS_INPUT; the caller's floor must work alone."""

    application_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str = "demo-user"
    payload: dict[str, Any] = Field(default_factory=dict)
    attempt: int = 1

    model_config = {"extra": "allow"}

    def ask(self, callee: str, payload: dict, caller: str | None = None) -> "AgentResult":
        from .dispatch import ask as _ask
        return _ask(self, caller or getattr(self, "agent_name", "?"), callee, payload)


class AgentResult(BaseModel):
    """What every agent returns."""

    success: bool = True
    status: AgentStatus = AgentStatus.OK
    agent: str = ""
    summary: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
    next_events: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    model_config = {"extra": "allow"}


class BaseAgent(ABC):
    """Abstract atomic agent. Subclasses implement `handle()` only."""

    # ---- identity (filled per agent, mirrors report tables) ----
    name: str = "BaseAgent"
    domain: str = "core"
    responsibilities: str = ""
    key_inputs: tuple[str, ...] = ()
    key_outputs: tuple[str, ...] = ()
    integrations: tuple[str, ...] = ()
    failure_modes: tuple[str, ...] = ()
    sla_hours: Optional[float] = None  # SLA for MonitoringAgent to watch

    max_retries: int = 3
    backoff_base_s: float = 0.2

    def __init__(self, event_bus: Any = None, store: Any = None,
                 notifier: Callable[[str, str], None] | None = None):
        self.bus = event_bus
        self.store = store
        self.notifier = notifier or (lambda title, msg: logger.info(f"[{self.name}] {title}: {msg}"))
        self.calls = 0
        self.errors_count = 0
        self.total_duration_ms = 0.0

    # -- template method -------------------------------------------------
    def run(self, ctx: AgentContext) -> AgentResult:
        start = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            ctx.attempt = attempt
            try:
                self.calls += 1
                ctx.agent_name = self.name                      # so ctx.ask knows the caller
                if getattr(ctx, "chain", None) is None:
                    ctx.chain = (self.name,)
                result = self.handle(ctx)
                result.agent = self.name
                from .dispatch import trace_of
                tr = trace_of(ctx)
                if tr and int(getattr(ctx, "depth", 0)) == 0:   # root call only: the whole tree, once
                    result.data = {**result.data, "calls": tr}
                result.duration_ms = (time.perf_counter() - start) * 1000
                self.total_duration_ms += result.duration_ms
                self._emit(result, ctx)
                self._audit(ctx, result, None)
                return result
            except Exception as exc:  # retryable wrapper
                last_err = exc
                self.errors_count += 1
                logger.warning(f"{self.name} attempt {attempt} failed: {exc}")
                if attempt < self.max_retries:
                    time.sleep(self.backoff_base_s * (2 ** (attempt - 1)))
        # exhausted retries
        dur = (time.perf_counter() - start) * 1000
        result = AgentResult(
            success=False, status=AgentStatus.FAILED_RETRYABLE, agent=self.name,
            summary=f"{self.name} failed after {self.max_retries} attempts: {last_err}",
            errors=[str(last_err)], next_events=["agent.failed"],
            duration_ms=dur,
        )
        self._emit(result, ctx)
        self._audit(ctx, result, last_err)
        return result

    @abstractmethod
    def handle(self, ctx: AgentContext) -> AgentResult:
        """Agent-specific logic. Raise on retryable infra failure."""
        ...

    # -- helpers ---------------------------------------------------------
    def ok(self, summary: str, data: dict | None = None,
           next_events: list[str] | None = None) -> AgentResult:
        return AgentResult(success=True, status=AgentStatus.OK, agent=self.name,
                           summary=summary, data=data or {},
                           next_events=next_events or [])

    def needs_input(self, summary: str, missing: list[str],
                    data: dict | None = None) -> AgentResult:
        d = dict(data or {}); d["missing"] = missing
        return AgentResult(success=False, status=AgentStatus.NEEDS_INPUT,
                           agent=self.name, summary=summary, data=d,
                           next_events=["case.input_required"])

    def blocked(self, summary: str, errors: list[str] | None = None,
                data: dict | None = None) -> AgentResult:
        return AgentResult(success=False, status=AgentStatus.FAILED_BLOCKED,
                           agent=self.name, summary=summary, data=data or {},
                           errors=errors or [summary],
                           next_events=["case.blocked", "escalation.required"])

    def require(self, ctx: AgentContext, *keys: str) -> dict[str, Any]:
        missing = [k for k in keys if k not in ctx.payload or ctx.payload[k] in (None, "")]
        if missing:
            raise _MissingInput(missing)
        return {k: ctx.payload[k] for k in keys}

    def _emit(self, result: AgentResult, ctx: AgentContext) -> None:
        if self.bus is None:
            return
        try:
            for ev in result.next_events:
                self.bus.publish(ev, {"agent": self.name,
                                      "application_id": ctx.application_id,
                                      "user_id": ctx.user_id,
                                      "summary": result.summary,
                                      "data": result.data})
            self.bus.publish("agent.completed", {"agent": self.name,
                                                 "success": result.success,
                                                 "status": result.status.value})
        except Exception as exc:
            logger.warning(f"{self.name} bus emit failed: {exc}")

    def _audit(self, ctx: AgentContext, result: AgentResult, err: Exception | None) -> None:
        if self.store is None:
            return
        try:
            self.store.append_audit({
                "ts": datetime.now(timezone.utc).isoformat(),
                "agent": self.name, "application_id": ctx.application_id,
                "user_id": ctx.user_id, "success": result.success,
                "status": result.status.value, "summary": result.summary[:500],
                "error": str(err) if err else "",
            })
        except Exception:
            pass

    def health(self) -> dict[str, Any]:
        avg = self.total_duration_ms / self.calls if self.calls else 0
        return {"agent": self.name, "calls": self.calls, "errors": self.errors_count,
                "avg_duration_ms": round(avg, 2)}


class _MissingInput(Exception):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(f"missing required inputs: {', '.join(missing)}")
