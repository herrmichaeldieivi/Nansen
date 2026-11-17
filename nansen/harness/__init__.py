"""Nansen AI harness — the leash every AI-assisted agent wears.

The bank metaphor (see docs/harness/README.md): the 31 agents are STAFF.
Staff may open envelopes, read, notice and doubt. Staff may NEVER open the
vault. The harness is the set of rules that makes that literally true in
code, so an agent can be as clever as we like without gaining keys:

  1. Robot floor      — the deterministic checklist ALWAYS runs. AI sits on
                        top of it and can only ADD findings, never remove.
  2. Reading, not     — model output is parsed into a typed `Reading` with a
     ruling             confidence score. It is a suggestion, never a fact.
  3. Doubt is a       — below `threshold` the agent must say "a human should
     first-class        look" (`needs_human`) instead of pretending.
     outcome
  4. Human confirms   — anything that MATTERS (grade, name, dates) becomes
                        truth only after `student:{id}` confirms it; the
                        spine enforces this (R-AI-ADVISORY), not the agent.
  5. Provenance in    — every reading carries model id, prompt version,
     ink                latency and confidence; the ledger records who said
                        what, and which human agreed.
  6. Degrade, never   — model down / no key / garbage output => the robot
     fail               floor result stands, flagged `reader: "none"`.
  7. Cite or be       — reads-and-explains chairs: an explanation may only
     silent              cite rule ids from the versioned table it was shown;
                        invented ids are stripped and the text marked unverified.

Nothing here imports the spine. The harness has no keys by construction.
"""
from __future__ import annotations

from .kernel import (Harness, HarnessConfig, Reading, Finding, Severity,
                     ReaderUnavailable, harness_for)
from .readers import Reader, NullReader, StubReader, HttpLLMReader, default_reader

__all__ = [
    "Harness", "HarnessConfig", "Reading", "Finding", "Severity",
    "ReaderUnavailable", "harness_for",
    "Reader", "NullReader", "StubReader", "HttpLLMReader", "default_reader",
]
