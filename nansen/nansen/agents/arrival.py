"""Phase 4 — Arrival, enrolment & orientation agents."""
from __future__ import annotations
import re
import uuid
from datetime import datetime, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent

class AnmeldungAgent(BaseAgent):
    """Guide address registration at Bürgeramt (1–2 weeks after move-in).

    Build 4.10: harnessed READS chair (`form.read`, mode `anmeldung`). Two extra things around the
    unchanged registration step: (1) `prefill` — a form draft built ONLY from confirmed case facts
    (name, birthdate, nationality, secured address, move-in date) plus the versioned rules (14-day
    deadline § 17 BMG, documents to bring) — deterministic, no model; (2) `review` — the student
    uploads the Meldebescheinigung (or the filled form) and the AI reads it into field proposals and
    compares them with the case facts (FORM_FIELD_MISMATCH WARN / FORM_NAME_MISMATCH BLOCK). The
    certificate number and date stay whatever the office issued; the AI proposes, the student confirms.
    """
    name = 'AnmeldungAgent'
    domain = 'arrival'
    responsibilities = 'Bürgeramt booking + Meldebescheinigung.'
    key_inputs = ('housing_secured', 'move_in_date')
    key_outputs = ('melderegistration',)
    integrations = ("City residents' office info", 'appointment portals')
    failure_modes = ('no-appointment-slots', 'missing-documents')
    harnessed = True
    harness_task = 'form.read'

    def _prefill(self, ctx: AgentContext) -> AgentResult:
        from .form_read import Finding, Severity, plus_days, rule_by_key, rules_for
        facts = dict(ctx.payload.get('facts') or {})
        rules = rules_for('anmeldung.')
        dl = rule_by_key(rules, 'anmeldung.deadline_days')
        docs = rule_by_key(rules, 'anmeldung.documents')
        move_in = ctx.payload.get('move_in_date') or facts.get('move_in_date')
        form = {'family_name': facts.get('family_name', ''), 'given_names': facts.get('given_names', ''), 'birthdate': facts.get('birthdate', ''),
                'nationality': facts.get('nationality', ''), 'address': facts.get('address', ''), 'move_in_date': move_in or '',
                'landlord': facts.get('landlord', ''), 'previous_address': facts.get('previous_address', 'abroad')}
        missing = [k for k, v in form.items() if not v and k != 'previous_address']
        deadline = plus_days(move_in, int(dl['value'])) if (dl and move_in) else None
        floor: list = []
        today = ctx.payload.get('today')
        if deadline and today and str(today)[:10] > deadline:
            floor.append(Finding(code='ANMELDUNG_DEADLINE_PASSED', severity=Severity.WARN, document_ref='form', confidence=1.0,
                                 message=f"registration deadline {deadline} ({dl['source']}, {dl['id']}) has passed"))
        data = {'form': form, 'missing_fields': missing, 'deadline': deadline, 'bring': list(docs['value']) if docs else [],
                'rules_cited': [r['id'] for r in (dl, docs) if r], 'rules_version': rules[0]['version'] if rules else 'missing',
                'floor_findings': [f.model_dump(mode='json') for f in floor], 'source': 'confirmed case facts only — no model'}
        if missing:
            return self.needs_input(f"Anmeldung form pre-filled from case facts; missing {missing}.", missing, data=data)
        return self.ok(f"Anmeldung form pre-filled from case facts; register by {deadline or 'n/a'} ({dl['source'] if dl else ''}).", data=data, next_events=['anmeldung.prefilled'])

    def _review(self, ctx: AgentContext) -> AgentResult:
        from .form_read import Finding, Severity, allowed_numbers, attach, form_voice, read_forms, record, rule_durations, rules_for
        docs = [d for d in (ctx.payload.get('documents') or []) if isinstance(d, dict)]
        facts = dict(ctx.payload.get('facts') or {})
        rules = rules_for('anmeldung.')
        today = ctx.payload.get('today')
        floor: list = []
        if not docs:
            floor.append(Finding(code='FORM_MISSING', severity=Severity.BLOCK, document_ref='form', confidence=1.0, message='no Meldebescheinigung / form uploaded'))
        reading = read_forms(self.name, self.harness_task, 'anmeldung', docs, facts, rules, floor, today) if docs else None
        proposals, findings, ai_blocks = attach(reading, docs, floor)
        # deterministic cross-check of what the AI proposes against the case facts (never overwrites either)
        mismatches = []
        for p in proposals:
            for k, v in (p.get('fields') or {}).items():
                if k in facts and facts[k] and v and str(v).strip().lower() != str(facts[k]).strip().lower():
                    mismatches.append({'ref': p['ref'], 'field': k, 'form': v, 'case': facts[k]})
        explanation, status = '', 'none'
        if reading is not None:
            nums = allowed_numbers([d.get('content') or d.get('text') for d in docs], facts, [r['value'] for r in rules])
            dates = [today, facts.get('move_in_date'), facts.get('birthdate')] + [dt for d in docs for dt in re.findall(r'\d{4}-\d{2}-\d{2}', str(d.get('content') or ''))]
            explanation, status = form_voice(reading, anchor_ids=[r['id'] for r in rules] + [str(d.get('ref')) for d in docs], allowed_nums=nums, allowed_dates=dates, allowed_durations=rule_durations(rules, *[str(d.get('content') or '') for d in docs]))
        rec = record(reading, proposals, findings, ai_blocks, explanation, status, floor)
        rec['mismatches'] = mismatches
        blocking = [f"{f.document_ref}: {f.code}" for f in floor if f.severity == Severity.BLOCK] + [f"{b['document_ref']}: {b['code']}" for b in ai_blocks]
        data = {'reading': rec, 'mismatches': mismatches, 'blocking': blocking, 'rules_version': rules[0]['version'] if rules else 'missing'}
        tail = (f" [reader={rec['reader']} conf={rec['confidence']:.2f}" + (' NEEDS HUMAN' if rec['needs_human'] else '') + (f" expl={status}" if status != 'none' else '') + ']') if reading is not None else ''
        return self.ok(f"Meldebescheinigung review: {len(proposals)} proposal(s), {len(mismatches)} mismatch(es), {len(blocking)} blocking.{tail}", data=data, next_events=['anmeldung.reviewed'])

    def handle(self, ctx: AgentContext) -> AgentResult:
        action = str(ctx.payload.get('action', 'register')).lower()
        if action == 'prefill':
            return self._prefill(ctx)
        if action == 'review':
            return self._review(ctx)
        if not ctx.payload.get('housing_secured'):
            return self.needs_input('Secured housing address required for Anmeldung.', ['housing_secured'])
        if ctx.payload.get('simulate_no_slots'):
            return self.blocked('No Bürgeramt slots — keep retrying daily 07:00; escalation opened.')
        data = {'registration_date': ctx.payload.get('move_in_date', '2026-09-20'), 'certificate': f'MELDE-{uuid.uuid4().hex[:6].upper()}', 'office': f"Bürgeramt {ctx.payload.get('city', 'Berlin')}", 'issued_at': datetime.now(timezone.utc).isoformat()}
        return self.ok(f"Anmeldung registered at {data['office']} — {data['certificate']} issued.", data=data, next_events=['anmeldung.registered'])

class ResidencePermitAgent(BaseAgent):
    """Apply/renew student residence permit at Ausländerbehörde (non-EU).

    Build 4.10: harnessed READS chair (`form.read`, mode `permit`). `review` reads the appointment
    letter / Fiktionsbescheinigung / permit card into field proposals (holder, legal basis, validity,
    conditions verbatim, appointment, fee, documents requested) and flags a different holder (BLOCK),
    short validity, or an appointment after the visa expires. The robot floor computes the renewal
    reminder from the DECLARED expiry and the versioned rule (8 weeks lead). Apply / issue are unchanged.
    """
    name = 'ResidencePermitAgent'
    domain = 'arrival'
    responsibilities = 'Permit application + renewal tracking.'
    key_inputs = ('meldebescheinigung', 'enrolment_certificate')
    key_outputs = ('permit_status',)
    integrations = ('Ausländerbehörde portals', 'in-person')
    failure_modes = ('permit-delay', 'missing-enrolment')
    harnessed = True
    harness_task = 'form.read'

    def _review(self, ctx: AgentContext) -> AgentResult:
        from datetime import timedelta as _td
        from .case_voice import parse_day
        from .form_read import Finding, Severity, allowed_numbers, attach, form_voice, months_between, read_forms, record, rule_by_key, rule_durations, rules_for
        docs = [d for d in (ctx.payload.get('documents') or []) if isinstance(d, dict)]
        facts = dict(ctx.payload.get('facts') or {})
        declared = dict(ctx.payload.get('permit') or {})
        rules = rules_for('permit.')
        today = ctx.payload.get('today')
        floor: list = []
        lead = rule_by_key(rules, 'permit.renewal_lead_weeks')
        if declared.get('valid_until') and lead:
            vu = parse_day(declared['valid_until'])
            if vu:
                remind = (vu - _td(weeks=int(lead['value']))).isoformat()
                declared['renew_by'] = remind
                if today and str(today)[:10] >= remind:
                    floor.append(Finding(code='PERMIT_RENEWAL_DUE', severity=Severity.WARN, document_ref='permit', confidence=1.0,
                                         message=f"permit valid until {declared['valid_until']}: renewal window opened {remind} ({lead['source']}, {lead['id']})"))
        if declared.get('valid_from') and declared.get('valid_until'):
            m = months_between(declared['valid_from'], declared['valid_until'])
            if m is not None and m < 12:
                floor.append(Finding(code='PERMIT_SHORT_VALIDITY', severity=Severity.WARN, document_ref='permit', confidence=1.0,
                                     message=f"declared validity {declared['valid_from']}..{declared['valid_until']} is under 12 months"))
        if facts.get('visa_expiry') and declared.get('appointment_date') and str(declared['appointment_date']) > str(facts['visa_expiry']):
            floor.append(Finding(code='PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY', severity=Severity.WARN, document_ref='permit', confidence=1.0,
                                 message=f"appointment {declared['appointment_date']} is after visa expiry {facts['visa_expiry']} — ask for a Fiktionsbescheinigung"))
        reading = read_forms(self.name, self.harness_task, 'permit', docs, {**facts, 'declared_permit': declared}, rules, floor, today) if docs else None
        proposals, findings, ai_blocks = attach(reading, docs, floor)
        conditions = [f for f in findings if f['code'] == 'PERMIT_CONDITION_NOTE']
        explanation, status = '', 'none'
        if reading is not None:
            nums = allowed_numbers([d.get('content') or d.get('text') for d in docs], facts, declared, [r['value'] for r in rules])
            dates = [today, facts.get('visa_expiry'), declared.get('valid_from'), declared.get('valid_until'), declared.get('appointment_date'), declared.get('renew_by')] \
                + [dt for d in docs for dt in re.findall(r'\d{4}-\d{2}-\d{2}', str(d.get('content') or ''))]
            explanation, status = form_voice(reading, anchor_ids=[r['id'] for r in rules] + [str(d.get('ref')) for d in docs], allowed_nums=nums, allowed_dates=dates, allowed_durations=rule_durations(rules, *[str(d.get('content') or '') for d in docs]))
        rec = record(reading, proposals, findings, ai_blocks, explanation, status, floor)
        blocking = [f"{f.document_ref}: {f.code}" for f in floor if f.severity == Severity.BLOCK] + [f"{b['document_ref']}: {b['code']}" for b in ai_blocks]
        data = {'reading': rec, 'permit': declared, 'conditions': conditions, 'blocking': blocking, 'rules_version': rules[0]['version'] if rules else 'missing',
                'floor_findings': [f.model_dump(mode='json') for f in floor]}
        tail = (f" [reader={rec['reader']} conf={rec['confidence']:.2f}" + (' NEEDS HUMAN' if rec['needs_human'] else '') + (f" expl={status}" if status != 'none' else '') + ']') if reading is not None else ''
        return self.ok(f"Permit document review: {len(proposals)} proposal(s), {len(conditions)} condition(s), {len(blocking)} blocking.{tail}", data=data, next_events=['permit.reviewed'])

    def handle(self, ctx: AgentContext) -> AgentResult:
        action = str(ctx.payload.get('action', 'apply')).lower()
        if action == 'review':
            return self._review(ctx)
        missing = [k for k in ('meldebescheinigung',) if not ctx.payload.get(k)]
        if missing:
            return self.needs_input('Meldebescheinigung required before permit application.', missing)
        permit_id = ctx.payload.get('permit_id') or f'ABH-{uuid.uuid4().hex[:6].upper()}'
        if action == 'apply':
            data = {'permit_id': permit_id, 'permit_status': 'APPLIED', 'appointment': ctx.payload.get('appointment', '2026-10-10'), 'docs': ['Passport', 'Meldebescheinigung', 'Admission/Enrolment cert', 'Funds proof', 'Insurance', 'Biometric photos']}
            return self.ok(f"Residence permit {permit_id} applied (appt {data['appointment']}).", data=data, next_events=['permit.applied'])
        data = {'permit_id': permit_id, 'permit_status': 'ISSUED', 'valid_years': 2, 'issued_at': datetime.now(timezone.utc).isoformat(), 'renewal_due': '2028-09-30'}
        return self.ok(f"Residence permit {permit_id} ISSUED (2 yrs, renew by {data['renewal_due']}).", data=data, next_events=['permit.issued'])

from .narrate import Narrates


class EnrolmentAgent(Narrates, BaseAgent):
    """Finalize Immatrikulation: form + passport + admission + M10 + semester fee."""
    name = 'EnrolmentAgent'
    domain = 'enrolment'
    responsibilities = 'Convert admission → enrolment (matriculation number).'
    key_inputs = ('admission_letter', 'semester_fee_paid', 'm10_receipt')
    key_outputs = ('matriculation_number',)
    integrations = ('University enrolment systems',)
    failure_modes = ('fee-not-posted', 'missing-docs', 'deadline-passed')

    def handle(self, ctx: AgentContext) -> AgentResult:
        missing = [k for k in ('admission_letter', 'semester_fee_paid', 'm10_receipt') if not ctx.payload.get(k)]
        asked = {}
        if 'm10_receipt' in missing and ctx.payload.get('insurance_policy'):
            # 5.1: before saying "M10 missing", ask the insurance chair whether this policy could even produce one
            ins = ctx.ask('InsuranceAgent', {'action': 'review', 'documents': [], 'policy': ctx.payload['insurance_policy'], 'facts': ctx.payload.get('facts') or {}})
            codes = [f.get('code') for f in (ins.data or {}).get('floor_findings', [])]
            asked['insurance_findings'] = codes
            if 'INSURANCE_TYPE_NOT_ACCEPTED' in codes or 'INSURANCE_PRIVATE_NO_EXEMPTION' in codes:
                return self.blocked('Enrolment blocked: the declared insurance is not accepted for enrolment (InsuranceAgent) — no M10 can come from it.', data={'asked': asked})
        if missing:
            return self.needs_input('Enrolment prerequisites missing.', missing, data={'asked': asked} if asked else None)
        mat = f'{uuid.uuid4().int % 900000 + 100000}'
        data = {'matriculation_number': mat, 'semester': ctx.payload.get('semester', 'WiSe 2026/27'), 'student_id_issued': True, 'it_accounts': ['uni-email', 'library', 'lms'], 'enrolled_at': datetime.now(timezone.utc).isoformat()}
        res = self.ok(f"Enrolled — matriculation no. {mat} ({data['semester']}).", data=data, next_events=['enrolment.completed'])
        return self.narrated(ctx, res, 'enrolment', f'enrolment:{mat}', outcomes={'enrolled': True})

class CourseRegistrationAgent(Narrates, BaseAgent):
    """Handle first-semester module/exam registration (Studienplan/Prüfungsordnung)."""
    name = 'CourseRegistrationAgent'
    domain = 'study'
    responsibilities = 'Module + exam registration for semester 1.'
    key_inputs = ('matriculation_number', 'study_plan')
    key_outputs = ('registered_courses',)
    integrations = ('University academic portals',)
    failure_modes = ('missed-prereqs', 'overbooked-classes')
    DEFAULT_PLAN = {'Computer Science': ['Algorithms & Data Structures', 'Linear Algebra', 'Intro to Programming', 'Computer Systems'], 'Physics': ['Experimental Physics I', 'Analysis I', 'Linear Algebra'], 'Business': ['Microeconomics', 'Accounting', 'Business Maths'], 'Medicine': ['Anatomy', 'Biochemistry', 'Physiology'], 'Mechanical Engineering': ['Statics', 'Calculus I', 'Materials Science']}

    def handle(self, ctx: AgentContext) -> AgentResult:
        if not ctx.payload.get('matriculation_number'):
            return self.needs_input('Must be enrolled first.', ['matriculation_number'])
        field = str(ctx.payload.get('field', 'Computer Science'))
        courses = ctx.payload.get('study_plan') or self.DEFAULT_PLAN.get(field, self.DEFAULT_PLAN['Computer Science'])
        data = {'registered_courses': [{'course': c, 'exam_id': f'EX-{uuid.uuid4().hex[:5].upper()}'} for c in courses], 'semester': ctx.payload.get('semester', 'WiSe 2026/27')}
        res = self.ok(f"Registered {len(courses)} courses for {data['semester']}.", data=data, next_events=['courses.registered'])
        return self.narrated(ctx, res, 'courses', f"courses:{ctx.payload.get('matriculation_number')}:{data['semester']}", facts={'field': field, 'count': len(courses)})

class OrientationAgent(Narrates, BaseAgent):
    """Recommend orientation events + campus info."""
    name = 'OrientationAgent'
    domain = 'orientation'
    responsibilities = 'Orientation schedule + recommended sessions.'
    key_inputs = ('university', 'city')
    key_outputs = ('orientation_schedule',)
    integrations = ('University/StW bulletins',)
    failure_modes = ('event-overlap', 'outdated-info')

    def handle(self, ctx: AgentContext) -> AgentResult:
        uni = ctx.payload.get('university', 'TU Berlin')
        city = ctx.payload.get('city', 'Berlin')
        events = [{'event': f'{uni} welcome week', 'when': 'last week of Sept', 'where': 'main campus'}, {'event': 'Faculty buddy/mentoring match', 'when': 'early Oct', 'where': 'faculty office'}, {'event': f'Studierendenwerk {city} tour (dorms, canteen, counselling)', 'when': 'early Oct', 'where': city}, {'event': 'Library + IT onboarding', 'when': 'first lecture week', 'where': 'library'}]
        res = self.ok(f'Orientation plan for {uni}: {len(events)} recommended sessions.', data={'orientation_schedule': events}, next_events=['orientation.planned'])
        return self.narrated(ctx, res, 'orientation', f'orientation:{uni}', facts={'university': uni, 'city': city, 'count': len(events)})

class StudentServicesAgent(Narrates, BaseAgent):
    """Connect student to welfare services (canteen, counselling, semester ticket)."""
    name = 'StudentServicesAgent'
    domain = 'services'
    responsibilities = 'SSO links + service enrolments.'
    key_inputs = ('matriculation_number', 'university')
    key_outputs = ('services',)
    integrations = ('Studentenwerk', 'university support APIs')
    failure_modes = ('unupdated-offerings',)

    def handle(self, ctx: AgentContext) -> AgentResult:
        uni = ctx.payload.get('university', 'TU Berlin')
        services = [{'service': 'Semester ticket (Deutschlandticket-Student)', 'status': 'eligible on enrolment'}, {'service': 'Canteen/Mensa card', 'status': 'activate with student ID'}, {'service': 'Counselling + international office', 'status': 'book via portal'}, {'service': 'Sports + language centre', 'status': 'open registration'}]
        res = self.ok(f'Student services linked for {uni} ({len(services)} services).', data={'services': services, 'sso': f"sso://{uni.replace(' ', '').lower()}"}, next_events=['services.linked'])
        return self.narrated(ctx, res, 'services', f'services:{uni}', facts={'university': uni, 'count': len(services)})
