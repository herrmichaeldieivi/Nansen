"""R-WRITE-POLICY: default-deny write path for user actors (WS1, delivers S2).

The spine already separates *propose* from *execute*, but before WS1 any owner or
delegate key could PATCH arbitrary dotted paths on `/case/{id}/mutate`. That
let a student forge the very facts the gates read (admission.status,
finance.status, insurance.m10_receipt, ...), which is B-01.

Fact classes (see `nansen/data/write_policy.json`):

  DECLARED   the student (or a granted delegate) supplies it; user-writable.
  ATTESTED   a named ``svc:*`` actor observed/verified it against a source.
  CONFIRMED  produced by the owner's approval flow and executed by a service.
  DERIVED    the spine computes it.
  SYSTEM     bookkeeping owned by the spine (version, events, ...).

This module only answers the *user* question: may this actor PATCH this path?
Service actors and internal APPROVE/EXECUTE mutations are governed by R-ACTOR,
R-COVER and R-LEDGER, so they are out of scope here. SYSTEM and DERIVED paths
are left to those rules as well, so existing ledger rejections keep their rule
identity instead of being masked by a policy error.

The policy is data, not code: edit `nansen/data/write_policy.json`.
"""
from __future__ import annotations

from .policy import get_write_policy

USER_WRITABLE_CLASSES = {"DECLARED"}


def _match(path: str, rules: dict) -> tuple[str | None, dict | None]:
    """Longest-prefix match. ``a.b.*`` matches ``a.b.c`` and ``a.b``."""
    best_key: str | None = None
    best_rule: dict | None = None
    for pattern, rule in rules.items():
        if pattern.endswith("*"):
            prefix = pattern[:-1].rstrip(".")
            if path == prefix or path.startswith(prefix + "."):
                ok = True
            else:
                ok = False
        else:
            ok = path == pattern
        if ok and (best_key is None or len(pattern) > len(best_key)):
            best_key, best_rule = pattern, rule
    return best_key, best_rule


def _actor_matches(actor: str, allowed: list[str]) -> bool:
    for entry in allowed:
        if entry == "*":
            return True
        if entry == "student" and actor.startswith("student:"):
            return True
        if entry == "delegate" and actor.startswith("delegate:"):
            return True
        if entry.startswith("svc:") and actor == entry:
            return True
    return False


def _confirmation_permits(path: str, actor: str, patch: dict | None) -> bool:
    """True when `path` is part of an owner's AI-reading confirmation.

    `confirm_form_reading` writes the reading and the fields the reader proposed
    in one mutation, as the owner (R-AI-ADVISORY insists the confirmation is the
    owner's own act). Such a write is legitimate, but it must stay narrow: only
    the reading block itself and the fields it actually proposed are allowed, so
    a confirmation cannot smuggle in an unrelated attested fact.
    """
    if not patch:
        return False
    section = path.split(".", 1)[0]
    reading = None
    for key, value in patch.items():
        if not key.startswith(section + ".") or not isinstance(value, dict):
            continue
        if key.rsplit(".", 1)[-1] not in ("reading",) and not key.endswith("_reading"):
            continue
        if value.get("confirmed") is True and value.get("confirmed_by") == actor:
            reading = value
            break
    if reading is None:
        return False
    leaf = path.split(".", 1)[1] if "." in path else ""
    if leaf == "reading" or leaf.endswith("_reading"):
        return True
    # the record container (e.g. residence.anmeldung <- residence.anmeldung_reading)
    if f"{section}.{leaf}_reading" in patch:
        return True
    proposed: dict = {}
    for entry in reading.get("proposed") or []:
        if isinstance(entry, dict):
            proposed.update(entry.get("fields") or {})
    return leaf in proposed


def check_write_policy(path: str, actor: str, current_value=None,
                       patch: dict | None = None) -> dict | None:
    """Return a rejection dict, or ``None`` when the write is permitted.

    A user actor may only create DECLARED facts. ATTESTED and CONFIRMED facts
    require a service actor (or the owner's AI-reading confirmation, checked by
    R-AI-ADVISORY); DERIVED and SYSTEM facts belong to the spine. Unknown paths
    are left to R-LEDGER and the invariant suite so those rules keep their own
    identity.
    """
    rules = get_write_policy().get("rules", {})
    key, rule = _match(path, rules)
    if rule is None:
        return None

    fact_class = (rule.get("class") or "").upper()
    if fact_class not in USER_WRITABLE_CLASSES:
        if fact_class in {"ATTESTED", "CONFIRMED"} and _confirmation_permits(path, actor, patch):
            return None
        return {
            "fact_class": fact_class,
            "message": (
                f"path '{path}' is {fact_class} and cannot be written by "
                f"'{actor}'; it is set by a service actor through an "
                f"approved flow"
            ),
        }

    if not _actor_matches(actor, rule.get("actors", [])):
        return {
            "fact_class": fact_class,
            "message": f"actor '{actor}' is not allowed to write DECLARED path '{path}'",
        }
    return None
