"""In-process event bus (stand-in for Kafka/Redis in production)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, Field


class Event(BaseModel):
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    ts: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Callable[[Event], None]]] = defaultdict(list)
        self.log: list[Event] = []

    def subscribe(self, event_name: str, handler: Callable[[Event], None]) -> None:
        self._subs[event_name].append(handler)

    def publish(self, event_name: str, payload: dict[str, Any] | None = None) -> Event:
        ev = Event(name=event_name, payload=payload or {})
        self.log.append(ev)
        for h in list(self._subs.get(event_name, [])):
            try:
                h(ev)
            except Exception:
                pass
        for h in list(self._subs.get("*", [])):
            try:
                h(ev)
            except Exception:
                pass
        return ev

    def events(self, name: str | None = None) -> list[Event]:
        return [e for e in self.log if name is None or e.name == name]
