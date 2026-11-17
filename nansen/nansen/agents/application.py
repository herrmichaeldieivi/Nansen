"""Phase 2 — Application & admission agents (submission, deadlines, fees, tracking)."""
from __future__ import annotations
import uuid
from datetime import date, datetime, timedelta, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent

from .narrate import Narrates


class UniAssistAgent(Narrates, BaseAgent):
    """Manage application via MyAssist: create app, upload docs, pay, track.

    Note: uni-assist has no public API — production uses web automation +
    email/CSV notifications. Here we simulate the portal faithfully:
    fee must clear before evaluation; 4–6 week evaluation; missing-doc loops.
    """
    name = 'UniAssistAgent'
    domain = 'application'
    responsibilities = 'MyAssist lifecycle: submit, pay, poll status, handle requests.'
    key_inputs = ('programme', 'documents', 'fee_paid')
    key_outputs = ('uni_assist_id', 'ua_status')
    integrations = ('MyAssist portal (web automation)', 'email notifications')
    failure_modes = ('payment-failure', 'portal-downtime', 'missing-doc-requests')
    sla_hours = 24.0 * 7 * 6
    EVAL_WEEKS = (4, 6)

    def handle(self, ctx: AgentContext) -> AgentResult:
        prog = ctx.payload.get('programme') or {}
        fee_paid = bool(ctx.payload.get('fee_paid', False))
        if not fee_paid:
            return self.needs_input('uni-assist fee must clear before evaluation starts.', ['fee_paid'], data={'ua_status': 'AWAITING_PAYMENT'})
        app_id = ctx.payload.get('uni_assist_id') or f'UA-{uuid.uuid4().hex[:8].upper()}'
        missing_doc = ctx.payload.get('simulate_missing_doc')
        if missing_doc:
            data = {'uni_assist_id': app_id, 'ua_status': 'MISSING_DOCUMENT', 'requested': missing_doc}
            return self.blocked(f'uni-assist requests missing doc: {missing_doc}.', data=data)
        submitted_at = ctx.payload.get('ua_submitted_at')
        if not submitted_at:
            rec = {'uni_assist_id': app_id, 'application_id': ctx.application_id, 'programme_id': prog.get('programme_id'), 'status': 'UNDER_REVIEW', 'submitted_at': datetime.now(timezone.utc).isoformat(), 'expected_weeks': f'{self.EVAL_WEEKS[0]}–{self.EVAL_WEEKS[1]}'}
            res = self.ok(f"uni-assist application {app_id} submitted; evaluation {rec['expected_weeks']} weeks.", data={'uni_assist_id': app_id, 'ua_status': 'UNDER_REVIEW', **rec}, next_events=['uniassist.submitted'])
            return self.narrated(ctx, res, 'uniassist', f'submission:{app_id}', citable=[f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
        decision = str(ctx.payload.get('simulate_ua_decision', 'FORWARDED')).upper()
        mapping = {'FORWARDED': 'Evaluation positive — forwarded to university.', 'VPD_ISSUED': 'VPD issued — now apply directly to university.', 'REJECTED_FORMAL': 'Rejected on formal grounds (docs/deadline).'}
        data = {'uni_assist_id': app_id, 'ua_status': decision, 'detail': mapping.get(decision, decision)}
        if decision == 'REJECTED_FORMAL':
            return self.blocked(f'uni-assist {app_id}: formal rejection.', data=data)
        res = self.ok(f"uni-assist {app_id}: {data['detail']}", data=data, next_events=['uniassist.decided'])
        return self.narrated(ctx, res, 'uniassist', f'submission:{app_id}', citable=[f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])

class UniversityPortalAgent(Narrates, BaseAgent):
    """Handle direct applications to university portals (non-uni-assist)."""
    name = 'UniversityPortalAgent'
    domain = 'application'
    responsibilities = 'Direct portal flows (per-university steps, VPD handoff).'
    key_inputs = ('programme', 'documents', 'vpd_id')
    key_outputs = ('submission_id', 'portal_status')
    integrations = ('University portals/APIs', 'email inbox')
    failure_modes = ('diverse-interfaces', 'manual-steps', 'lack-of-automation')

    def handle(self, ctx: AgentContext) -> AgentResult:
        prog = ctx.payload.get('programme') or {}
        uni = prog.get('university', 'university')
        needs_vpd = bool(ctx.payload.get('programme_needs_vpd') or ctx.payload.get('vpd_id'))
        if ctx.payload.get('programme_needs_vpd') and (not ctx.payload.get('vpd_id')):
            return self.needs_input(f'{uni} requires a VPD before direct application.', ['vpd_id'])
        sub_id = ctx.payload.get('submission_id') or f'{uni[:3].upper()}-{uuid.uuid4().hex[:6].upper()}'
        decision = str(ctx.payload.get('simulate_portal_decision', 'SUBMITTED')).upper()
        if decision == 'SUBMITTED':
            data = {'submission_id': sub_id, 'portal': uni, 'portal_status': 'SUBMITTED', 'submitted_at': datetime.now(timezone.utc).isoformat(), 'vpd_used': ctx.payload.get('vpd_id')}
            res = self.ok(f'Direct application {sub_id} submitted to {uni}.', data=data, next_events=['portal.submitted'])
            return self.narrated(ctx, res, 'portal', f'submission:{sub_id}', citable=[f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
        data = {'submission_id': sub_id, 'portal': uni, 'portal_status': decision}
        if decision in ('ADMITTED', 'CONDITIONAL'):
            data['conditions'] = ctx.payload.get('conditions', []) if decision == 'CONDITIONAL' else []
            res = self.ok(f'{uni}: admission decision = {decision}.', data=data, next_events=['admission.decided'])
            return self.narrated(ctx, res, 'portal', f'decision:{sub_id}', outcomes={'admitted': True}, citable=[f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
        if decision == 'REJECTED':
            return self.blocked(f"{uni}: application rejected ({ctx.payload.get('reject_reason', 'seats/grades')}).", data=data)
        return self.ok(f'{uni}: status {decision}.', data=data, next_events=['portal.updated'])

class DeadlineManagerAgent(Narrates, BaseAgent):
    """Manage + cascade all deadlines with buffers (§3 DeadlineCascadeManager logic).

    Given a final deadline (e.g. 15 July), auto-generate upstream cutoffs:
    docs complete, language cert, uni-assist submission (deadline−60d),
    plus downstream (visa, enrolment) once admission lands.
    """
    name = 'DeadlineManagerAgent'
    domain = 'planning'
    responsibilities = 'Cascade deadlines, buffers, reminders.'
    key_inputs = ('final_deadline', 'route', 'stage')
    key_outputs = ('deadlines',)
    integrations = ('Calendar/Reminder API', 'internal clock')
    failure_modes = ('missed-updates', 'timezone-issues', 'reminder-spam')

    def handle(self, ctx: AgentContext) -> AgentResult:
        """Cascade via the DeadlineCascade engine: upstream chain from the
        final deadline, downstream chain from admission. Buffers come from
        profiles (route / APS-aware), never from hardcoded dates."""
        from ..core.cascade import build_cascade
        final = str(ctx.payload.get('final_deadline') or ctx.payload.get('deadline') or '')
        stage = str(ctx.payload.get('stage', 'application')).lower()
        asked = {}
        # 5.1: a cascade built on a GUESSED route is the classic silent error. If the caller did not say which route
        # / whether APS applies but did hand over the programme + certificate, ask the chairs that know.
        if 'route' not in ctx.payload and ctx.payload.get('programme'):
            if 'aps_required' not in ctx.payload and ctx.payload.get('certificate'):
                q = ctx.ask('QualificationAgent', {'certificate': ctx.payload['certificate']})
                if q.success and q.data.get('hzb_category'):
                    asked['hzb_category'] = q.data['hzb_category']; asked['aps_required'] = bool(q.data.get('aps_required'))
            hzb = asked.get('hzb_category') or ctx.payload.get('hzb_category')
            if hzb:
                r = ctx.ask('AdmissionRouteAgent', {'hzb_category': hzb, 'aps_required': asked.get('aps_required', ctx.payload.get('aps_required', False)),
                                                    'programme': ctx.payload['programme'], 'profile': ctx.payload.get('profile') or {}})
                if r.success and r.data.get('route'):
                    asked['route'] = r.data['route']
            if not final and ctx.payload['programme'].get('deadline'):
                final = str(ctx.payload['programme'].get('international_deadline') or ctx.payload['programme']['deadline'])
                asked['final_deadline'] = final
        route = str(asked.get('route') or ctx.payload.get('route', 'UNI_ASSIST')).upper()
        aps = bool(asked['aps_required'] if 'aps_required' in asked else ctx.payload.get('aps_required', False))
        if not final:
            return self.needs_input('Final deadline required to cascade.', ['final_deadline'])
        try:
            anchor = date.fromisoformat(final)
        except ValueError:
            return self.blocked(f"Unparseable deadline '{final}' (need YYYY-MM-DD).")
        nodes = []
        if stage in ('application', 'full'):
            nodes += build_cascade(anchor, 'upstream', route=route, aps_required=aps)
        if stage in ('post_admission', 'full'):
            anchor2 = anchor
            nodes += build_cascade(anchor2, 'downstream', route=route, aps_required=aps)
        if stage not in ('application', 'post_admission', 'full'):
            nodes = [__import__('nansen.core.cascade', fromlist=['CascadeNode']).CascadeNode(type='MILESTONE', due_date=anchor.isoformat(), kind='milestone', notes=f"Custom stage '{stage}'.")]
        items: list[dict] = []
        id_by_type: dict[str, str] = {}
        for n in sorted(nodes, key=lambda x: x.due_date):
            rid = str(uuid.uuid4())[:8]
            id_by_type[n.type] = rid
            rec = {'deadline_id': rid, 'application_id': ctx.application_id, 'type': n.type, 'due_date': n.due_date, 'completed': False, 'alert_sent': False, 'dependencies': [id_by_type[t] for t in n.depends_on if t in id_by_type], 'kind': n.kind, 'actor': n.actor, 'evidence': n.evidence, 'notes': n.notes}
            items.append(rec)
        res = self.ok(f"Cascaded {len(items)} deadlines around {final} ({stage}, {route}{(', APS' if aps else '')}).", data={'deadlines': items, **({'asked': asked} if asked else {})}, next_events=['deadlines.cascaded'])
        from ..core.cascade import PROFILE_VERSION
        return self.narrated(ctx, res, 'deadlines', f'cascade:{final}@{PROFILE_VERSION}', citable=[f'deadline:{i["type"]}' for i in items],
                             receipt={'final_deadline': final, 'stage': stage, 'route': route, 'aps_required': aps, 'profile_version': PROFILE_VERSION,
                                      'deadlines': [{'type': i['type'], 'due_date': i['due_date'], 'kind': i['kind'], 'actor': i['actor'], 'evidence': i['evidence']} for i in items]})

class PaymentAgent(Narrates, BaseAgent):
    """Process payments (uni-assist / visa / semester fees); retry + confirm (§3)."""
    name = 'PaymentAgent'
    domain = 'finance'
    responsibilities = 'Fee payments with retry + gateway confirmation.'
    key_inputs = ('purpose', 'amount')
    key_outputs = ('transaction_id', 'payment_status')
    integrations = ('Stripe/PayPal/SEPA', 'banking APIs')
    failure_modes = ('insufficient-funds', 'bank-delays', 'incorrect-reference', 'chargeback')
    # Fallback only: live values come from versioned money_facts.json (F-4).
    _FEE_FALLBACK = {'UNI_ASSIST_FEE': 75.0, 'VISA_FEE': 75.0, 'SEMESTER_FEE': 358.0, 'VPD_FEE': 75.0}

    @classmethod
    def fee_default(cls, purpose: str) -> float:
        """Sourced default for a fee purpose; falls back to last-known goods."""
        try:
            from ..core.policy import get_money_fact
            return float(get_money_fact(purpose).get('amount', 0) or 0)
        except Exception:
            return float(cls._FEE_FALLBACK.get(purpose, 0))

    def handle(self, ctx: AgentContext) -> AgentResult:
        purpose = str(ctx.payload.get('purpose', 'UNI_ASSIST_FEE')).upper()
        amount = float(ctx.payload.get('amount', self.fee_default(purpose)) or 0)
        simulate = str(ctx.payload.get('simulate', 'success')).lower()
        tx = str(uuid.uuid4())[:8]
        if simulate in ('insufficient', 'rejected', 'fail'):
            rec = {'transaction_id': tx, 'application_id': ctx.application_id, 'purpose': purpose, 'amount': amount, 'status': 'REJECTED', 'receipt': '', 'reason': 'insufficient funds / bank rejection'}
            return self.blocked(f"Payment {tx} ({purpose} €{amount:.2f}) REJECTED: {rec['reason']}.", data=rec)
        rec = {'transaction_id': tx, 'application_id': ctx.application_id, 'purpose': purpose, 'amount': amount, 'status': 'CONFIRMED', 'receipt': f'RCPT-{tx.upper()}', 'date': datetime.now(timezone.utc).isoformat()}
        res = self.ok(f"Payment {tx} confirmed: {purpose} €{amount:.2f} ({rec['receipt']}).", data=rec, next_events=['payment.confirmed', f'payment.{purpose.lower()}'])
        try:
            from ..core.policy import get_money_fact as _gmf
            fact = _gmf(purpose)
            money_ids = [f"money:{purpose}@{fact.get('_policy_version', '')}"]
        except Exception:
            money_ids = []
        return self.narrated(ctx, res, 'payment', f"payment:{rec['receipt']}", citable=money_ids)

class TrackingAgent(BaseAgent):
    """Aggregate status from all systems into one unified progress view — and, since Build 4.8,
    SAY it: a harnessed voice (`case.explain`, mode `status`) that answers "where is my application
    and what happens next?" from the lifecycle table and the case facts it is shown. Read-only:
    it never moves the case, never promises a date, never claims an outcome the state does not hold.
    """
    name = 'TrackingAgent'
    domain = 'application'
    responsibilities = 'Unified status: docs → submission → admission → visa → enrolment.'
    key_inputs = ('application_id',)
    key_outputs = ('unified_status',)
    integrations = ('polling/APIs', 'webhooks')
    failure_modes = ('stale-data', 'inconsistent-views')
    harnessed = True
    harness_task = 'case.explain'
    SOON_DAYS = 14
    STALE_DAYS = 21
    STAGES = ['prospect', 'qualified', 'route_decided', 'docs_ready', 'submitted', 'under_review', 'admitted', 'financing', 'visa', 'arrived', 'registered', 'enrolled', 'active_student']
    APP_STATES = ['DRAFT', 'READY', 'SUBMITTED', 'PAYMENT_PENDING', 'RECEIVED', 'UNDER_REVIEW', 'MISSING_DOCUMENT', 'FORMALLY_INCOMPLETE', 'FORWARDED', 'VPD_ISSUED', 'UNIVERSITY_REVIEW', 'ADMISSION', 'REJECTION', 'WITHDRAWN', 'EXPIRED']

    def handle(self, ctx: AgentContext) -> AgentResult:
        from ..core.lifecycle import STATES, explain_slice
        from ..harness import Finding, Severity, harness_for
        from .case_voice import case_voice, parse_day, reading_dict
        flags = {k: v for k, v in ctx.payload.items() if k in ('documents_pending', 'admitted', 'visa_pending', 'visa_granted', 'enrolled', 'registered', 'arrived', 'submitted', 'qualified', 'route_decided')}
        stage = 'prospect'
        if flags.get('qualified'):
            stage = 'qualified'
        if flags.get('route_decided'):
            stage = 'route_decided'
        if flags.get('submitted'):
            stage = 'submitted'
        if ctx.payload.get('under_review'):
            stage = 'under_review'
        if flags.get('admitted'):
            stage = 'admitted'
        if ctx.payload.get('financing_done'):
            stage = 'financing'
        if flags.get('visa_pending'):
            stage = 'visa'
        if flags.get('visa_granted'):
            stage = 'visa'
        if flags.get('arrived'):
            stage = 'arrived'
        if flags.get('registered'):
            stage = 'registered'
        if flags.get('enrolled'):
            stage = 'enrolled'
        if ctx.payload.get('active_student'):
            stage = 'active_student'
        idx = self.STAGES.index(stage)
        data = {'unified_status': stage, 'stage_index': idx, 'stages': self.STAGES, 'flags': flags, 'progress_pct': round(100 * idx / (len(self.STAGES) - 1)), 'attention': [k for k in ('documents_pending', 'visa_pending') if flags.get(k)]}

        # ---- robot floor (4.8): the lifecycle table's own answer + dated facts ----------------
        lifecycle_status = str(ctx.payload.get('lifecycle_status') or '').upper()
        facts = ctx.payload.get('facts') if isinstance(ctx.payload.get('facts'), dict) else {}
        sl = explain_slice(lifecycle_status, facts) if lifecycle_status in STATES else None
        today = parse_day(ctx.payload.get('today'))
        deadlines = [d for d in (ctx.payload.get('deadlines') or []) if isinstance(d, dict) and d.get('due_date')]
        upcoming = sorted([d for d in deadlines if not d.get('completed')], key=lambda d: str(d['due_date']))[:8]
        floor: list = []
        for d in upcoming:
            due = parse_day(d['due_date'])
            ref = f"deadline:{d.get('deadline_id') or d.get('type')}"
            if today and due and due < today:
                floor.append(Finding(code='CASE_DEADLINE_OVERDUE', severity=Severity.WARN, document_ref=ref,
                                     message=f"{d.get('type')} was due {d['due_date']}", confidence=1.0))
            elif today and due and (due - today).days <= self.SOON_DAYS:
                floor.append(Finding(code='CASE_DEADLINE_SOON', severity=Severity.INFO, document_ref=ref,
                                     message=f"{d.get('type')} due {d['due_date']} ({(due - today).days} days)", confidence=1.0))
        last_event = ctx.payload.get('last_event') if isinstance(ctx.payload.get('last_event'), dict) else {}
        last_day = parse_day(last_event.get('ts'))
        if today and last_day and lifecycle_status not in ('ACTIVE_STUDENT', '') and (today - last_day).days > self.STALE_DAYS:
            floor.append(Finding(code='CASE_STALE', severity=Severity.WARN, document_ref=f'state:{lifecycle_status}',
                                 message=f"no change since {str(last_event.get('ts'))[:10]} ({(today - last_day).days} days)", confidence=1.0))
        data.update({'lifecycle_status': lifecycle_status,
                     'lifecycle': ({k: sl[k] for k in ('state', 'state_id', 'state_index', 'states_total', 'progress_pct', 'next_agents', 'main_next', 'outgoing')} if sl else None),
                     'deadlines_upcoming': upcoming, 'lifecycle_version': sl['lifecycle_version'] if sl else ''})

        # ---- AI voice: narrates the slice it was shown, cites it, never moves anything ---------
        question = str(ctx.payload.get('question') or '')[:500]
        explanation, status, cites, reading = '', 'none', [], None
        if sl:
            dl = [{'id': f"deadline:{d.get('deadline_id') or d.get('type')}", 'type': d.get('type'), 'due_date': d.get('due_date'), 'actor': d.get('actor', '')} for d in upcoming]
            trim = lambda o: {k: o[k] for k in ('id', 'event', 'to', 'stays', 'actor', 'evidence', 'deadline', 'documents', 'missing', 'recovery', 'escalation')}
            payload = {'mode': 'status',
                       'state': {'id': sl['state_id'], 'name': sl['state'], 'index': sl['state_index'], 'of': sl['states_total'], 'progress_pct': sl['progress_pct']},
                       'last_event': {'event': last_event.get('event', ''), 'date': str(last_event.get('ts', ''))[:10]},
                       'next': trim(sl['main_next']) if sl['main_next'] else None,
                       'alternatives': [trim(o) for o in sl['outgoing'] if not sl['main_next'] or o['id'] != sl['main_next']['id']][:6],
                       'deadlines': dl, 'flags': flags, 'question': question or None, 'today': ctx.payload.get('today')}
            citable = [sl['state_id']] + [o['id'] for o in sl['outgoing']] + [d['id'] for d in dl]
            reading = harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=citable)
            allowed_states = {sl['state']} | {o['to'] for o in sl['outgoing']}
            allowed_dates = [d.get('due_date') for d in upcoming] + [last_event.get('ts'), ctx.payload.get('today')] + list(ctx.payload.get('known_dates') or [])
            outcomes = {'admitted': bool(flags.get('admitted')), 'visa_granted': bool(flags.get('visa_granted')),
                        'enrolled': bool(flags.get('enrolled')), 'rejected': bool(ctx.payload.get('rejected'))}
            explanation, status = case_voice(reading, anchor_id=sl['state_id'], anchor_kind='state', allowed_states=allowed_states,
                                             allowed_dates=allowed_dates, outcomes=outcomes)
            cites = list(reading.cited_rules) if explanation else []
        rd = reading_dict(reading) if reading else {'reader': 'none', 'ok': False, 'confidence': 0.0, 'needs_human': False, 'reason': 'no lifecycle state given',
                                                    'findings': [f.model_dump(mode='json') for f in floor], 'cited_rules': [], 'uncited': [], 'provenance': {}, 'confirmed': False}
        data.update({'explanation': explanation, 'explanation_status': status, 'explanation_cites': cites, 'reading': rd,
                     'attention': data['attention'] + [f.code for f in floor if f.severity == Severity.WARN]})
        tail = ''
        if reading is not None:
            tail = f" [reader={reading.reader} conf={reading.confidence:.2f}" + (' NEEDS HUMAN' if reading.needs_human else '') + (f" expl={status}" if status != 'none' else '') + ']'
        return self.ok(f"Unified status: {stage} ({data['progress_pct']}%).{tail}", data=data, next_events=['tracking.updated'])
