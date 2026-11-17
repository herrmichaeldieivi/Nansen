"""Phase 3 — Pre-arrival agents (visa, finance, insurance, housing, travel)."""
from __future__ import annotations
import json
import re
import os
import uuid
from datetime import datetime, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent
from ..harness import Finding, Severity, harness_for
DATA = os.path.join(os.path.dirname(__file__), '..', 'data')
BLOCKED_AMOUNT = float(os.environ.get('NANSEN_BLOCKED_AMOUNT', '11904'))
BLOCKED_MONTHLY = float(os.environ.get('NANSEN_BLOCKED_MONTHLY', '992'))

def _load(name: str):
    with open(os.path.join(DATA, name)) as f:
        return json.load(f)

class ConsularRoutingAgent(BaseAgent):
    """Determine the correct German mission by residence (orchestrator §3).

    Harnessed (Build 4.7, shares `visa.dossier` with VisaAgent — mode "mission").
    The consular table decides the mission. The AI explains WHERE and WHY in
    plain words, citing the table entry id (`consular:<Residence>`); rule 7
    strips anything else. An explanation naming a mission that is not the
    entry's own (or, for exception cases, not on its `accepts` list) is
    emptied — the model never chooses the mission.
    """
    name = 'ConsularRoutingAgent'
    domain = 'visa'
    responsibilities = 'Assign embassy/consulate + route (incl. exception cases); AI explains the mission entry, citing it (advisory).'
    key_inputs = ('residence_country', 'nationality')
    key_outputs = ('mission', 'route', 'explanation', 'reading')
    integrations = ('Auswärtiges Amt data', 'Foreign Office advisories', 'harness:visa.dossier')
    failure_modes = ('outdated-info', 'multi-residency-confusion', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'visa.dossier'

    def _entry(self, residence: str):
        db = _load('consular_missions.json')
        entry = db['missions'].get(residence)
        known = entry is not None
        entry = entry or db['fallback']
        return db, entry, known

    def _voice(self, reading, entry_id: str, mission: str, accepts: list[str], db_missions: dict) -> tuple[str, str]:
        explanation = reading.explanation or ''
        if not explanation:
            return '', 'none'
        low = explanation.lower()
        # every mission name in the table that is NOT allowed for this entry.
        # Table cells can be compound ("German Consulate Mumbai / Embassy New Delhi (by jurisdiction)"):
        # split on '/' and strip parentheticals so each mission is matched on its own.
        import re as _re0

        def _names(cell: str):
            cell = _re0.sub(r'\(.*?\)', '', cell)
            for part in cell.split('/'):
                part = part.strip().lower()
                if part and not part.startswith('damascus closed') and not part.startswith('responsible german mission'):
                    yield part if part.startswith('german ') else f'german {part}' if part.startswith(('embassy', 'consulate')) else part
        allowed = set()
        for cell in [mission] + list(accepts):
            allowed |= set(_names(cell))
        others = set()
        for e in db_missions.values():
            for cell in [e.get('mission', '')] + list(e.get('accepts', [])):
                for n in _names(cell):
                    if n not in allowed:
                        others.add(n)
        # short forms: "embassy amman" / "consulate erbil"
        import re as _re

        def _forms(n):
            base = n.replace('german ', '')
            yield n
            yield base
            m = _re.match(r'(embassy|consulate)\s+([a-z ]+)', base)
            if m:
                yield f"{m.group(1)} {m.group(2).strip()}"
                yield f"{m.group(2).strip()} {m.group(1)}"
        allowed_words = set()
        for a in allowed:
            allowed_words |= set(a.replace('german ', '').split())
        for o in others:
            for form in _forms(o):
                if form and form in low:
                    return '', 'rejected:names_other_mission'
            # city-only mention of a foreign mission ("apply in New Delhi") when the city is not in our allowed set
            m = _re.match(r'(?:german )?(?:embassy|consulate)\s+([a-z ]+)', o)
            if m:
                city = m.group(1).strip()
                if city and city not in allowed_words and _re.search(r'\b' + _re.escape(city) + r'\b', low):
                    return '', 'rejected:names_other_mission'
        if reading.needs_human or not reading.cited_rules:
            return explanation, 'unverified'
        if entry_id not in reading.cited_rules:
            return explanation, 'unverified:does_not_cite_entry'
        return explanation, 'ok'

    def handle(self, ctx: AgentContext) -> AgentResult:
        residence = str(ctx.payload.get('residence_country', '') or (ctx.payload.get('profile') or {}).get('residence_country', ''))
        nationality = str(ctx.payload.get('nationality', '') or (ctx.payload.get('profile') or {}).get('nationality', ''))
        if not residence:
            return self.needs_input('Residence country required for mission routing.', ['residence_country'])
        db, entry, known = self._entry(residence)
        mission = entry.get('mission', db['fallback']['mission'])
        data = {'mission': mission, 'route': entry.get('route', 'in-person'), 'booking': entry.get('booking', ''), 'notes': entry.get('notes', ''), 'residence_country': residence, 'nationality': nationality, 'source': entry.get('source', db.get('source', '')), 'source_date': entry.get('source_date', db.get('source_date', '')), 'accepts': entry.get('accepts', [])}
        if residence == 'Syria' and (not ctx.payload.get('residence_override')):
            data['exception'] = f"Damascus unable to accept long-term applications — apply via: {', '.join(entry.get('accepts', ['nearest open mission']))}. Confirm jurisdiction before booking."
        entry_id = f"consular:{residence if known else 'fallback'}"
        data['entry_id'] = entry_id
        data['consular_version'] = db.get('version', 'unversioned')
        floor = []
        if not known:
            floor.append(Finding(code='MISSION_NOT_IN_TABLE', severity=Severity.WARN, document_ref='mission',
                                 message=f"no consular entry for residence '{residence}' — fallback: look up jurisdiction on auswaertiges-amt.de", confidence=1.0))
        if data.get('exception'):
            floor.append(Finding(code='MISSION_EXCEPTION_CASE', severity=Severity.INFO, document_ref='mission',
                                 message=data['exception'], confidence=1.0))
        payload = {'mode': 'mission', 'residence_country': residence, 'nationality': nationality,
                   'entry': {'id': entry_id, 'mission': mission, 'route': data['route'], 'booking': data['booking'],
                             'notes': data['notes'], 'accepts': data['accepts'], 'source': data['source'],
                             'source_date': data['source_date'], 'in_table': known},
                   'consular_version': data['consular_version']}
        reading = harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=[entry_id])
        explanation, status = self._voice(reading, entry_id, mission, data['accepts'], db['missions'])
        data['reading'] = {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
                           'needs_human': reading.needs_human, 'reason': reading.reason,
                           'findings': [f.model_dump(mode='json') for f in reading.findings],
                           'cited_rules': reading.cited_rules, 'uncited': reading.uncited,
                           'provenance': reading.provenance, 'confirmed': False}
        data['explanation'] = explanation
        data['explanation_status'] = status
        data['explanation_cites'] = reading.cited_rules if explanation else []
        tail = (f" [reader={reading.reader} conf={reading.confidence:.2f}" + (' NEEDS HUMAN' if reading.needs_human else '')
                + (f" expl={status}" if status != 'none' else '') + ']')
        return self.ok(f"Mission for {nationality or 'student'} resident in {residence}: {mission}.{tail}", data=data, next_events=['consulate.routed'])

class VisaAgent(BaseAgent):
    """Manage visa application: checklist, appointment, submit, track.

    Harnessed (Build 4.7, `visa.dossier` mode "dossier"). The checklist engine
    (floor) decides what is missing and whether the file may be submitted; the
    VISA approval gate decides whether anything is booked or submitted at all.
    The AI reads the uploaded visa documents (proposals), flags item mismatches,
    expiry risks, below-fact amounts and name mismatches, and explains what is
    still missing — quoting money facts VERBATIM from `money_facts.json` by fact
    id. An AI BLOCK cannot be cleared into a submit; an explanation stating an
    amount that is not in the facts is emptied.
    """
    name = 'VisaAgent'
    domain = 'visa'
    responsibilities = 'Visa file prep, appointment booking, status tracking; AI reads the dossier + explains gaps with verbatim money facts (advisory).'
    key_inputs = ('admission', 'finance_proof', 'insurance', 'mission')
    key_outputs = ('visa_case_id', 'visa_status', 'dossier', 'explanation', 'reading')
    integrations = ('Embassy portals', 'Auswärtiges Amt info', 'email', 'harness:visa.dossier')
    failure_modes = ('no-appointments', 'misfiled-documents', 'consulate-backlog', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'visa.dossier'
    sla_hours = 24.0 * 7 * 8
    CHECKLIST = ['Passport', 'AdmissionLetter', 'BlockedAccountProof', 'HealthInsurance', 'BiometricPhotos', 'VisaForms', 'CV_Motivation', 'APS_IF_REQUIRED']
    CHECKLIST_VERSION = '2026-09-AA'
    _MONEY_PURPOSES = ('BLOCKED_ACCOUNT_STUDY', 'VISA_FEE')
    _MAX_TEXT = 1500

    # ---------------- floor helpers ----------------
    def _facts(self, today: str | None) -> list[dict]:
        from ..core.policy import get_money_fact
        out = []
        for purpose in self._MONEY_PURPOSES:
            f = get_money_fact(purpose, today=today)
            out.append({'id': f"money:{purpose}@{f.get('_policy_version', '')}", 'purpose': purpose,
                        'amount': f.get('amount'), 'monthly': f.get('monthly'), 'currency': f.get('currency', 'EUR'),
                        'effective': f.get('effective', ''), 'source': f.get('source', ''), 'source_date': f.get('source_date', '')})
        return out

    @staticmethod
    def _amounts_in(text: str) -> set[str]:
        import re
        out = set()
        for m in re.finditer(r'(?:€|eur\s?)\s?([0-9][0-9.,]*)|([0-9][0-9.,]*)\s?(?:€|eur\b|euro)', text, flags=re.I):
            raw = (m.group(1) or m.group(2) or '').rstrip('.,')
            digits = re.sub(r'[^0-9]', '', raw)
            if len(digits) >= 2:
                out.add(digits.lstrip('0') or '0')
        return out

    def _dossier_voice(self, reading, item_ids: list[str], facts: list[dict]) -> tuple[str, str]:
        explanation = reading.explanation or ''
        if not explanation:
            return '', 'none'
        allowed = set()
        for f in facts:
            for v in (f.get('amount'), f.get('monthly')):
                if v is not None:
                    d = str(int(round(float(v))))
                    allowed.add(d)
                    allowed.add(str(float(v)).replace('.', '').rstrip('0') or d)
        found = self._amounts_in(explanation)
        rogue = [a for a in found if a not in allowed and a.rstrip('0') not in allowed]
        if rogue:
            return '', 'rejected:states_amount_not_in_facts'
        if reading.needs_human or not reading.cited_rules:
            return explanation, 'unverified'
        return explanation, 'ok'

    def _read_dossier(self, docs: list[dict], need: list[str], have: set, facts: list[dict], floor: list,
                      applicant: dict, today: str | None):
        item_ids = [c for c in self.CHECKLIST if c != 'APS_IF_REQUIRED'] + (['APS'] if 'APS' in need or 'APS' in have else [])
        payload = {'mode': 'dossier',
                   'checklist': {'version': self.CHECKLIST_VERSION, 'items': item_ids, 'missing': need, 'present': sorted(have)},
                   'applicant': {k: applicant.get(k) for k in ('full_name', 'nationality', 'planned_stay_until') if applicant.get(k)},
                   'documents': [{'ref': str(d.get('ref') or d.get('document_id') or d.get('type') or f'doc-{i}'),
                                  'for_item': d.get('for_item') or d.get('type'),
                                  'declared_type': d.get('type'),
                                  'text': str(d.get('content') or d.get('text') or '')[: self._MAX_TEXT]}
                                 for i, d in enumerate(docs)],
                   'money_facts': facts, 'today': today}
        citable = item_ids + [f['id'] for f in facts]
        return harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=citable), item_ids

    def handle(self, ctx: AgentContext) -> AgentResult:
        asked = {}
        # 5.1: the mission and the funding verdict are other chairs' decisions — ask them instead of guessing
        if not ctx.payload.get('mission') and (ctx.payload.get('residence_country') or (ctx.payload.get('applicant') or {}).get('residence_country')):
            m = ctx.ask('ConsularRoutingAgent', {'residence_country': ctx.payload.get('residence_country') or ctx.payload['applicant'].get('residence_country'),
                                                 'nationality': ctx.payload.get('nationality') or (ctx.payload.get('applicant') or {}).get('nationality', '')})
            if m.success and m.data.get('mission'):
                asked['mission'] = m.data['mission']; ctx.payload['mission'] = m.data['mission']
        if not ctx.payload.get('finance_proof') and ctx.payload.get('amount_provided') is not None:
            f = ctx.ask('FinanceAgent', {'amount_provided': ctx.payload['amount_provided'], 'type': ctx.payload.get('finance_type', 'BLOCKED_ACCOUNT')})
            asked['finance_status'] = (f.data or {}).get('status', 'UNKNOWN')
            if f.success and f.data.get('status') == 'CONFIRMED':
                ctx.payload['finance_proof'] = True
        missing = [k for k in ('admission', 'finance_proof') if not ctx.payload.get(k)]
        if missing and asked.get('finance_status') in ('INSUFFICIENT', 'PENDING'):
            return self.needs_input(f"Funding proof is {asked['finance_status']} (FinanceAgent) — the visa file cannot be booked yet.", ['finance_proof'], data={'asked': asked})
        if missing and (not ctx.payload.get('visa_case_id')):
            return self.needs_input('Visa prerequisites missing — CaseManager must pause pipeline here.', missing)
        case_id = ctx.payload.get('visa_case_id') or f'VISA-{uuid.uuid4().hex[:6].upper()}'
        docs = list(ctx.payload.get('documents') or [])
        declared_from_docs = {str(d.get('for_item') or d.get('type')) for d in docs if (d.get('for_item') or d.get('type'))}
        have_docs = set(ctx.payload.get('documents_submitted', []) or declared_from_docs or (['Passport', 'AdmissionLetter', 'BlockedAccountProof', 'HealthInsurance', 'BiometricPhotos', 'VisaForms'] if ctx.payload.get('admission') else []))
        need = [d for d in self.CHECKLIST if d not in have_docs and d != 'APS_IF_REQUIRED']
        if ctx.payload.get('aps_required') and 'APS' not in have_docs:
            need.append('APS')
        action = str(ctx.payload.get('action', 'book')).lower()
        simulate = str(ctx.payload.get('simulate', '')).lower()
        if simulate == 'no_slots' or ctx.payload.get('no_slots'):
            return self.blocked('No visa appointment slots available — retry + escalate.', data={'visa_case_id': case_id, 'visa_status': 'NO_SLOTS'})

        # ---- the eyes run for book / submit / review, on whatever documents were given ----
        dossier = None
        if action in ('book', 'submit', 'review'):
            facts = self._facts(ctx.payload.get('today'))
            floor = [Finding(code='DOSSIER_ITEM_MISSING', severity=Severity.BLOCK if action == 'submit' else Severity.WARN,
                             document_ref=item, message=f'checklist item {item} not provided', confidence=1.0) for item in need]
            reading, item_ids = self._read_dossier(docs, need, have_docs, facts, floor, ctx.payload.get('applicant') or {}, ctx.payload.get('today'))
            explanation, status = self._dossier_voice(reading, item_ids, facts)
            ai_blocks = [f for f in reading.findings if f.severity == Severity.BLOCK and f.code != 'DOSSIER_ITEM_MISSING']
            per_item = {}
            for f in reading.findings:
                per_item.setdefault(f.document_ref, []).append(f.model_dump(mode='json'))
            dossier = {'checklist_version': self.CHECKLIST_VERSION, 'items': item_ids, 'missing': need, 'present': sorted(have_docs),
                       'per_item': per_item, 'ai_blocking': [f.model_dump(mode='json') for f in ai_blocks],
                       'proposed': [{'ref': e.ref, 'detected_type': e.detected_type, 'holder_name': e.holder_name,
                                     'issuer': e.issuer, 'issue_date': e.issue_date} for e in reading.extractions],
                       'money_facts': facts,
                       'reading': {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
                                   'needs_human': reading.needs_human, 'reason': reading.reason,
                                   'cited_rules': reading.cited_rules, 'uncited': reading.uncited,
                                   'provenance': reading.provenance, 'confirmed': False},
                       'explanation': explanation, 'explanation_status': status,
                       'explanation_cites': reading.cited_rules if explanation else []}
            tail = (f" [reader={reading.reader} conf={reading.confidence:.2f}" + (' NEEDS HUMAN' if reading.needs_human else '')
                    + (f" ai_blocks={len(ai_blocks)}" if ai_blocks else '') + (f" expl={status}" if status != 'none' else '') + ']')
        else:
            tail = ''

        if action == 'review':
            return self.ok(f"Visa dossier review: {len(need)} missing.{tail}", data={'visa_case_id': case_id, 'dossier': dossier, 'checklist_missing': need})
        if action == 'book':
            data = {'visa_case_id': case_id, 'visa_status': 'APPOINTMENT_SCHEDULED', 'mission': ctx.payload.get('mission', ''), 'appointment_date': ctx.payload.get('appointment_date', '2026-08-20'), 'checklist_missing': need, 'checklist_version': self.CHECKLIST_VERSION, 'booking_notes': 'Demand can exceed capacity — check the official system regularly for new slots; never use agencies claiming special access.', 'dossier': dossier}
            extra = f" Still missing: {', '.join(need)}." if need else ' Checklist complete.'
            return self.ok(f"Visa appointment booked ({data['appointment_date']}) at {data['mission'] or 'mission'}.{extra}{tail}", data=data, next_events=['visa.appointment_booked'])
        if action == 'submit':
            if need:
                return self.blocked(f"Cannot submit visa: missing {', '.join(need)}.{tail}", data={'visa_case_id': case_id, 'visa_status': 'INCOMPLETE', 'missing': need, 'dossier': dossier})
            if dossier and dossier['ai_blocking']:
                # an AI BLOCK at/above threshold stops the submit for a human look — it is never silently cleared
                first = dossier['ai_blocking'][0]
                return self.blocked(f"Cannot submit visa: dossier check {first['code']} on {first['document_ref']} — {first['message']}{tail}",
                                    data={'visa_case_id': case_id, 'visa_status': 'INCOMPLETE', 'missing': [], 'dossier': dossier})
            data = {'visa_case_id': case_id, 'visa_status': 'SUBMITTED', 'submitted_at': datetime.now(timezone.utc).isoformat(), 'dossier': dossier}
            return self.ok(f'Visa {case_id} submitted.{tail}', data=data, next_events=['visa.submitted'])
        if action == 'poll':
            decision = str(ctx.payload.get('simulate_decision', 'GRANTED')).upper()
            data = {'visa_case_id': case_id, 'visa_status': decision, 'decision_date': datetime.now(timezone.utc).isoformat()}
            if decision == 'GRANTED':
                return self.ok(f'Visa {case_id} GRANTED.', data=data, next_events=['visa.granted'])
            return self.blocked(f"Visa {case_id} {decision}: {ctx.payload.get('refusal_reason', 'see refusal letter')}.", data=data)
        return self.ok(f"Visa {case_id}: action '{action}' recorded.", data={'visa_case_id': case_id})

from .narrate import Narrates


class FinanceAgent(Narrates, BaseAgent):
    """Track blocked account / funding; reminders (Sperrkonto ≈ €11,904/yr)."""
    name = 'FinanceAgent'
    domain = 'finance'
    responsibilities = 'Funding proof sufficiency (blocked account / sponsor / scholarship).'
    key_inputs = ('amount_provided', 'type')
    key_outputs = ('finance_status',)
    integrations = ('Fintiba/Expatrio APIs', 'manual entry')
    failure_modes = ('insufficient-deposit', 'expired-sponsorship')

    def handle(self, ctx: AgentContext) -> AgentResult:
        import json
        from datetime import date as _date
        ftype = str(ctx.payload.get('type', 'BLOCKED_ACCOUNT')).upper()
        provided = float(ctx.payload.get('amount_provided', 0) or 0)
        from ..core.policy import get_money_fact as _gmf
        fact = _gmf()
        required = float(os.environ.get('NANSEN_BLOCKED_AMOUNT', ctx.payload.get('amount_required', fact['amount'])) or fact['amount'])
        monthly = float(os.environ.get('NANSEN_BLOCKED_MONTHLY', fact.get('monthly', required / 12)))
        status = 'CONFIRMED' if provided >= required else 'INSUFFICIENT' if provided > 0 else 'PENDING'
        rec = {'finance_case_id': ctx.payload.get('finance_case_id') or f'FIN-{uuid.uuid4().hex[:6].upper()}', 'application_id': ctx.application_id, 'type': ftype, 'amount_required': required, 'amount_provided': provided, 'monthly': monthly, 'currency': fact.get('currency', 'EUR'), 'status': status, 'proof_docs': ctx.payload.get('proof_docs', []), 'fact': {'amount': fact['amount'], 'effective': fact['effective'], 'source': fact['source'], 'note': fact.get('note', '')}}
        money_id = f"money:{'BLOCKED_ACCOUNT_STUDY' if ftype == 'BLOCKED_ACCOUNT' else ftype}@{fact.get('_policy_version', '')}"
        if status == 'CONFIRMED':
            res = self.ok(f"Finance CONFIRMED: €{provided:,.0f} ≥ €{required:,.0f} required ({ftype}; fact {fact['effective']}, {fact['source']}).", data=rec, next_events=['finance.confirmed'])
            return self.narrated(ctx, res, 'finance', f"finance:{rec['finance_case_id']}", citable=[money_id])
        gap = required - provided
        r = self.ok(f'Finance {status}: €{provided:,.0f}/€{required:,.0f} (gap €{gap:,.0f}, €{monthly:.0f}/mo).', data={**rec, 'gap': gap}, next_events=['finance.pending'])
        r.success = status == 'PENDING'
        if status == 'INSUFFICIENT':
            r.next_events.append('escalation.required')
        return self.narrated(ctx, r, 'finance', f"finance:{rec['finance_case_id']}", citable=[money_id])

class InsuranceAgent(BaseAgent):
    """Ensure valid health insurance + M10 confirmation to university/embassy.

    Build 4.11: harnessed READS chair (`form.read`, mode `insurance`). New action `review`: the
    student uploads the insurer's confirmation / Mitgliedsbescheinigung / Befreiungsbescheinigung.
    The robot floor checks the DECLARED policy facts against `form_rules.json` (`insurance.*`):
    type accepted for enrolment, age vs the statutory student-rate limit, cover gap vs semester
    start / arrival, private cover without exemption. The AI reads the letter into `fields`
    (insurer, insured name, type, dates, SKV/M10 reference) and flags a different insured person,
    a type that differs from what was declared, a missing notification reference. The M10
    receipt is never produced by the model: it is what the insurer's notification returns.
    """
    name = 'InsuranceAgent'
    domain = 'insurance'
    responsibilities = 'Insurance validation + M10 notification.'
    key_inputs = ('age', 'insurance_docs')
    key_outputs = ('m10_receipt',)
    integrations = ('Public insurer systems', 'Fintiba API', 'M10 process')
    failure_modes = ('missing-insurance-at-enrolment', 'm10-delay')
    harnessed = True
    harness_task = 'form.read'

    def _insurance_floor(self, policy: dict, rules: list, facts: dict) -> list:
        from .case_voice import parse_day
        from .form_read import Finding, Severity, rule_by_key
        floor: list = []
        ref = str(policy.get('ref') or 'policy')
        itype = str(policy.get('insurance_type') or '').upper()
        acc = rule_by_key(rules, 'insurance.enrolment_accepted_types')
        if acc and itype:
            accepted = [str(x).upper() for x in (acc['value'] or [])]
            effective = 'PRIVATE_WITH_EXEMPTION' if (itype == 'PRIVATE' and policy.get('exemption_certificate')) else itype
            if effective not in accepted:
                floor.append(Finding(code='INSURANCE_TYPE_NOT_ACCEPTED', severity=Severity.BLOCK, document_ref=ref, confidence=1.0,
                                     message=f"declared cover '{itype}' is not accepted for enrolment ({acc['source']}, {acc['id']})"))
        exm = rule_by_key(rules, 'insurance.private_needs_exemption')
        if exm and exm['value'] and itype == 'PRIVATE' and not policy.get('exemption_certificate'):
            floor.append(Finding(code='INSURANCE_PRIVATE_NO_EXEMPTION', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                 message=f"private cover needs an exemption certificate for enrolment ({exm['source']}, {exm['id']})"))
        age_rule = rule_by_key(rules, 'insurance.statutory_age_limit')
        bd, ref_day = parse_day(facts.get('birthdate')), parse_day(facts.get('semester_start') or facts.get('today'))
        if age_rule and bd and ref_day and itype == 'STATUTORY':
            age = ref_day.year - bd.year - ((ref_day.month, ref_day.day) < (bd.month, bd.day))
            if age >= int(age_rule['value']):
                floor.append(Finding(code='INSURANCE_AGE_LIMIT', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                     message=f"age {age} at semester start: student rate ends at {age_rule['value']} ({age_rule['source']}, {age_rule['id']})"))
        cov = rule_by_key(rules, 'insurance.cover_from')
        start = parse_day(policy.get('start_date'))
        for label in ('arrival_date', 'semester_start'):
            need = parse_day(facts.get(label))
            if cov and start and need and start > need:
                floor.append(Finding(code='INSURANCE_COVER_GAP', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                     message=f"cover starts {policy['start_date']} after {label.replace('_', ' ')} {facts[label]} ({cov['id']})"))
                break
        if facts.get('full_name') and policy.get('insured_name') and policy['insured_name'].strip().lower() != facts['full_name'].strip().lower():
            floor.append(Finding(code='FORM_NAME_MISMATCH', severity=Severity.BLOCK, document_ref=ref, confidence=1.0,
                                 message=f"declared insured person '{policy['insured_name']}' is not the applicant"))
        return floor

    def _review(self, ctx: AgentContext) -> AgentResult:
        from .form_read import Severity, allowed_numbers, attach, form_voice, read_forms, record, rule_durations, rules_for
        docs = [d for d in (ctx.payload.get('documents') or []) if isinstance(d, dict)]
        policy = dict(ctx.payload.get('policy') or {})
        facts = dict(ctx.payload.get('facts') or {})
        today = ctx.payload.get('today')
        rules = rules_for('insurance.')
        floor = self._insurance_floor(policy, rules, {**facts, 'today': today})
        reading = read_forms(self.name, self.harness_task, 'insurance', docs, {**facts, 'declared_policy': policy}, rules, floor, today) if docs else None
        proposals, findings, ai_blocks = attach(reading, docs, floor)
        explanation, status = '', 'none'
        if reading is not None:
            nums = allowed_numbers([d.get('content') or d.get('text') for d in docs], policy, facts, [r['value'] for r in rules])
            dates = [today, facts.get('semester_start'), facts.get('arrival_date'), facts.get('birthdate'), policy.get('start_date'), policy.get('end_date')] \
                + [dt for d in docs for dt in re.findall(r'\d{4}-\d{2}-\d{2}', str(d.get('content') or ''))]
            explanation, status = form_voice(reading, anchor_ids=[r['id'] for r in rules] + [str(d.get('ref')) for d in docs], allowed_nums=nums, allowed_dates=dates,
                                             allowed_durations=rule_durations(rules, *[str(d.get('content') or '') for d in docs]))
        rec = record(reading, proposals, findings, ai_blocks, explanation, status, floor)
        blocking = [f"{f.document_ref}: {f.code}" for f in floor if f.severity == Severity.BLOCK] + [f"{b['document_ref']}: {b['code']}" for b in ai_blocks]
        data = {'reading': rec, 'policy': policy, 'blocking': blocking, 'enrolment_ready': not blocking,
                'rules_version': rules[0]['version'] if rules else 'missing', 'floor_findings': [f.model_dump(mode='json') for f in floor]}
        tail = (f" [reader={rec['reader']} conf={rec['confidence']:.2f}" + (' NEEDS HUMAN' if rec['needs_human'] else '') + (f" expl={status}" if status != 'none' else '') + ']') if reading is not None else ''
        return self.ok(f"Insurance review: {len(proposals)} proposal(s), {len(blocking)} blocking; enrolment-ready={not blocking}.{tail}", data=data, next_events=['insurance.reviewed'])

    def handle(self, ctx: AgentContext) -> AgentResult:
        if str(ctx.payload.get('action', '')).lower() == 'review':
            return self._review(ctx)
        docs = ctx.payload.get('insurance_docs') or ctx.payload.get('proof_docs') or []
        provider = ctx.payload.get('provider', 'TK (Techniker Krankenkasse)')
        if not docs and (not ctx.payload.get('policy_number')):
            return self.needs_input('No insurance proof — required for visa + enrolment (M10).', ['insurance_docs'])
        review = ctx.payload.get('review') if isinstance(ctx.payload.get('review'), dict) else None
        if review and review.get('blocking') and not ctx.payload.get('human_override'):
            return self.blocked(f"Cannot confirm insurance: review has blocking issues {review['blocking']} — a human must resolve or override.",
                                errors=list(review['blocking']), data={'blocking': review['blocking']})
        m10 = f'M10-{uuid.uuid4().hex[:8].upper()}'
        data = {'provider': provider, 'policy_start': ctx.payload.get('policy_start', '2026-10-01'), 'm10_receipt': m10, 'm10_sent_to': ctx.payload.get('university', 'university'), 'confirmed_at': datetime.now(timezone.utc).isoformat()}
        if review:
            data['review'] = {k: review.get(k) for k in ('reader', 'confidence', 'needs_human', 'explanation_status', 'rules_version', 'confirmed')}
        return self.ok(f'Insurance confirmed via {provider}; M10 {m10} sent to university.', data=data, next_events=['insurance.confirmed'])

class HousingAgent(BaseAgent):
    """Assist finding + securing accommodation (dorm / WG / apt).

    Build 4.10: harnessed READS chair (`form.read`, mode `lease`). New action `review`: the student
    uploads the Mietvertrag / Wohnungsgeberbestätigung; the robot floor checks the DECLARED lease
    facts against the versioned form rules (deposit cap § 551 BGB, tenant notice § 573c BGB,
    Anmeldung clause § 19 BMG, term vs semester) and the AI reads the contract text into field
    proposals, flags scam signals / a different tenant / a missing Anmeldung clause, and explains.
    Nothing is signed, paid or marked secured here — `secure` stays the student's declared act,
    and an AI BLOCK (different tenant) makes `secure` refuse until a human has looked.
    """
    name = 'HousingAgent'
    domain = 'housing'
    responsibilities = 'Search, apply (lotteries), track lease.'
    key_inputs = ('city', 'budget', 'preferences')
    key_outputs = ('options', 'housing_status')
    integrations = ('Studentenwerk systems', 'WG-Gesucht/private APIs')
    failure_modes = ('no-vacancies', 'contract-signing-issues')
    harnessed = True
    harness_task = 'form.read'

    def _lease_floor(self, lease: dict, rules: list, semester_start: str | None, applicant: dict) -> list:
        from .form_read import Finding, Severity, months_between, rule_by_key
        floor: list = []
        ref = str(lease.get('ref') or 'lease')
        cap = rule_by_key(rules, 'lease.deposit_cap')
        try:
            cold, dep = float(lease.get('rent_cold') or 0), float(lease.get('deposit') or 0)
        except (TypeError, ValueError):
            cold, dep = 0.0, 0.0
        if cap and cold > 0 and dep > cap['value'] * cold:
            floor.append(Finding(code='LEASE_DEPOSIT_EXCEEDS_CAP', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                 message=f"deposit {dep:g} > {cap['value']} x cold rent {cold:g} ({cap['source']}, {cap['id']})"))
        notice = rule_by_key(rules, 'lease.tenant_notice')
        try:
            np_ = float(lease.get('notice_period_months')) if lease.get('notice_period_months') not in (None, '') else None
        except (TypeError, ValueError):
            np_ = None
        if notice and np_ is not None and np_ > notice['value']:
            floor.append(Finding(code='LEASE_NOTICE_EXCEEDS_LAW', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                 message=f"tenant notice {np_:g} months > {notice['value']} ({notice['source']}, {notice['id']})"))
        anm = rule_by_key(rules, 'lease.anmeldung_confirmation')
        if anm and lease.get('anmeldung_ok') is False:
            floor.append(Finding(code='LEASE_NO_ANMELDUNG_CLAUSE', severity=Severity.BLOCK, document_ref=ref, confidence=1.0,
                                 message=f"contract excludes registration at this address — no Anmeldung possible ({anm['source']}, {anm['id']})"))
        if semester_start and lease.get('end_date'):
            m = months_between(semester_start, lease['end_date'])
            if m is not None and m < 6:
                floor.append(Finding(code='LEASE_TERM_ENDS_EARLY', severity=Severity.WARN, document_ref=ref, confidence=1.0,
                                     message=f"lease ends {lease['end_date']}, under 6 months after semester start {semester_start}"))
        if applicant.get('full_name') and lease.get('tenant') and lease['tenant'].strip().lower() != applicant['full_name'].strip().lower():
            floor.append(Finding(code='LEASE_TENANT_NAME_MISMATCH', severity=Severity.BLOCK, document_ref=ref, confidence=1.0,
                                 message=f"declared tenant '{lease['tenant']}' is not the applicant"))
        return floor

    def _review(self, ctx: AgentContext, city: str) -> AgentResult:
        from .form_read import allowed_numbers, attach, form_voice, read_forms, record, rule_durations, rules_for
        docs = [d for d in (ctx.payload.get('documents') or []) if isinstance(d, dict)]
        lease = dict(ctx.payload.get('lease') or {})
        applicant = dict(ctx.payload.get('applicant') or {})
        semester_start = ctx.payload.get('semester_start')
        today = ctx.payload.get('today')
        rules = rules_for('lease.')
        floor = self._lease_floor(lease, rules, semester_start, applicant)
        reading = None
        if docs:
            reading = read_forms(self.name, self.harness_task, 'lease', docs,
                                 {'applicant_name': applicant.get('full_name'), 'city': city, 'semester_start': semester_start, 'declared_lease': lease},
                                 rules, floor, today)
        proposals, findings, ai_blocks = attach(reading, docs, floor)
        explanation, status = '', 'none'
        if reading is not None:
            nums = allowed_numbers([d.get('content') or d.get('text') for d in docs], lease, [r['value'] for r in rules])
            dates = [semester_start, today, lease.get('start_date'), lease.get('end_date')] + [dt for d in docs for dt in re.findall(r'\d{4}-\d{2}-\d{2}', str(d.get('content') or ''))]
            explanation, status = form_voice(reading, anchor_ids=[r['id'] for r in rules], allowed_nums=nums, allowed_dates=dates, allowed_durations=rule_durations(rules, *[str(d.get('content') or '') for d in docs]))
        rec = record(reading, proposals, findings, ai_blocks, explanation, status, floor)
        floor_blocks = [f for f in floor if f.severity == Severity.BLOCK]
        blocking = [f"{f.document_ref}: {f.code}" for f in floor_blocks] + [f"{b['document_ref']}: {b['code']}" for b in ai_blocks]
        data = {'housing_case_id': ctx.payload.get('housing_case_id', ''), 'city': city, 'lease': lease, 'reading': rec,
                'rules_version': rules[0]['version'] if rules else 'missing', 'blocking': blocking,
                'securable': not blocking, 'floor_findings': [f.model_dump(mode='json') for f in floor]}
        tail = (f" [reader={rec['reader']} conf={rec['confidence']:.2f}" + (' NEEDS HUMAN' if rec['needs_human'] else '')
                + (f" expl={status}" if status != 'none' else '') + ']') if reading is not None else ''
        if blocking:
            return self.ok(f"Lease review: {len(blocking)} blocking issue(s) — {'; '.join(blocking)}. Not securable until a human resolves them.{tail}",
                           data=data, next_events=['housing.reviewed'])
        warns = [f['code'] for f in findings if f['severity'] == 'WARN']
        return self.ok(f"Lease review: no blocking issue{(', ' + str(len(warns)) + ' warning(s)') if warns else ''}. The student decides whether to sign.{tail}",
                       data=data, next_events=['housing.reviewed'])

    def handle(self, ctx: AgentContext) -> AgentResult:
        city = ctx.payload.get('city', 'Berlin')
        budget = float(ctx.payload.get('budget', 500) or 500)
        action = str(ctx.payload.get('action', 'search')).lower()
        if action == 'review':
            return self._review(ctx, city)
        if action == 'search':
            options = [{'id': 'DORM-1', 'type': 'DORM', 'provider': f'Studierendenwerk {city}', 'rent': min(350, budget), 'waitlist': 'lottery — apply early', 'anmeldung_ok': True}, {'id': 'WG-1', 'type': 'WG', 'provider': 'WG-Gesucht', 'rent': min(550, budget + 50), 'waitlist': 'direct contact', 'anmeldung_ok': True}, {'id': 'APT-1', 'type': 'APT', 'provider': 'Private', 'rent': min(850, budget + 350), 'waitlist': 'none', 'anmeldung_ok': True}]
            options = [o for o in options if o['rent'] <= budget + 100] or options[:1]
            case_id = f'HS-{uuid.uuid4().hex[:6].upper()}'
            return self.ok(f'{len(options)} housing options in {city} within ~€{budget:.0f}.', data={'options': options, 'housing_case_id': case_id}, next_events=['housing.options'])
        case_id = ctx.payload.get('housing_case_id') or f'HS-{uuid.uuid4().hex[:6].upper()}'
        rec = {'housing_case_id': case_id, 'user_id': ctx.user_id, 'city': city, 'type': ctx.payload.get('type', 'DORM'), 'status': 'SECURED' if action == 'secure' else 'APPLIED', 'provider': ctx.payload.get('provider', f'Studierendenwerk {city}'), 'contract_start': ctx.payload.get('contract_start', '2026-09-15')}
        if rec['status'] == 'SECURED':
            review = ctx.payload.get('review') if isinstance(ctx.payload.get('review'), dict) else None
            if review and review.get('blocking') and not ctx.payload.get('human_override'):
                return self.blocked(f"Cannot mark housing secured: lease review has blocking issues {review['blocking']} — a human must resolve or override.",
                                    errors=list(review['blocking']), data={'housing_case_id': case_id, 'blocking': review['blocking']})
            if review:
                rec['review'] = {k: review.get(k) for k in ('reader', 'confidence', 'needs_human', 'explanation_status', 'rules_version', 'confirmed')}
            return self.ok(f"Housing SECURED: {rec['type']} via {rec['provider']} from {rec['contract_start']} (Anmeldung-ready address).", data=rec, next_events=['housing.secured'])
        return self.ok(f"Housing application submitted ({rec['provider']}, {rec['type']}).", data=rec, next_events=['housing.applied'])

class TravelAgent(Narrates, BaseAgent):
    """Plan arrival logistics (flights, temporary stay) once visa is granted."""
    name = 'TravelAgent'
    domain = 'travel'
    responsibilities = 'Itinerary vs semester start + orientation.'
    key_inputs = ('visa_granted', 'semester_start')
    key_outputs = ('itinerary',)
    integrations = ('Skyscanner/flight APIs', 'hotel booking APIs')
    failure_modes = ('booking-cancellations', 'travel-restrictions')

    def handle(self, ctx: AgentContext) -> AgentResult:
        if not ctx.payload.get('visa_granted'):
            return self.needs_input('Visa must be granted before booking travel.', ['visa_granted'])
        sem = str(ctx.payload.get('semester_start', '2026-10-01'))
        origin = ctx.payload.get('origin', 'AMM')
        dest = ctx.payload.get('destination', 'BER')
        itin = {'flights': [f'{origin} → {dest} (arrive ~2–3 weeks before {sem})'], 'temp_stay': f"Hostel/temp WG in {ctx.payload.get('city', 'Berlin')} for first 14 nights", 'notes': 'Arrival buffer covers Anmeldung + enrolment + orientation.'}
        arrival = str(ctx.payload.get('arrival_date') or '')
        if arrival:
            itin['arrival_date'] = arrival
            if arrival > sem:
                itin['notes'] += f' WARNING: arrival {arrival} is after semester start {sem}.'
        res = self.ok(f'Itinerary planned: {origin}→{dest} ahead of semester {sem}.', data={'itinerary': itin}, next_events=['travel.planned'])
        return self.narrated(ctx, res, 'travel', f'itinerary:{origin}-{dest}-{sem}', facts={'semester_start': sem, 'origin': origin, 'destination': dest, 'arrival_date': arrival})
