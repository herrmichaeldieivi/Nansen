"""Phase-12 application preflight validation.

Bundle keys: profile, certificate, hzb_category, programme, route,
documents (vault dicts), translations, fee_paid, vpd_id, final_deadline,
language (dict: status/have_test), today (YYYY-MM-DD, default today).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

from .clock import today as clock_today

Check = tuple[str, str, Callable[[dict], tuple[bool, str, bool]]]
# (section, name, fn) -> (ok, detail, is_warning)


def _ok(detail: str = "") -> tuple[bool, str, bool]:
    return True, detail, False


def _fail(detail: str) -> tuple[bool, str, bool]:
    return False, detail, False


def _warn(detail: str) -> tuple[bool, str, bool]:
    return True, detail, True


def _ident(b: dict) -> tuple[bool, str, bool]:
    p = b.get("profile", {})
    docs = [d for d in b.get("documents", []) if isinstance(d, dict) and d.get("type") == "Passport"]
    if not docs:
        return _fail("no passport in vault")
    holder = str(docs[0].get("holder_name", p.get("full_name", ""))).lower()
    want = str(p.get("full_name", "")).lower()
    if want and holder and holder != want:
        return _fail(f"name mismatch: passport '{docs[0].get('holder_name')}' vs profile '{p.get('full_name')}'")
    return _ok("name consistent")


def _dob(b: dict) -> tuple[bool, str, bool]:
    return _ok("") if b.get("profile", {}).get("birthdate") else _fail("date of birth missing")


def _passport_expiry(b: dict) -> tuple[bool, str, bool]:
    for d in b.get("documents", []):
        if isinstance(d, dict) and d.get("type") == "Passport" and d.get("expiry_date"):
            try:
                exp = date.fromisoformat(d["expiry_date"])
                if exp < clock_today():
                    return _fail("passport expired")
                return _ok(f"valid until {exp}")
            except ValueError:
                return _warn("passport expiry unparseable")
    return _warn("passport expiry not recorded")


def _contact(b: dict) -> tuple[bool, str, bool]:
    p = b.get("profile", {})
    if not p.get("email"):
        return _fail("no contact email")
    return _ok(p["email"])


def _hzb(b: dict) -> tuple[bool, str, bool]:
    h = str(b.get("hzb_category", "UNKNOWN")).upper()
    if h in ("", "UNKNOWN"):
        return _fail("HZB not assessed")
    return _ok(h)


def _transcript(b: dict) -> tuple[bool, str, bool]:
    types = {d.get("type") for d in b.get("documents", []) if isinstance(d, dict)}
    if "Transcript" not in types or "DegreeCertificate" not in types:
        return _fail(f"need DegreeCertificate + Transcript; have {sorted(types)}")
    return _ok("certificate + transcript present")


def _lang(b: dict) -> tuple[bool, str, bool]:
    prog, lang = b.get("programme", {}), b.get("language", {})
    if lang.get("status") == "READY":
        return _ok(lang.get("have_test", "certificate on file"))
    if prog.get("conditional_language"):
        return _warn("conditional admission path — confirm programme allows late proof")
    return _fail(f"language not ready ({lang.get('status', 'unknown')}); need one of {prog.get('language_cert_required', [])}")


def _prog(b: dict) -> tuple[bool, str, bool]:
    p = b.get("programme", {})
    if not p.get("programme_id"):
        return _fail("no programme selected")
    return _ok(f"{p.get('university')} — {p.get('field_of_study')}")


def _route_match(b: dict) -> tuple[bool, str, bool]:
    route = str(b.get("route", "")).upper()
    want = str(b.get("programme", {}).get("application_route", "UNI_ASSIST")).upper()
    if route == "STUDIENKOLLEG":
        return _ok("studienkolleg path")
    if want == "HOCHSCHULSTART" and route != "HOCHSCHULSTART":
        return _fail("programme needs HOCHSCHULSTART route")
    if want == "DIRECT" and route not in ("DIRECT",):
        return _fail("programme needs DIRECT route")
    if want == "UNI_ASSIST" and route not in ("UNI_ASSIST",):
        return _fail("programme needs UNI_ASSIST route")
    return _ok(f"{route} matches")


def _fee(b: dict) -> tuple[bool, str, bool]:
    if b.get("route") in ("UNI_ASSIST", "STUDIENKOLLEG") and not b.get("fee_paid"):
        return _fail("uni-assist fee not confirmed (processing won't start)")
    return _ok("fee ok / n/a")


def _vpd(b: dict) -> tuple[bool, str, bool]:
    # VPD is obtained DURING the submission phase (via uni-assist), so the
    # submission-start preflight must not demand it; only the university-
    # application gate does. Default True preserves standalone strictness.
    if b.get("programme", {}).get("vpd_required") and not b.get("vpd_id") \
            and b.get("for_university_application", True):
        return _fail("programme requires VPD before university application")
    return _ok("vpd ok / n/a")


def _deadline(b: dict) -> tuple[bool, str, bool]:
    dl = b.get("final_deadline", "")
    if not dl:
        return _fail("no deadline on record")
    try:
        d = date.fromisoformat(dl)
    except ValueError:
        return _fail(f"deadline unparseable: {dl}")
    today = date.fromisoformat(b.get("today", clock_today().isoformat()))
    if d < today:
        return _fail(f"deadline {dl} already passed")
    if (d - today).days <= 14:
        return _warn(f"deadline {dl} within 14 days — submit now")
    return _ok(dl)


def _pairs(b: dict) -> tuple[bool, str, bool]:
    bad = [d.get("type") for d in b.get("documents", [])
           if isinstance(d, dict) and d.get("needs_translation") and not d.get("translation_id")]
    if bad:
        return _fail(f"translation pending: {bad}")
    return _ok("originals + translations paired")


def _certified(b: dict) -> tuple[bool, str, bool]:
    need = str(b.get("programme", {}).get("certification", {}).get("translation", "")).lower()
    if need == "certified":
        for t in b.get("translations", []):
            if isinstance(t, dict) and not t.get("certified"):
                return _fail(f"non-certified translation: {t.get('type')}")
    return _ok("certification ok")


def _readable(b: dict) -> tuple[bool, str, bool]:
    bad = [d.get("type") for d in b.get("documents", [])
           if isinstance(d, dict) and not (d.get("file_url") and d.get("checksum"))]
    if bad:
        return _fail(f"unreadable/incomplete files: {bad}")
    return _ok("all files readable")


CHECKS: list[Check] = [
    ("Identity", "name_matches_passport", _ident),
    ("Identity", "dob_present", _dob),
    ("Identity", "passport_validity", _passport_expiry),
    ("Identity", "contact", _contact),
    ("Academic", "hzb_assessed", _hzb),
    ("Academic", "certificate_transcript", _transcript),
    ("Language", "language_ready", _lang),
    ("Application", "programme_selected", _prog),
    ("Application", "route_matches_programme", _route_match),
    ("Application", "fee_ready", _fee),
    ("Application", "vpd_if_required", _vpd),
    ("Application", "deadline_valid", _deadline),
    ("Files", "original_plus_translation", _pairs),
    ("Files", "certification", _certified),
    ("Files", "readable", _readable),
]


def run_preflight(bundle: dict[str, Any]) -> dict[str, Any]:
    failures, warnings = [], []
    for section, name, fn in CHECKS:
        try:
            ok, detail, is_warn = fn(bundle)
        except Exception as exc:  # a crashing check is itself a finding
            ok, detail, is_warn = False, f"check error: {exc}", False
        entry = {"section": section, "check": name, "detail": detail}
        if not ok:
            failures.append(entry)
        elif is_warn:
            warnings.append(entry)
    return {"passed": not failures, "failures": failures, "warnings": warnings,
            "checked": len(CHECKS)}
