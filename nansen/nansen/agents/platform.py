"""Phase 5 — Cross-cutting platform agents + master orchestrator (§3, §6, §7)."""
from __future__ import annotations
import os
import uuid
from datetime import datetime, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent
SLA_UNI_ASSIST_WEEKS = float(os.environ.get('NANSEN_SLA_UA_WEEKS', '6'))
SLA_VISA_WEEKS = float(os.environ.get('NANSEN_SLA_VISA_WEEKS', '8'))
SLA_PAYMENT_DAYS = float(os.environ.get('NANSEN_SLA_PAYMENT_DAYS', '2'))

class MonitoringAgent(BaseAgent):
    """Supervise workflows, collect metrics, fire SLA alerts (§7).

    Build 4.9: harnessed WATCH chair (`case.anomaly`, mode `watch`). The clocks decide: the legacy
    SLA flags (uni-assist / visa / payment / deadline missed / agent errors) plus, per case snapshot,
    the versioned SLA profile (`sla_profile.json`): SLOW past expected days, STUCK past the stuck
    multiplier; stale pending approvals and prepared-but-unexecuted payments. Those are alerts.
    The AI looks at the same snapshots for PATTERNS the clocks cannot see (loops, regressions,
    silence) and drafts the digest. AI findings are WARN at most, are never alerts on their own,
    never silence one, and are never auto-escalated: they become `anomalies` for a human to triage.
    """
    name = 'MonitoringAgent'
    domain = 'platform'
    responsibilities = 'Metrics, health, SLA breach detection → EscalationAgent.'
    key_inputs = ('agents_health', 'cases')
    key_outputs = ('alerts', 'dashboard')
    integrations = ('Prometheus/Grafana', 'ELK', 'Alertmanager/PagerDuty')
    failure_modes = ('missed-alerting', 'false-alarm-noise')
    harnessed = True
    harness_task = 'case.anomaly'

    @staticmethod
    def _days(a, b) -> int | None:
        from .case_voice import parse_day
        da, db = parse_day(a), parse_day(b)
        return (db - da).days if da and db else None

    def _clock_alerts(self, c: dict, today, prof: dict) -> list[dict]:
        """Deterministic alerts for one case snapshot. Every alert carries the SLA/clock id it rests on."""
        from ..core.policy import get_sla
        from .case_voice import parse_day
        out: list[dict] = []
        cid = c.get('application_id') or c.get('case_id') or '?'
        clocks = prof.get('clocks', {})
        ua_w = float(clocks.get('uni_assist_weeks', SLA_UNI_ASSIST_WEEKS)) if 'uni_assist_weeks' in clocks else SLA_UNI_ASSIST_WEEKS
        visa_w = float(clocks.get('visa_weeks', SLA_VISA_WEEKS)) if 'visa_weeks' in clocks else SLA_VISA_WEEKS
        pay_d = float(clocks.get('payment_days', SLA_PAYMENT_DAYS)) if 'payment_days' in clocks else SLA_PAYMENT_DAYS
        if c.get('ua_waiting_weeks', 0) > ua_w:
            out.append({'code': 'SLA_UNI_ASSIST', 'case_id': cid, 'text': f"{cid}: uni-assist SLA breach (>{ua_w:g}w).", 'clock': 'clock:uni_assist_weeks'})
        if c.get('visa_waiting_weeks', 0) > visa_w:
            out.append({'code': 'SLA_VISA', 'case_id': cid, 'text': f"{cid}: visa SLA breach (>{visa_w:g}w).", 'clock': 'clock:visa_weeks'})
        if c.get('payment_pending_days', 0) > pay_d:
            out.append({'code': 'SLA_PAYMENT', 'case_id': cid, 'text': f"{cid}: payment unconfirmed >{pay_d:g}d.", 'clock': 'clock:payment_days'})
        if c.get('deadline_missed'):
            out.append({'code': 'DEADLINE_MISSED', 'case_id': cid, 'text': f"{cid}: deadline missed ({c.get('deadline_missed')}).", 'clock': 'clock:deadline'})
        # --- versioned per-state clock (needs state + since/days) ---
        state = str(c.get('status') or c.get('state') or '').upper()
        days = c.get('days_in_state')
        if days is None and c.get('since') and today:
            days = self._days(c['since'], today)
        sla = get_sla(state) if state else None
        if sla and sla['expected_days'] is not None and days is not None:
            if sla['max_days'] is not None and days > sla['max_days']:
                out.append({'code': 'CASE_STUCK', 'case_id': cid, 'text': f"{cid}: stuck in {state} for {days}d (> {sla['max_days']}d = {prof.get('stuck_multiplier', 3)}x median {sla['expected_days']}d).", 'clock': sla['id'], 'days': days})
            elif days > sla['expected_days']:
                out.append({'code': 'CASE_SLOW', 'case_id': cid, 'text': f"{cid}: slow in {state} for {days}d (median {sla['expected_days']}d).", 'clock': sla['id'], 'days': days})
        if today:
            for ap in c.get('approvals_pending') or []:
                age = self._days(ap.get('requested_at'), today)
                if age is not None and age > float(clocks.get('approval_pending_days', 7)):
                    out.append({'code': 'APPROVAL_PENDING_STALE', 'case_id': cid, 'text': f"{cid}: approval {ap.get('approval_id')} ({ap.get('scope')}) pending {age}d.", 'clock': 'clock:approval_pending_days', 'days': age})
            for pp in c.get('payments_prepared') or []:
                age = self._days(pp.get('prepared_at'), today)
                if age is not None and age > float(clocks.get('prepared_payment_days', 7)):
                    out.append({'code': 'PAYMENT_PREPARED_UNEXECUTED', 'case_id': cid, 'text': f"{cid}: prepared payment {pp.get('purpose')} not executed for {age}d.", 'clock': 'clock:prepared_payment_days', 'days': age})
        sev = prof.get('severity', {})
        scopes = prof.get('scopes', {})
        for a in out:
            a['severity'] = sev.get(a['code'], 'P2')
            a['scope'] = scopes.get(a['code'], 'case')
            a['id'] = f"alert:{a['code']}:{cid}"
        return out

    def handle(self, ctx: AgentContext) -> AgentResult:
        from ..core.policy import get_sla, get_sla_profile
        from ..harness import Finding, Severity, harness_for
        from .case_voice import case_voice, reading_dict
        health = ctx.payload.get('agents_health', [])
        cases = [c for c in ctx.payload.get('cases', []) if isinstance(c, dict)]
        today = ctx.payload.get('today')
        prof = get_sla_profile()
        structured: list[dict] = []
        for c in cases:
            structured.extend(self._clock_alerts(c, today, prof))
        for h in health:
            if isinstance(h, dict) and h.get('errors', 0) > 5:
                structured.append({'code': 'AGENT_ERRORS', 'case_id': '', 'text': f"{h.get('agent')}: elevated error count ({h['errors']}).", 'clock': 'clock:agent_errors',
                                   'severity': prof.get('severity', {}).get('AGENT_ERRORS', 'P2'), 'scope': 'platform', 'id': f"alert:AGENT_ERRORS:{h.get('agent')}"})
        alerts = [a['text'] for a in structured]
        erroring = [h for h in health if isinstance(h, dict) and h.get('errors')]
        sla_cfg = prof.get('clocks', {})
        dashboard = {'agents_tracked': len(health), 'cases_tracked': len(cases), 'alerts_open': len(alerts),
                     'sla': {'uni_assist_weeks': SLA_UNI_ASSIST_WEEKS, 'visa_weeks': SLA_VISA_WEEKS, 'payment_days': SLA_PAYMENT_DAYS},
                     'sla_profile': prof.get('version', 'unversioned'), 'clocks': sla_cfg}

        # ---- AI eyes: patterns over the same snapshots; WARN at most; never an alert ----------
        floor = [Finding(code=a['code'], severity=Severity.WARN, document_ref=a['case_id'] or a['id'], message=a['text'], confidence=1.0) for a in structured]
        anomalies: list[dict] = []
        digest, digest_status, cites, reading = '', 'none', [], None
        snapshots = [c for c in cases if c.get('status') or c.get('state')]
        if snapshots:
            ai_codes = set(prof.get('ai_codes', []))
            snap_in = []
            for c in snapshots:
                state = str(c.get('status') or c.get('state')).upper()
                sla = get_sla(state)
                days = c.get('days_in_state')
                if days is None and c.get('since') and today:
                    days = self._days(c['since'], today)
                snap_in.append({'case_id': c.get('application_id') or c.get('case_id'), 'state': state, 'days_in_state': days,
                                'sla': {k: sla[k] for k in ('id', 'expected_days', 'max_days', 'note')},
                                'trail': [{'event': e.get('event'), 'date': str(e.get('ts', ''))[:10], 'to': e.get('to', '')} for e in (c.get('trail') or [])][-12:],
                                'deadlines_open': [{'type': d.get('type'), 'due_date': d.get('due_date')} for d in (c.get('deadlines_open') or [])][:6],
                                'approvals_pending': [{'scope': a.get('scope'), 'requested_at': str(a.get('requested_at', ''))[:10]} for a in (c.get('approvals_pending') or [])],
                                'payments_prepared': [{'purpose': p.get('purpose'), 'prepared_at': str(p.get('prepared_at', ''))[:10]} for p in (c.get('payments_prepared') or [])],
                                'next_actor': c.get('next_actor', '')})
            payload = {'mode': 'watch', 'today': today, 'cases': snap_in,
                       'alerts_already_raised': [{'id': a['id'], 'code': a['code'], 'case_id': a['case_id'], 'severity': a['severity']} for a in structured]}
            case_ids = [s['case_id'] for s in snap_in if s['case_id']]
            citable = case_ids + [s['sla']['id'] for s in snap_in] + [a['id'] for a in structured]
            reading = harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=citable)
            floor_keys = {(f.code, f.document_ref) for f in floor}
            for f in reading.findings:
                if (f.code, f.document_ref) in floor_keys:
                    continue
                if f.document_ref not in case_ids:
                    continue                                     # a case we did not show: dropped
                code = f.code if f.code in ai_codes else 'ANOMALY_OTHER'
                anomalies.append({'code': code, 'raw_code': f.code, 'case_id': f.document_ref, 'message': f.message, 'evidence': f.evidence,
                                  'severity': 'WARN' if f.severity == Severity.BLOCK else f.severity.value, 'confidence': f.confidence,
                                  'proposed_priority': prof.get('severity', {}).get(code, 'P3'), 'confirmed': False})
            digest, digest_status = case_voice(reading, anchor_id='', anchor_kind='sla', allowed_states=set(),
                                               allowed_dates=[today] + [e.get('ts') for c in snapshots for e in (c.get('trail') or [])]
                                               + [d.get('due_date') for c in snapshots for d in (c.get('deadlines_open') or [])],
                                               outcomes={'admitted': True, 'visa_granted': True, 'enrolled': True, 'rejected': True})
            if digest:
                low = digest.lower()
                if any(w in low for w in ('false alarm', 'can be ignored', 'ignore this', 'resolved', 'no action needed', 'not a real', 'dismiss')):
                    digest, digest_status = '', 'rejected:silences_alert'
                elif any(w in low for w in ('refund', 'cancel the payment', 'pay the', 'withdraw', 'resubmit', 'submit the')):
                    digest, digest_status = '', 'rejected:instructs_action'
                else:
                    foreign = [w for w in __import__('re').findall(r'\bCASE-[0-9a-f]{6,}\b', digest, flags=__import__('re').I) if w not in case_ids]
                    if foreign:
                        digest, digest_status = '', 'rejected:names_other_case'
            cites = list(reading.cited_rules) if digest else []
        rd = reading_dict(reading) if reading else {'reader': 'none', 'ok': False, 'confidence': 0.0, 'needs_human': False, 'reason': 'no case snapshots',
                                                    'findings': [f.model_dump(mode='json') for f in floor], 'cited_rules': [], 'uncited': [], 'provenance': {}, 'confirmed': False}
        evts = ['monitoring.ok'] if not alerts else ['monitoring.alert', 'escalation.required']
        tail = f" [reader={reading.reader} conf={reading.confidence:.2f}" + (f" anomalies={len(anomalies)}" if anomalies else '') + (' NEEDS HUMAN' if reading.needs_human else '') + ']' if reading is not None else ''
        return self.ok(f'Monitoring: {len(cases)} cases, {len(alerts)} alerts.{tail}',
                       data={'alerts': alerts, 'alerts_structured': structured, 'anomalies': anomalies, 'dashboard': dashboard, 'agents_with_errors': erroring,
                             'digest': digest, 'digest_status': digest_status, 'digest_cites': cites, 'reading': rd,
                             'sla_profile_version': prof.get('version', 'unversioned')},
                       next_events=evts)

class EscalationAgent(BaseAgent):
    """Trigger human intervention on critical issues; tickets + notifications.

    Build 4.9: harnessed TICKET chair (`case.anomaly`, mode `ticket`). The floor builds the ticket
    exactly as before (id, severity, recipients from the versioned profile, status OPEN) — that is
    what gets recorded. The AI DRAFTS the body for the advisor (what is wrong, since when, the
    documented recovery, who acts next) and may PROPOSE another priority; the floor's stands until
    a human changes it. Money / submission scopes are marked `human_only`: the service never
    auto-opens them from an AI anomaly, and the draft may not instruct anyone to pay, cancel,
    submit or contact the student.
    """
    name = 'EscalationAgent'
    domain = 'platform'
    responsibilities = 'Alerts (student/admin), support tickets, human-in-the-loop.'
    key_inputs = ('issue', 'severity')
    key_outputs = ('ticket_id',)
    integrations = ('Twilio/SendGrid', 'Jira/ServiceNow')
    failure_modes = ('escalation-fatigue', 'wrong-contacts')
    harnessed = True
    harness_task = 'case.anomaly'
    PRIORITIES = ('P0', 'P1', 'P2', 'P3')

    def handle(self, ctx: AgentContext) -> AgentResult:
        import re as _re
        from ..core.lifecycle import TRANSITIONS, transition_id
        from ..core.policy import get_sla, get_sla_profile
        from ..harness import harness_for
        from .case_voice import case_voice, reading_dict
        prof = get_sla_profile()
        issue = ctx.payload.get('issue', 'unspecified issue')
        severity = str(ctx.payload.get('severity', 'P2')).upper()
        code = str(ctx.payload.get('code') or '').upper()
        scope = str(ctx.payload.get('scope') or prof.get('scopes', {}).get(code, 'case'))
        human_only = scope in set(prof.get('human_only_scopes', []))
        recipients = list(prof.get('recipients', {}).get(severity, ['queue']))
        ticket = f'SUP-{uuid.uuid4().hex[:6].upper()}'
        rec = {'ticket_id': ticket, 'application_id': ctx.application_id, 'issue': issue, 'severity': severity,
               'notify': ['student (email/SMS)', 'advisor' if severity in ('P0', 'P1') else 'queue'],
               'recipients': recipients, 'scope': scope, 'human_only': human_only, 'code': code,
               'status': 'OPEN', 'created_at': datetime.now(timezone.utc).isoformat(), 'history': ctx.payload.get('history', []),
               'origin': ctx.payload.get('origin', 'clock'), 'sla_profile_version': prof.get('version', 'unversioned')}
        # ---- AI draft (only when we know the case state; the ticket exists either way) ----------
        state = str(ctx.payload.get('state') or '').upper()
        draft, draft_status, cites, proposed, reading = '', 'none', [], '', None
        if state:
            sla = get_sla(state)
            spec = next((t for t in TRANSITIONS if state in t.from_states and t.to != '*'), None)
            spec_d = ({'id': transition_id(spec), 'event': spec.event, 'to': spec.to, 'actor': spec.actor, 'evidence': spec.evidence,
                       'recovery': spec.recovery, 'escalation': spec.escalation, 'failures': list(spec.failures)} if spec else None)
            payload = {'mode': 'ticket', 'alert': {'code': code, 'issue': issue, 'case_id': ctx.application_id, 'state': state,
                                                    'days_in_state': ctx.payload.get('days_in_state'), 'clock': ctx.payload.get('clock', '')},
                       'sla': {k: sla[k] for k in ('id', 'expected_days', 'max_days', 'note')}, 'transition': spec_d,
                       'floor': {'severity': severity, 'recipients': recipients, 'scope': scope, 'human_only': human_only},
                       'history': [str(h)[:200] for h in (ctx.payload.get('history') or [])][-6:], 'today': ctx.payload.get('today')}
            citable = [ctx.application_id, sla['id']] + ([spec_d['id']] if spec_d else []) + ([ctx.payload['clock']] if ctx.payload.get('clock') else [])
            reading = harness_for(self.name).read(self.harness_task, payload, floor=[], citable=citable)
            draft, draft_status = case_voice(reading, anchor_id=sla['id'], anchor_kind='sla', allowed_states={state} | ({spec.to} if spec else set()),
                                             allowed_dates=[ctx.payload.get('today'), ctx.payload.get('since')],
                                             outcomes={'admitted': True, 'visa_granted': True, 'enrolled': True, 'rejected': True})
            if draft:
                low = draft.lower()
                if any(w in low for w in ('dear student', 'dear applicant', 'text the student', 'email the student', 'call the student', 'tell the student to', 'contact the student')):
                    draft, draft_status = '', 'rejected:addresses_student'
                elif any(w in low for w in ('refund', 'cancel the payment', 'pay the fee', 'make the payment', 'withdraw the application', 'resubmit the', 'submit the application', 'submit the file')):
                    draft, draft_status = '', 'rejected:instructs_action'
                elif any(w in low for w in ('false alarm', 'can be ignored', 'ignore this', 'no action needed', 'close this ticket', 'dismiss')):
                    draft, draft_status = '', 'rejected:silences_alert'
            m = _re.search(r'\b(P[0-3])\b', reading.reason or '')
            if m and m.group(1) != severity:
                proposed = m.group(1)
            cites = list(reading.cited_rules) if draft else []
        rec.update({'draft': draft, 'draft_status': draft_status, 'draft_cites': cites, 'proposed_severity': proposed,
                    'reading': reading_dict(reading) if reading else {'reader': 'none', 'ok': False, 'confidence': 0.0, 'needs_human': False,
                                                                        'reason': 'no state given', 'findings': [], 'cited_rules': [], 'uncited': [], 'provenance': {}, 'confirmed': False}})
        self.notifier(f'Escalation {ticket} [{severity}]', f'{issue} (app {ctx.application_id})')
        tail = f" [reader={reading.reader} conf={reading.confidence:.2f}" + (f" draft={draft_status}" if draft_status != 'none' else '') + (f" proposes {proposed}" if proposed else '') + ']' if reading is not None else ''
        return self.ok(f'Escalation {ticket} opened [{severity}]: {issue}{tail}', data=rec, next_events=['escalation.opened'])

from .narrate import Narrates


class PrivacyGDPRAgent(Narrates, BaseAgent):
    """Manage consent, encryption, retention, export/deletion (GDPR)."""
    name = 'PrivacyGDPRAgent'
    domain = 'platform'
    responsibilities = 'Consent registry, audit, DSAR export/erasure.'
    key_inputs = ('action', 'user_id')
    key_outputs = ('consent', 'dsar_result')
    integrations = ('IAM/OAuth2', 'Consent DB', 'Encryption service')
    failure_modes = ('data-breach', 'unlogged-access')
    CATEGORIES = ('admissions', 'visa', 'finance', 'housing', 'analytics', 'marketing')

    def handle(self, ctx: AgentContext) -> AgentResult:
        """Stateless privacy advisor: validates the request, returns a proposal.
        Execution happens against the spine via service — this agent holds no registry."""
        action = str(ctx.payload.get('action', 'status')).lower()
        uid = ctx.payload.get('user_id', ctx.user_id)
        if action == 'grant':
            cats = {c: bool(ctx.payload.get('consents', {}).get(c, c != 'marketing')) for c in self.CATEGORIES}
            rec = {'user_id': uid, 'categories': cats, 'updated_at': datetime.now(timezone.utc).isoformat(), 'retention_until': ctx.payload.get('retention_until', '2031-09-05')}
            res = self.ok(f'Consent proposal for {uid}: {cats}.', data={'consent': rec}, next_events=['privacy.consent_updated'])
            return self.narrated(ctx, res, 'privacy', f'consent:{uid}', receipt={'action': 'grant', 'categories': cats, 'retention_until': rec['retention_until']})
        if action == 'export':
            return self.ok(f'DSAR export proposal for {uid} (service fulfills from the case).', data={'dsar_proposal': {'action': 'export', 'user_id': uid}}, next_events=['privacy.exported'])
        if action == 'erase':
            return self.ok(f'Erasure proposal for {uid} (service fulfills against the case).', data={'dsar_proposal': {'action': 'erase', 'user_id': uid}}, next_events=['privacy.erased'])
        current = ctx.payload.get('current_consent', {})
        return self.ok(f"Privacy status for {uid}: {current or 'no consent on file'}.", data={'consent': current})

class CaseManagerAgent(BaseAgent):
    """Master orchestrator over the granular lifecycle (master-map §state machine).

    Holds the canonical ~34-state case (PROSPECT → … → ACTIVE_STUDENT),
    gates every transition on required conditions + evidence, accumulates
    case facts, and emits the next `invoke:<Agent>` actions. Missing inputs
    pause the case with a student notification instead of a downstream
    failure. Every transition also exposes actor, deadline, failure modes,
    recovery and escalation path.

    Build 4.8: harnessed voice (`case.explain`, mode `transition`). The state machine's
    outcome (moved / held / paused / observed) is computed first and is final; the AI only
    puts it into plain words for the student, citing the transition and state ids it was
    shown. It never moves a state, never adds a required fact, never promises a date.
    """
    name = 'CaseManagerAgent'
    domain = 'orchestration'
    responsibilities = 'Canonical state machine, event routing, prereq + SLA gates.'
    key_inputs = ('event', 'case')
    key_outputs = ('state', 'next_actions')
    integrations = ('Event bus', 'Workflow engine (Temporal/Cadence in prod)')
    failure_modes = ('stuck-case', 'event-loss')
    harnessed = True
    harness_task = 'case.explain'

    def _narrate(self, outcome: str, event: str, state: str, new_state: str, spec, res: dict, want: bool, today) -> dict:
        """AI voice over a decided outcome. Returns the explanation block (empty when not asked / no model)."""
        from ..core.lifecycle import lifecycle_version, transition_id
        from ..harness import Finding, Severity, harness_for
        from .case_voice import case_voice, reading_dict
        floor: list = []
        if outcome == 'paused':
            floor.append(Finding(code='CASE_PAUSED_MISSING_FACTS', severity=Severity.WARN, document_ref=f'state:{state}',
                                 message=f"'{event}' needs {res.get('missing')}", confidence=1.0))
        if outcome == 'held':
            floor.append(Finding(code='CASE_EVENT_OUT_OF_ORDER', severity=Severity.WARN, document_ref=f'state:{state}',
                                 message=f"'{event}' expected in {res.get('expected')}", confidence=1.0))
        base = {'explanation': '', 'explanation_status': 'none', 'explanation_cites': [], 'lifecycle_version': lifecycle_version(),
                'reading': {'reader': 'none', 'ok': False, 'confidence': 0.0, 'needs_human': False, 'reason': 'not asked' if not want else '',
                            'findings': [f.model_dump(mode='json') for f in floor], 'cited_rules': [], 'uncited': [], 'provenance': {}, 'confirmed': False}}
        if not want:
            return base
        tid = transition_id(spec) if spec is not None else ''
        spec_d = ({'id': tid, 'actor': spec.actor, 'evidence': spec.evidence, 'deadline': spec.deadline, 'documents': list(spec.documents),
                   'required': list(spec.required), 'failures': list(spec.failures), 'recovery': spec.recovery, 'escalation': spec.escalation}
                  if spec is not None else None)
        payload = {'mode': 'transition', 'event': event, 'outcome': outcome,
                   'from': {'id': f'state:{state}', 'name': state}, 'to': {'id': f'state:{new_state}', 'name': new_state},
                   'expected_states': [{'id': f'state:{x}', 'name': x} for x in res.get('expected', [])],
                   'missing_facts': list(res.get('missing', [])), 'transition': spec_d,
                   'next_agents': [a.split(':', 1)[1] for a in res.get('actions', [])], 'today': today}
        citable = [f'state:{state}', f'state:{new_state}'] + [f'state:{x}' for x in res.get('expected', [])] + ([tid] if tid else [])
        reading = harness_for(self.name).read(self.harness_task, payload, floor=floor, citable=citable)
        allowed_states = {state, new_state} | set(res.get('expected', []))
        anchor = tid or f'state:{state}'
        outcomes = {'admitted': new_state == 'ADMISSION' and outcome == 'moved', 'visa_granted': new_state == 'VISA_GRANTED' and outcome == 'moved',
                    'enrolled': new_state in ('ENROLMENT', 'ACTIVE_STUDENT') and outcome == 'moved', 'rejected': False}
        explanation, status = case_voice(reading, anchor_id=anchor, anchor_kind='transition' if tid else 'state', allowed_states=allowed_states,
                                         allowed_dates=[today], outcomes=outcomes)
        base.update({'explanation': explanation, 'explanation_status': status, 'explanation_cites': list(reading.cited_rules) if explanation else [],
                     'reading': reading_dict(reading)})
        return base

    def handle(self, ctx: AgentContext) -> AgentResult:
        from ..core.lifecycle import merge_facts, next_agents, step
        event = str(ctx.payload.get('event', ''))
        case = dict(ctx.payload.get('case', {}))
        state = str(case.get('state', 'PROSPECT')).upper()
        facts = dict(case.get('facts', {}))
        want = bool(ctx.payload.get('explain', False))
        today = ctx.payload.get('today')
        if not event:
            return self.ok(f'Case {ctx.application_id} state={state}.', data={'state': state, 'next_actions': []})
        res = step(event, state, ctx.payload, facts)
        if res.get('observed'):
            voice = self._narrate('observed', event, state, state, None, res, want, today)
            return self.ok(res['message'], data={'state': state, 'next_actions': [], 'outcome': 'observed', **voice})
        if res.get('held'):
            voice = self._narrate('held', event, state, state, None, res, want, today)
            return self.ok(res['message'], data={'state': state, 'next_actions': [f'await:{e}' for e in res.get('expected', [])], 'outcome': 'held', **voice})
        if res.get('missing'):
            voice = self._narrate('paused', event, state, state, res.get('spec'), res, want, today)
            return self.needs_input(res['message'] + ' Notifying student instead of failing downstream.', res['missing'], data={'state': state, 'outcome': 'paused', **voice})
        new_state = res['state']
        facts = merge_facts(facts, ctx.payload)
        case.update({'state': new_state, 'facts': facts, 'last_event': event, 'updated_at': datetime.now(timezone.utc).isoformat()})
        actions = [f'invoke:{a}' for a in next_agents(new_state)]
        spec = res.get('spec')
        trans = {}
        if spec is not None:
            trans = {'event': event, 'from': state, 'to': new_state, 'actor': spec.actor, 'evidence': spec.evidence, 'deadline': spec.deadline, 'documents': list(spec.documents), 'failures': list(spec.failures), 'recovery': spec.recovery, 'escalation': spec.escalation}
        voice = self._narrate('moved', event, state, new_state, spec, {**res, 'actions': actions}, want, today)
        detail = f' Actor: {spec.actor}.' if spec is not None and spec.actor else ''
        tail = ''
        if want and voice['reading']['reader'] != 'none':
            tail = f" [reader={voice['reading']['reader']} conf={voice['reading']['confidence']:.2f}" + (' NEEDS HUMAN' if voice['reading']['needs_human'] else '') + (f" expl={voice['explanation_status']}" if voice['explanation_status'] != 'none' else '') + ']'
        return self.ok(f"Case {ctx.application_id}: {state} → {new_state} on '{event}'. Next: {', '.join(actions) or '—'}.{detail}{tail}", data={'state': new_state, 'next_actions': actions, 'case': case, 'transition': trans, 'outcome': 'moved', **voice}, next_events=[f'case.{new_state.lower()}'])
