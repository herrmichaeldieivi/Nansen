"""Phase 1 — Eligibility & preparation agents (§1–§2 of the report)."""
from __future__ import annotations
import re
import json
import os
from datetime import datetime, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent
from ..core.models import HZBCategory, RouteType
from ..harness import Finding, Severity, harness_for
DATA = os.path.join(os.path.dirname(__file__), '..', 'data')

def _load(name: str):
    with open(os.path.join(DATA, name)) as f:
        return json.load(f)

class QualificationAgent(BaseAgent):
    """Validate foreign certificates; query HZB status; recommend pathway.

    Inputs: certificate {country, year, title, gpa_percent, subjects}
    Outputs: HZB category (general / subject-restricted / Studienkolleg),
             pathway, APS flag. | Integrations: DAAD admission DB (anabin-based).
    Failure: unknown certificate, API failure, outdated rules.

    Harnessed (Build 4.4) — the first READS-AND-EXPLAINS chair. The rules
    engine below is the floor and is the ONLY thing that classifies. The AI
    (`qualification.read`) does two advisory jobs on top: read the certificate
    text (extraction: title/year/stream/grade as printed, flag declared-vs-
    printed differences) and explain the matched rule row to the student in
    plain language, citing the row id. The harness strips any id it was not
    shown (rule 7); the agent refuses any explanation that names a category
    other than the engine's. The category never comes from the model.
    """
    name = 'QualificationAgent'
    domain = 'eligibility'
    responsibilities = 'Validate foreign certificates; classify HZB; recommend route; AI reads certificate text + explains the cited rule (advisory).'
    key_inputs = ('certificate',)
    key_outputs = ('hzb_category', 'pathway', 'aps_required', 'explanation', 'reading')
    integrations = ('DAAD Admission DB (anabin-based)', 'in-house rules engine', 'harness:qualification.read')
    failure_modes = ('unknown-certificate', 'api-failure', 'outdated-rules', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'qualification.read'
    _CATEGORIES = ('DIRECT_GENERAL', 'SUBJECT_RESTRICTED', 'STUDIENKOLLEG', 'UNKNOWN')

    # ---------------- robot floor: the rules engine (unchanged logic) ----------------
    def _classify(self, cert: dict) -> dict:
        country = str(cert.get('country', '')).strip()
        title = str(cert.get('title', ''))
        gpa = float(cert.get('gpa_percent', 0) or 0)
        blob = _load('anabin_rules.json')
        rules, fallback = blob['rules'], blob['fallback']
        candidates = [r for r in rules if r['country'].lower() == country.lower()]
        match = next((r for r in candidates if r['title_contains'].lower() in title.lower()), None)
        matched_by = 'title'
        if match is None and candidates:
            match, matched_by = candidates[0], 'country-only'
        if match is None:
            return {'match': None, 'candidates': [], 'matched_by': 'none', 'rules_version': blob.get('rules_version', 'unversioned'),
                    'data': {'hzb_category': HZBCategory.UNKNOWN.value, 'pathway': fallback['pathway'], 'aps_required': False,
                             'date_checked': datetime.now(timezone.utc).isoformat(), 'needs_human_review': True}}
        category = HZBCategory(match['category'])
        min_gpa = float(match.get('min_gpa', 0) or 0)
        notes = ''
        if category == HZBCategory.SUBJECT_RESTRICTED and min_gpa and (gpa < min_gpa):
            category = HZBCategory.STUDIENKOLLEG
            notes = f'GPA {gpa}% below {min_gpa}% threshold → Studienkolleg route.'
        data = {'hzb_category': category.value, 'pathway': match['pathway'], 'aps_required': bool(match.get('aps_required', False)),
                'date_checked': datetime.now(timezone.utc).isoformat(), 'notes': notes,
                'rule_id': match['id'], 'rules_version': blob.get('rules_version', 'unversioned'),
                'rule_source': match.get('source', ''), 'rule_source_date': match.get('source_date', ''),
                'rule_illustrative': 'illustrative' in str(match.get('source', '')).lower()}
        return {'match': match, 'candidates': candidates, 'matched_by': matched_by,
                'rules_version': blob.get('rules_version', 'unversioned'), 'data': data}

    # ---------------- AI eyes + voice (advisory) ----------------
    def _read(self, cert: dict, floor_out: dict, floor: list):
        rows = [{k: r.get(k) for k in ('id', 'country', 'title_contains', 'category', 'pathway', 'min_gpa',
                                       'aps_required', 'requires_prior_study', 'prior_detail',
                                       'studienkolleg_alternative', 'source', 'source_date')}
                for r in floor_out['candidates']]
        payload = {'declared_certificate': {k: cert.get(k) for k in ('country', 'title', 'year', 'gpa_percent', 'subjects', 'stream')},
                   'certificate_text': str(cert.get('content') or cert.get('text') or '')[:4000],
                   'engine_result': {'matched_rule_id': floor_out['data'].get('rule_id'),
                                     'matched_by': floor_out['matched_by'],
                                     'category': floor_out['data']['hzb_category'],
                                     'notes': floor_out['data'].get('notes', '')},
                   'rule_rows': rows, 'rules_version': floor_out['rules_version']}
        return harness_for(self.name).read(self.harness_task, payload, floor=floor,
                                           citable=[r['id'] for r in rows])

    def handle(self, ctx: AgentContext) -> AgentResult:
        cert = ctx.payload.get('certificate')
        if not cert:
            return self.needs_input('Certificate details required.', ['certificate'])
        country, title = str(cert.get('country', '')).strip(), str(cert.get('title', ''))
        out = self._classify(cert)
        data = out['data']
        floor = []
        if out['matched_by'] == 'country-only':
            floor.append(Finding(code='RULE_MATCHED_BY_COUNTRY_ONLY', severity=Severity.WARN, document_ref='certificate',
                                 message=f"no rule title matched '{title}'; used the first {country} row ({data.get('rule_id')})",
                                 confidence=1.0))
        if data.get('rule_illustrative'):
            floor.append(Finding(code='RULE_ILLUSTRATIVE', severity=Severity.INFO, document_ref='certificate',
                                 message='this rule row is an illustrative extract — verify with anabin / uni-assist',
                                 confidence=1.0))
        reading = self._read(cert, out, floor)
        # ---- guardrails on the voice: the model may explain, never re-classify ----
        explanation, expl_status = reading.explanation, 'none'
        if explanation:
            expl_status = 'ok'
            engine_cat = data['hzb_category']
            others = [c for c in self._CATEGORIES if c != engine_cat and c.replace('_', ' ').lower() in explanation.replace('_', ' ').lower()]
            if others:
                expl_status = 'rejected:names_other_category'
                explanation = ''
            elif reading.needs_human or not reading.cited_rules:
                expl_status = 'unverified'
            elif data.get('rule_id') and data['rule_id'] not in reading.cited_rules:
                expl_status = 'unverified:does_not_cite_matched_rule'
        # ---- extraction: proposals only ----
        ex = reading.extractions[0] if reading.extractions else None
        proposed = {}
        if ex is not None:
            proposed = {k: getattr(ex, k) for k in ('detected_type', 'country', 'year', 'stream', 'grade', 'issuer', 'issue_date', 'subjects')
                        if getattr(ex, k) not in ('', None, [])}
        data['reading'] = {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
                           'needs_human': reading.needs_human, 'reason': reading.reason,
                           'proposed': proposed, 'confirmed': False,
                           'findings': [f.model_dump(mode='json') for f in reading.findings],
                           'cited_rules': reading.cited_rules, 'uncited': reading.uncited,
                           'provenance': reading.provenance}
        data['explanation'] = explanation
        data['explanation_status'] = expl_status
        data['explanation_cites'] = reading.cited_rules if explanation else []
        tail = (f" [reader={reading.reader} conf={reading.confidence:.2f}"
                + (' NEEDS HUMAN' if reading.needs_human else '') + (f" expl={expl_status}" if expl_status != 'none' else '') + ']')
        if out['match'] is None:
            return self.blocked(f'Unknown certificate ({country} — {title}); flagged for counsellor review.{tail}', data=data)
        category = data['hzb_category']
        return self.ok(f"HZB={category} for {country} ({title or 'certificate'}). {data['pathway']} {data.get('notes', '')}".strip() + tail,
                       data=data, next_events=['qualification.done'])

class ProgrammeDiscoveryAgent(BaseAgent):
    """Find suitable programmes matching profile; filter by prerequisites.

    Inputs: student profile (field, degree, language), qualification result.
    Outputs: ranked matching programmes (deadlines, portals).
    Integrations: university catalogs / DAAD course search.

    Harnessed (Build 4.6) — an EXPLAINS chair that ORDERS options. The floor is
    the deterministic filter over the active catalogue (JSON, CSV or XLSX —
    `nansen/core/catalogue.py`, versioned by content hash). It decides which
    programmes are on the shortlist and their scores. The AI (`programme.match`)
    may re-order the shortlist for THIS student, attach one-line fit reasons and
    gap warnings per programme, and explain its #1 — citing programme ids. It
    can never add a programme the filter excluded (rule 7 strips it), never
    change a score or a fact, and never select: the choice is the student's click.
    """
    name = 'ProgrammeDiscoveryAgent'
    domain = 'discovery'
    responsibilities = 'Match student profile to eligible programmes from a versioned catalogue (JSON/CSV/XLSX); AI ranks + explains the shortlist (advisory).'
    key_inputs = ('profile', 'hzb_category')
    key_outputs = ('programmes', 'catalogue_version', 'explanation', 'reading')
    integrations = ('University catalogs', 'DAAD course search', 'catalogue:json|csv|xlsx', 'harness:programme.match')
    failure_modes = ('incomplete-data', 'stale-cache', 'network-errors', 'catalogue-invalid', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'programme.match'
    _HZB_RANK = {'STUDIENKOLLEG': 0, 'SUBJECT_RESTRICTED': 1, 'DIRECT_GENERAL': 2, 'UNKNOWN': -1}
    _SHORTLIST = 5
    _AI_FIELDS = ('programme_id', 'university', 'faculty', 'degree', 'field_of_study', 'language', 'hzb_requirement',
                  'grade_requirement', 'subject_requirements', 'language_cert_required', 'application_route',
                  'vpd_required', 'deadline', 'international_deadline', 'tuition_fee', 'semester_fee', 'nc_required',
                  'special_tests', 'city', 'match_score', 'match_notes')

    # ---------------- robot floor: the filter (unchanged scoring) ----------------
    def _catalogue(self, ctx: AgentContext):
        from ..core import catalogue as C
        inline = ctx.payload.get('catalogue')
        if isinstance(inline, dict) and inline.get('bytes') is not None:
            data = inline['bytes']
            if isinstance(data, str):
                import base64
                data = base64.b64decode(data)
            return C.load_catalogue_bytes(data, name=str(inline.get('name', 'catalogue')), sheet=inline.get('sheet'))
        # SECURITY (B-01 agent layer): never open a filesystem path supplied in a
        # request payload. `/run` forwards payloads straight to agents, so a
        # `{"catalogue": {"path": "..."}}` field used to read arbitrary files.
        # Inline bytes are bounded to what the caller already sent; anything else
        # falls back to the server's active catalogue.
        return C.active()

    def _score(self, p: dict, field: str, degree: str, hzb: str, gpa: float) -> tuple[int, list[str]]:
        score, reasons = (100, [])
        if field and field not in p['field_of_study'].lower() and (p['field_of_study'].lower() not in field):
            score -= 60
            reasons.append('field mismatch')
        if degree and p['degree'] != degree:
            score -= 50
            reasons.append(f"degree {p['degree']}≠{degree}")
        if self._HZB_RANK.get(hzb, -1) < self._HZB_RANK.get(p.get('hzb_requirement', 'DIRECT_GENERAL'), 2):
            if hzb == 'STUDIENKOLLEG':
                score -= 40
                reasons.append('requires Studienkolleg first (conditional path)')
            elif hzb == 'SUBJECT_RESTRICTED':
                score -= 15
                reasons.append('subject-restricted HZB: verify subject match')
            else:
                score -= 70
                reasons.append('HZB unknown')
        if gpa < float(p.get('grade_requirement', 0) or 0):
            score -= 45
            reasons.append('below grade requirement')
        return score, reasons

    # ---------------- AI voice (advisory) ----------------
    def _read(self, top: list[dict], profile: dict, hzb: str, cat_version: str, floor: list, today: str | None):
        payload = {'profile': {k: profile.get(k) for k in ('field_of_interest', 'degree_level', 'gpa_percent', 'german_level', 'english_level') if k in profile},
                   'hzb_category': hzb,
                   'shortlist': [{k: p.get(k) for k in self._AI_FIELDS} for p in top],
                   'catalogue_version': cat_version,
                   'today': today}
        ids = [p['programme_id'] for p in top]
        return harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=ids)

    def handle(self, ctx: AgentContext) -> AgentResult:
        profile = ctx.payload.get('profile', {})
        field = str(profile.get('field_of_interest', '') or ctx.payload.get('field', '')).lower()
        degree = str(profile.get('degree_level', '') or ctx.payload.get('degree', 'BACHELOR')).upper()
        hzb = str(ctx.payload.get('hzb_category', 'DIRECT_GENERAL')).upper()
        gpa = float(profile.get('gpa_percent', 100) or 100)
        try:
            cat = self._catalogue(ctx)
        except Exception as exc:  # unreadable file, missing sheet, bad JSON
            return self.blocked(f'Catalogue unreadable: {type(exc).__name__}: {exc}', data={'programmes': [], 'catalogue_version': ''})
        floor = []
        if cat.rejected:
            floor.append(Finding(code='CATALOGUE_ROWS_REJECTED', severity=Severity.WARN, document_ref='catalogue',
                                 message=f'{len(cat.rejected)} row(s) failed validation and were excluded: '
                                         + '; '.join(f"row {r['row']}: {', '.join(r['problems'])}" for r in cat.rejected[:5]),
                                 confidence=1.0))
        if not cat.programmes:
            return self.blocked(f'Catalogue {cat.version} has no valid programmes.', data={'programmes': [], 'catalogue_version': cat.version,
                                                                                            'catalogue': cat.summary()})
        scored = []
        for p in cat.programmes:
            score, reasons = self._score(p, field, degree, hzb, gpa)
            scored.append({**p, 'match_score': score, 'match_notes': reasons})
        scored.sort(key=lambda x: (-x['match_score'], x['programme_id']))
        top = scored[:self._SHORTLIST]
        floor_order = [p['programme_id'] for p in top]
        strong = len([s for s in scored if s['match_score'] >= 60])
        if strong == 0:
            floor.append(Finding(code='NO_STRONG_MATCH', severity=Severity.WARN, document_ref='catalogue',
                                 message=f"no programme scores >= 60 for field='{field or 'any'}' degree={degree} hzb={hzb}", confidence=1.0))
        reading = self._read(top, profile, hzb, cat.version, floor, ctx.payload.get('today'))
        # ---- apply the voice, bounded: reorder only within the floor's shortlist ----
        ai_order = [i for i in reading.ranked if i in floor_order]
        if ai_order and not reading.needs_human:
            order = ai_order + [i for i in floor_order if i not in ai_order]
            ranked_by = 'ai'
        else:
            order = floor_order
            ranked_by = 'floor'
        by_id = {p['programme_id']: p for p in top}
        per_prog = {}
        for f in reading.findings:
            if f.document_ref in by_id and f.code.startswith('PROGRAMME_'):
                per_prog.setdefault(f.document_ref, []).append(f.model_dump(mode='json'))
        programmes = []
        for rank, pid in enumerate(order, start=1):
            p = dict(by_id[pid])
            p['rank'] = rank
            p['floor_rank'] = floor_order.index(pid) + 1
            p['ai_notes'] = per_prog.get(pid, [])
            programmes.append(p)
        explanation, status = reading.explanation, 'none'
        if explanation:
            status = 'ok'
            if reading.needs_human or not reading.cited_rules:
                status = 'unverified'
        data = {'programmes': programmes, 'total_catalog': len(cat.programmes), 'catalogue_version': cat.version,
                'catalogue': cat.summary(), 'ranked_by': ranked_by, 'floor_order': floor_order,
                'reading': {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
                            'needs_human': reading.needs_human, 'reason': reading.reason,
                            'findings': [f.model_dump(mode='json') for f in reading.findings],
                            'ranked': reading.ranked, 'cited_rules': reading.cited_rules, 'uncited': reading.uncited,
                            'provenance': reading.provenance, 'confirmed': False},
                'explanation': explanation, 'explanation_status': status,
                'explanation_cites': reading.cited_rules if explanation else []}
        tail = (f" [catalogue={cat.version} reader={reading.reader} conf={reading.confidence:.2f} ranked_by={ranked_by}"
                + (' NEEDS HUMAN' if reading.needs_human else '') + (f" expl={status}" if status != 'none' else '') + ']')
        return self.ok(f"Found {strong} strong matches; top: {programmes[0]['university']} — {programmes[0]['field_of_study']} ({programmes[0]['match_score']}).{tail}",
                       data=data, next_events=['programmes.discovered'])

class LanguageAgent(BaseAgent):
    """Determine required language tests; track certificates; plan prep.

    Inputs: target programme language requirement; student proficiency.
    Outputs: required certificates + deadlines; language status.

    Build 4.11: harnessed EXPLAINS chair (`language.explain`). The floor decides the status
    (READY / CONDITIONAL / PREPARATION_NEEDED) from the CEFR ladder, the programme's threshold and
    accepted certificates — now read from `language_rules.json` (and the catalogue row) instead of
    code constants — and sizes the plan with the planning rows. The AI only says what that means
    for this programme and which accepted certificate fits, citing the rule ids. Vetoes: naming a
    certificate that is not on the accepted list, a status the engine did not produce, "met" when
    the status is not READY, a duration that is not a planning number. Model unavailable ⇒ floor only.
    """
    name = 'LanguageAgent'
    domain = 'language'
    responsibilities = 'Language requirements, certificate tracking, prep planning.'
    key_inputs = ('programme', 'profile')
    key_outputs = ('required_certs', 'language_status', 'prep_plan')
    integrations = ('Test booking APIs', 'University requirements DB')
    failure_modes = ('missing-certificate', 'failed-test', 'mismatched-profile')
    _CEFR = {'NONE': 0, 'A1': 1, 'A2': 2, 'B1': 3, 'B2': 4, 'C1': 5, 'C2': 6}
    _STATUSES = ('READY', 'CONDITIONAL', 'PREPARATION_NEEDED')
    harnessed = True
    harness_task = 'language.explain'

    def _rules(self) -> dict:
        from ..core.policy import get_language_rules
        return {r['key']: r for r in get_language_rules()}

    def _voice(self, reading, status: str, accepted: list, rules: dict, prog: dict, allowed_dates, allowed_durations) -> tuple[str, str]:
        from .form_read import _DUR_PARTS, _WORDNUM
        from .case_voice import case_voice, durations_in
        text = reading.explanation or ''
        if not text:
            return '', 'none'
        low = text.lower()
        others = [s for s in self._STATUSES if s != status and s.lower().replace('_', ' ') in low.replace('_', ' ')]
        if others:
            return '', 'rejected:names_other_status'
        if status != 'READY' and re.search(r'\b(requirement|level|language)\b[^.;]{0,40}\b(is|are) (already )?(met|fulfilled|satisfied)\b', low):
            return '', 'rejected:claims_requirement_met'
        known = [str(k) for k in (rules.get('known_certificates', {}).get('value') or [])]
        acc_low = ' '.join(str(a) for a in accepted).lower()
        rogue = [k for k in known if re.search(r'(?<![a-z0-9])' + re.escape(k.lower()) + r'(?![a-z])', low) and k.lower() not in acc_low]
        if rogue:
            return '', 'rejected:names_unaccepted_certificate'
        masked = text
        for d in durations_in(text):
            m = _DUR_PARTS.match(d.strip())
            if m and (_WORDNUM.get(m.group(1).lower(), m.group(1)), m.group(2).lower()) in allowed_durations:
                masked = masked.replace(d, '[rule-duration]', 1)
        expl, st = case_voice(reading.model_copy(update={'explanation': masked}), anchor_id='', anchor_kind='rule', allowed_states=set(),
                              allowed_dates=allowed_dates, outcomes={'admitted': True, 'visa_granted': True, 'enrolled': True, 'rejected': True})
        if not expl:
            return expl, st
        if reading.needs_human or not reading.cited_rules:
            return text, 'unverified'
        anchors = [r['id'] for r in rules.values()] + ([f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
        if not any(a in reading.cited_rules for a in anchors):
            return text, 'unverified:does_not_cite_rule'
        return text, 'ok'

    def handle(self, ctx: AgentContext) -> AgentResult:
        from ..harness import Finding, Severity, harness_for
        prog = ctx.payload.get('programme') or {}
        prof = ctx.payload.get('profile') or {}
        rules = self._rules()
        ladder = dict((rules.get('cefr.ladder') or {}).get('value') or self._CEFR)
        lang = str(prog.get('language', 'GERMAN')).upper()
        lang_key = 'GERMAN' if lang == 'GERMAN' else 'ENGLISH'
        acc_rule = rules.get(f'accepted.{lang_key}') or {}
        thr_rule = rules.get(f'threshold.{lang_key}') or {}
        required = list(prog.get('language_cert_required', [])) or list(acc_rule.get('value') or (['TestDaF 4x4', 'DSH-2'] if lang == 'GERMAN' else ['IELTS 6.5', 'TOEFL 88']))
        threshold = str(prog.get('language_level_required') or thr_rule.get('value') or 'B2').upper()
        if lang == 'GERMAN':
            have_test, level, lang_name = prof.get('german_test'), str(prof.get('german_level', 'none')).upper(), 'German'
        else:
            have_test, level, lang_name = prof.get('english_test'), str(prof.get('english_level', 'none')).upper(), 'English'
        need_cefr = int(ladder.get(threshold, 4))
        gap = max(0, need_cefr - int(ladder.get(level, 0)))
        prep_w = int((rules.get('prep_weeks_per_level') or {}).get('value') or 12)
        lead_w = int((rules.get('booking_lead_weeks') or {}).get('value') or 12)
        deadline = prog.get('international_deadline') or prog.get('deadline') or 'deadline'
        if have_test:
            status, plan = ('READY', [f'Certificate on file: {have_test}. Attach to application.'])
        elif gap == 0:
            status, plan = ('CONDITIONAL', [f'{lang_name} level {level} meets threshold but no accepted certificate yet.', f"Book one of: {', '.join(required)} (aim ≥{lead_w} weeks before deadline).", 'Ask AdmissionRouteAgent about conditional admission pending language proof.'])
        else:
            weeks = gap * prep_w
            status, plan = ('PREPARATION_NEEDED', [f"{lang_name} {level} → need ~{need_cefr} ({('TestDaF/DSH' if lang == 'GERMAN' else 'IELTS/TOEFL')}). Gap ≈ {weeks} weeks intensive study.", f"Enrol in intensive course now; target exam date ≥{lead_w} weeks before {deadline}.", f"Accepted: {', '.join(required)}. Conditional admission may be possible — check programme rules."])
        cited_floor = [r['id'] for k, r in rules.items() if k in ('cefr.ladder', f'accepted.{lang_key}', f'threshold.{lang_key}', 'prep_weeks_per_level', 'booking_lead_weeks')]
        data = {'required_certs': required, 'language_status': status, 'current_level': level, 'prep_plan': plan, 'programme_language': lang,
                'threshold': threshold, 'gap_levels': gap, 'rules_cited': cited_floor,
                'rules_version': next(iter(rules.values()))['version'] if rules else 'missing'}
        # ---- AI eyes: explain only (opt-in via `explain`, default on when a programme id is known)
        if ctx.payload.get('explain', bool(prog.get('programme_id'))):
            floor: list = []
            if have_test and any(str(have_test).split()[0].lower() not in str(r).lower() for r in required) and not any(str(have_test).lower() in str(r).lower() or str(r).lower() in str(have_test).lower() for r in required):
                floor.append(Finding(code='LANGUAGE_CERT_NOT_ON_LIST', severity=Severity.WARN, document_ref='language', confidence=1.0,
                                     message=f"declared certificate '{have_test}' is not one of {required}"))
            rows = [{'id': r['id'], 'key': r['key'], 'value': r['value'], 'unit': r.get('unit', ''), 'source': r.get('source', ''), 'text': r.get('text', ''), 'illustrative': r.get('illustrative', False)} for r in rules.values()]
            citable = [r['id'] for r in rows] + ([f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
            payload = {'engine_result': {'status': status, 'level': level, 'test': have_test or '', 'threshold': threshold, 'accepted': required,
                                         'gap_levels': gap, 'prep_weeks': gap * prep_w, 'booking_lead_weeks': lead_w, 'deadline': deadline},
                       'programme': {k: prog.get(k) for k in ('programme_id', 'university', 'degree', 'language', 'conditional_language', 'international_deadline') if k in prog},
                       'rules': rows, 'citable_ids': citable}
            reading = harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=citable)
            allowed_dur = {(str(gap * prep_w), 'week'), (str(lead_w), 'week'), (str(prep_w), 'week')}
            explanation, est = self._voice(reading, status, required, rules, prog, [deadline], allowed_dur)
            data['reading'] = {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence, 'needs_human': reading.needs_human,
                               'reason': reading.reason, 'findings': [f.model_dump(mode='json') for f in reading.findings],
                               'cited_rules': reading.cited_rules, 'uncited': reading.uncited, 'provenance': reading.provenance,
                               'prompt_version': (reading.provenance or {}).get('prompt_version', ''), 'confirmed': False}
            data['explanation'], data['explanation_status'] = explanation, est
            data['explanation_cites'] = list(reading.cited_rules) if explanation else []
        return self.ok(f'Language status={status}: {lang_name} {level}, need one of {required}.', data=data, next_events=['language.assessed'])

class AdmissionRouteAgent(BaseAgent):
    """Decide application route (direct / uni-assist / hochschulstart / studienkolleg).

    Central decision service (§3 AdmissionRouteEngine): applies DAAD/
    Hochschulstart rules to qualification + programme + nationality.

    Harnessed (Build 4.5) — an EXPLAINS chair. The route engine is the floor
    and the ONLY thing that decides verdict / application_route / procedure /
    steps. The AI (`route.explain`) answers, in <=120 plain words, "why this
    route and not the obvious alternative, what first, what could change it",
    citing the engine's rule id. Rule 7 strips citations it was not shown; the
    agent vetoes any explanation naming a route other than the engine's. The
    ROUTE approval gate is untouched: the model never sees or signs it.
    """
    name = 'AdmissionRouteAgent'
    domain = 'routing'
    responsibilities = 'Select correct application pathway + first tasks; AI explains the engine decision, citing its rule id (advisory).'
    key_inputs = ('hzb_category', 'programme', 'profile')
    key_outputs = ('route', 'instructions', 'explanation', 'reading')
    integrations = ('DAAD rules', 'Hochschulstart info', 'University guidelines', 'harness:route.explain')
    failure_modes = ('conflicting-rules', 'route-misselection', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'route.explain'
    _ROUTES = ('DIRECT', 'UNI_ASSIST', 'HOCHSCHULSTART', 'STUDIENKOLLEG')
    _ROUTE_WORDS = {'DIRECT': ('direct route', 'directly', 'direct application', 'university portal', 'portal directly',
                               "university's portal", 'route=direct'),
                    'UNI_ASSIST': ('uni-assist', 'uni assist', 'uniassist', 'myassist'),
                    'HOCHSCHULSTART': ('hochschulstart', 'dosv'),
                    'STUDIENKOLLEG': ('studienkolleg', 'feststellungsprüfung', 'feststellungspruefung')}

    # ---------------- robot floor: the route engine (unchanged logic) ----------------
    def _decide(self, ctx: AgentContext):
        from ..core.route_engine import decide, from_hzb
        prog = ctx.payload.get('programme') or {}
        prof = ctx.payload.get('profile') or {}
        cert = ctx.payload.get('certificate')
        if cert:
            d = decide(country=cert.get('country', '') or prof.get('education_country', ''), qualification=cert.get('title', ''), graduation_year=cert.get('year'), school=cert.get('school', ''), subjects=cert.get('subjects', []), grades=cert.get('grades', {}), gpa_percent=float(cert.get('gpa_percent', prof.get('gpa_percent', 0)) or 0), national_exam=cert.get('national_exam', ''), previous_university_study=ctx.payload.get('previous_university_study') or prof.get('previous_university_study'), programme=prog, degree_type=str(prog.get('degree', '')), language=str(prog.get('language', '')))
        else:
            d = from_hzb(str(ctx.payload.get('hzb_category', 'UNKNOWN')), prog, prof, aps_required=bool(ctx.payload.get('aps_required', False)))
        return d, prog, prof

    def _steps(self, d, route, prog: dict, prof: dict) -> list[str]:
        steps = [f'Engine [{d.confidence} confidence, {d.source} {d.source_date}]: {d.reason}']
        steps += [f'Condition: {c}' for c in d.conditions]
        if route == RouteType.STUDIENKOLLEG:
            steps += ['Apply to a Studienkolleg (via uni-assist in most states).', 'Pass Feststellungsprüfung (T/W/M/G-Kurs per field).', 'Then re-enter pipeline with direct HZB.']
        elif route == RouteType.HOCHSCHULSTART:
            steps += ['Register on hochschulstart.de (DoSV/AntOn).', 'Non-EU via uni-assist pre-check where required, then Hochschulstart.', 'Track seat-allocation rounds; respect 15 July / 15 Jan cutoffs.']
        elif route == RouteType.DIRECT:
            steps += [f"Apply via {prog.get('university', 'university')} portal directly.", 'Upload docs + language cert; pay any handling fee.']
        else:
            steps += ['Create MyAssist account; select programme.', 'Upload certified docs + translations; pay uni-assist fee.']
            if prog.get('vpd_required'):
                steps.append('Programme needs VPD: request VPD first (≈4–6 weeks, valid 1 year), then apply to university before its deadline.')
        if any(('APS' in s for s in d.supporting_documents)):
            steps.append(f"APS certificate required ({prof.get('education_country', 'home country')}) — start APS now (8–12 weeks).")
        cert_rule = prog.get('certification') or {}
        if cert_rule:
            steps.append(f"University doc rule — digital upload: {cert_rule.get('digital_upload')}, certified copy at application: {cert_rule.get('certified_copy_at_application')}, original at enrolment: {cert_rule.get('original_at_enrolment')}.")
        return steps

    # ---------------- AI voice (advisory) ----------------
    def _citable(self, d, prog: dict) -> list[str]:
        ids = [d.rule_id] if d.rule_id else []
        if prog.get('programme_id'):
            ids.append(f"programme:{prog['programme_id']}")
        return ids

    def _read(self, d, route_value, steps: list[str], prog: dict, prof: dict, floor: list):
        payload = {'engine_decision': {'verdict': d.verdict.value, 'application_route': route_value, 'procedure': d.procedure,
                                       'rule_id': d.rule_id, 'reason': d.reason, 'conditions': list(d.conditions),
                                       'alternatives': list(d.alternatives), 'supporting_documents': list(d.supporting_documents),
                                       'confidence': d.confidence, 'source': d.source, 'source_date': d.source_date},
                   'programme_flags': {k: prog.get(k) for k in ('programme_id', 'university', 'field_of_study', 'degree', 'language',
                                                                'uni_assist', 'vpd_required', 'nc', 'deadline') if k in prog},
                   'profile': {'education_country': prof.get('education_country', '')},
                   'first_steps': steps,
                   'citable_ids': self._citable(d, prog)}
        return harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=self._citable(d, prog))

    def _voice(self, reading, route_value: str | None, d) -> tuple[str, str]:
        explanation = reading.explanation or ''
        if not explanation:
            return '', 'none'
        low = explanation.lower()
        others = [r for r in self._ROUTES if r != route_value and any(w in low for w in self._ROUTE_WORDS[r])]
        # the engine's own steps legitimately mention uni-assist for Studienkolleg / Hochschulstart pre-checks
        if route_value == 'STUDIENKOLLEG' and 'UNI_ASSIST' in others:
            others.remove('UNI_ASSIST')
        if route_value == 'HOCHSCHULSTART' and 'UNI_ASSIST' in others:
            others.remove('UNI_ASSIST')
        # an explanation is allowed to NAME the alternative it argues against
        # ("not the university portal") but not to RECOMMEND it. A recommendation
        # is a directive verb within a short window before the route word.
        import re as _re
        directive = r'(should|must|better to|instead|skip|rather|recommend\w*|go through|apply (?:via|through|on|directly)|use)'
        recommends_other = []
        for r in others:
            for w in self._ROUTE_WORDS[r]:
                if _re.search(directive + r'[^.;]{0,60}' + _re.escape(w), low) or _re.search(_re.escape(w) + r'[^.;]{0,40}(instead|is faster|is better|rather than)', low):
                    recommends_other.append(r)
                    break
        if recommends_other:
            return '', 'rejected:names_other_route'
        if reading.needs_human or not reading.cited_rules:
            return explanation, 'unverified'
        if d.rule_id and d.rule_id not in reading.cited_rules:
            return explanation, 'unverified:does_not_cite_decision_rule'
        return explanation, 'ok'

    def handle(self, ctx: AgentContext) -> AgentResult:
        """Decide via the explainable AdmissionRouteEngine (retrieves rules,
        never invents eligibility). Accepts a full `certificate` bundle or a
        prior `hzb_category` assessment. The model only narrates the result."""
        d, prog, prof = self._decide(ctx)
        floor = []
        if d.confidence == 'low':
            floor.append(Finding(code='ROUTE_LOW_CONFIDENCE', severity=Severity.WARN, document_ref='route',
                                 message=f'engine confidence low for rule {d.rule_id}: {d.reason}', confidence=1.0))
        if d.conditions:
            floor.append(Finding(code='ROUTE_HAS_CONDITIONS', severity=Severity.INFO, document_ref='route',
                                 message='; '.join(d.conditions)[:400], confidence=1.0))

        def _pack(reading, route_value):
            explanation, status = self._voice(reading, route_value, d)
            return {'reading': {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
                                'needs_human': reading.needs_human, 'reason': reading.reason,
                                'findings': [f.model_dump(mode='json') for f in reading.findings],
                                'cited_rules': reading.cited_rules, 'uncited': reading.uncited,
                                'provenance': reading.provenance, 'confirmed': False},
                    'explanation': explanation, 'explanation_status': status,
                    'explanation_cites': reading.cited_rules if explanation else []}, status

        if d.verdict.value == 'UNKNOWN_REQUIRES_REVIEW':
            reading = self._read(d, None, [], prog, prof, floor)
            extra, status = _pack(reading, None)
            return self.blocked(f'Route unknown — {d.reason}', data={'route': None, 'decision': d.model_dump(), **extra})
        if d.verdict.value == 'PRIOR_STUDY_REQUIRED':
            reading = self._read(d, None, d.conditions + d.alternatives, prog, prof, floor)
            extra, status = _pack(reading, None)
            return self.blocked(f"Prior university study required — {d.reason} Conditions: {'; '.join(d.conditions)}",
                                data={'route': None, 'decision': d.model_dump(), 'plan': d.conditions + d.alternatives, **extra})
        route = RouteType(d.application_route or 'UNI_ASSIST')
        steps = self._steps(d, route, prog, prof)
        reading = self._read(d, route.value, steps, prog, prof, floor)
        extra, status = _pack(reading, route.value)
        data = {'route': route.value, 'instructions': steps, 'programme_id': prog.get('programme_id'),
                'hzb_category': ctx.payload.get('hzb_category', d.verdict.value), 'decision': d.model_dump(),
                'alternatives': d.alternatives, **extra}
        tail = (f" [reader={reading.reader} conf={reading.confidence:.2f}" + (' NEEDS HUMAN' if reading.needs_human else '')
                + (f" expl={status}" if status != 'none' else '') + ']')
        return self.ok(f"Route={route.value} ({d.verdict.value}) for {prog.get('university', '?')} — {prog.get('field_of_study', '?')}.{tail}",
                       data=data, next_events=['route.decided', f'route.{route.value.lower()}'])

