"""Phase 1b — Document pipeline agents (vault, translation, QC, VPD).

DocumentVaultAgent is the first HARNESSED agent (Build 4.1): a robot floor
(route + country checklist) with AI eyes stacked on top. The AI opens the
envelope — detects type/language/name/pages/stamps — but every extraction is
a PROPOSAL held in `documents[i].reading`; nothing it says becomes case truth
until the owning student confirms it (see DocumentService.confirm_reading and
R-AI-ADVISORY in core/invariants.py). If no model is configured, the robot
floor result is returned unchanged, flagged `reader: "none"`.
"""
from __future__ import annotations
import hashlib
import uuid
from datetime import datetime, timezone
from ..core.base import AgentContext, AgentResult, BaseAgent
from ..harness import Finding, Severity, harness_for
REQUIRED_DOCS = {'UNI_ASSIST': ['Passport', 'DegreeCertificate', 'Transcript', 'LanguageCertificate', 'CV'], 'DIRECT': ['Passport', 'DegreeCertificate', 'Transcript', 'LanguageCertificate'], 'HOCHSCHULSTART': ['Passport', 'DegreeCertificate', 'Transcript', 'LanguageCertificate', 'HochschulstartLetter'], 'STUDIENKOLLEG': ['Passport', 'DegreeCertificate', 'Transcript', 'LanguageCertificate_B1']}
ACCEPTED_LANGS = ('de', 'en')

# Fields the AI may PROPOSE for a document. Everything else it says is dropped.
# Proposals live under doc["reading"]; confirmed values are copied onto the
# doc ONLY by the student's confirm mutation (never by the agent).
PROPOSABLE = ("detected_type", "language", "holder_name", "issuer", "issue_date",
              "grade", "pages_seen", "pages_expected", "has_official_stamp", "has_signature")
_NOT_ON_FILE = ('HOLD', 'SUPERSEDED')  # 4.1 statuses: present in the ledger, not counted as on-file
_MAX_PREVIEW = 4000  # chars of content passed to the reader per file (input minimisation)


class DocumentVaultAgent(BaseAgent):
    """Store and manage user documents; track translation/certification status.

    Secure encrypted storage (S3 + metadata DB in prod; signed in-memory here).
    Harnessed: robot floor + AI reading (advisory) + human confirmation (spine).
    """
    name = 'DocumentVaultAgent'
    domain = 'documents'
    responsibilities = 'Encrypted vault + metadata for all application documents; AI-assisted intake reading (advisory).'
    key_inputs = ('files', 'route')
    key_outputs = ('documents', 'checklist', 'reading')
    integrations = ('S3/encrypted DB', 'eID verification', 'harness:document.read')
    failure_modes = ('upload-failure', 'data-corruption', 'unauthorized-access', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'document.read'

    # ---------------- robot floor (unchanged behaviour) ----------------
    def _floor(self, ctx: AgentContext) -> tuple[list[dict], dict, list[Finding]]:
        files = ctx.payload.get('files') or []
        route = str(ctx.payload.get('route', 'UNI_ASSIST')).upper()
        required = list(REQUIRED_DOCS.get(route, REQUIRED_DOCS['UNI_ASSIST']))
        country = ctx.payload.get('country') or (ctx.payload.get('profile') or {}).get('education_country', '')
        extra_reqs: list[tuple[str, str | None]] = []
        advisory: list[str] = []
        if country:
            import json as _json
            import os as _os
            _cp = _os.path.join(_os.path.dirname(__file__), '..', 'data', 'country_requirements.json')
            try:
                with open(_cp) as _f:
                    _c = _json.load(_f)['countries'].get(country, {})
                for e in _c.get('extras', []):
                    if isinstance(e, dict):
                        if e.get('optional'):
                            advisory.append(e.get('name', ''))
                        else:
                            extra_reqs.append((e.get('name', ''), e.get('satisfied_by')))
                    elif e not in required:
                        extra_reqs.append((e, None))
            except OSError:
                pass
        docs = []
        floor: list[Finding] = []
        for i, f in enumerate(files):
            blob = f.get('content', f.get('name', ''))
            digest = hashlib.sha256(str(blob).encode()).hexdigest()[:16]
            lang = str(f.get('language', 'en')).lower()
            ref = str(f.get('name') or f'file-{i}')
            doc = {'document_id': str(uuid.uuid4())[:8], 'application_id': ctx.application_id, 'type': f.get('type', 'Other'), 'original_language': lang, 'file_url': f'vault://{ctx.application_id}/{digest}.pdf', 'checksum': digest, 'certified': bool(f.get('certified', False)), 'status': 'UPLOADED', 'needs_translation': lang not in ACCEPTED_LANGS, 'upload_date': datetime.now(timezone.utc).isoformat(), 'client_ref': ref,
                   # 4.3: keep the extracted text (bounded) next to the hash so translations can be verified
                   # against the ORIGINAL later. Production: object store key + hash; here: inline preview.
                   'content': str(f.get('content') or '')[:_MAX_PREVIEW]}
            if 'content' in f and not str(f.get('content') or '').strip():
                floor.append(Finding(code='EMPTY_FILE', severity=Severity.BLOCK, document_ref=ref,
                                     message=f'{ref}: empty upload', confidence=1.0))
            docs.append(doc)
        have = {d['type'] for d in docs}
        have |= {d.get('type') for d in ctx.payload.get('prior_documents', []) if isinstance(d, dict) and d.get('status') not in _NOT_ON_FILE}
        requirements = [(t, None) for t in required] + [e for e in extra_reqs if e[0] not in required]
        missing = [name for name, sat in requirements if name not in have and (not (sat and sat in have))]
        checklist = {'required': [n for n, _ in requirements], 'have': sorted(have), 'missing': missing, 'advisory': advisory}
        self._requirements = requirements  # reused if HOLDs force a re-derivation
        return docs, checklist, floor

    # ---------------- AI eyes (advisory only) ----------------
    def _read(self, ctx: AgentContext, docs: list[dict], floor: list[Finding]):
        files = ctx.payload.get('files') or []
        profile = ctx.payload.get('profile') or {}
        # Input minimisation: the model sees the files + declared name. Not the case.
        payload = {'declared_full_name': profile.get('full_name', ''),
                   'documents': [{'ref': d['client_ref'], 'declared_type': d['type'],
                                  'declared_language': d['original_language'],
                                  'content': str(f.get('content', ''))[:_MAX_PREVIEW]}
                                 for d, f in zip(docs, files)]}
        return harness_for(self.name).read(self.harness_task, payload, floor=floor)

    def handle(self, ctx: AgentContext) -> AgentResult:
        docs, checklist, floor = self._floor(ctx)
        reading = self._read(ctx, docs, floor) if docs else None
        # attach proposals per document; NEVER overwrite declared fields here
        by_ref = {d['client_ref']: d for d in docs}
        blocks: list[str] = []
        if reading is not None:
            # match extractions by ref (prompt v2); positional fallback for readers that omit it
            if reading.extractions and all(ex.ref for ex in reading.extractions):
                pairs = [(by_ref[ex.ref], ex) for ex in reading.extractions if ex.ref in by_ref]
            else:
                pairs = list(zip(docs, reading.extractions))
            for d, ex in pairs:
                prop = {k: getattr(ex, k) for k in PROPOSABLE if getattr(ex, k) not in ('', None)}
                d['reading'] = {'proposed': prop, 'confidence': ex.confidence,
                                'reader': reading.reader, 'prompt_version': reading.provenance.get('prompt_version', ''),
                                'model': reading.provenance.get('model', ''), 'at': reading.at,
                                'confirmed': False, 'confirmed_by': '', 'confirmed_at': ''}
                if prop.get('detected_type') and prop['detected_type'] != d['type']:
                    d['reading']['label_mismatch'] = True
            for f in reading.findings:
                tgt = by_ref.get(f.document_ref)
                if tgt is not None:
                    tgt.setdefault('findings', []).append(f.model_dump(mode='json'))
                if f.severity == Severity.BLOCK:
                    blocks.append(f"{f.document_ref or '?'}: {f.code}")
            for d in docs:  # a doc with a BLOCK finding cannot count as on-file until resolved
                if any(x.get('severity') == 'BLOCK' for x in d.get('findings', [])):
                    d['status'] = 'HOLD'
            held = {d['type'] for d in docs if d['status'] == 'HOLD'}
            if held:  # re-derive missing: held docs do not satisfy requirements
                prior = {d.get('type') for d in ctx.payload.get('prior_documents', []) if isinstance(d, dict) and d.get('status') not in _NOT_ON_FILE}
                have = ({d['type'] for d in docs if d['status'] != 'HOLD'} | prior)
                checklist['have'] = sorted(have)
                checklist['missing'] = [name for name, sat in self._requirements
                                        if name not in have and (not (sat and sat in have))]
                checklist['held'] = sorted(held)
        missing = checklist['missing']
        rd = None if reading is None else {'reader': reading.reader, 'ok': reading.ok,
                                            'confidence': reading.confidence, 'needs_human': reading.needs_human,
                                            'reason': reading.reason, 'blocking': blocks,
                                            'provenance': reading.provenance}
        data = {'documents': docs, 'checklist': checklist, 'vault_count': len(checklist['have']), 'reading': rd}
        tail = ''
        if rd:
            tail = (f" [reader={rd['reader']} conf={rd['confidence']:.2f}"
                    + (' NEEDS HUMAN' if rd['needs_human'] else '')
                    + (f" {len(blocks)} BLOCK" if blocks else '') + ']')
        if missing or blocks:
            open_n = len(missing) + len(blocks)
            r = self.ok(f"Vault: {len(checklist['have'])} docs on file, {open_n} requirements open."
                        + (f" Missing: {', '.join(missing)}." if missing else '')
                        + (f" Held: {'; '.join(blocks)}." if blocks else '') + tail,
                        data=data, next_events=['documents.partial'])
            r.success = True
            return r
        return self.ok(f"Vault complete: all {len(checklist['required'])} requirements satisfied{(f' (+{len(checklist['advisory'])} advisories noted)' if checklist['advisory'] else '')}.{tail}", data=data, next_events=['documents.collected'])

class TranslatorAgent(BaseAgent):
    """Coordinate certified translation; verify consistency (part-orchestrator §3).

    Harnessed (Build 4.3). Two modes on one contract:
      * DISPATCH (no translations supplied): as before — route each non-DE/EN
        document to a sworn translator and record a CERTIFIED pair.
      * VERIFY (translations supplied): robot floor checks language, completeness,
        attestation text and — deterministically — that every number/date in the
        original appears in the translation. AI eyes (`translation.check`) read
        the pair for omissions, mismatched names/grades, missing seals. Failure C
        is "re-check name/grades character by character": that is this chair.
    Verdicts are proposals: a REJECTED pair blocks `translation.done`; nothing
    here writes the case (R-SUBMIT-GATE + preflight still gate downstream).
    """
    name = 'TranslatorAgent'
    domain = 'documents'
    responsibilities = 'Dispatch to certified translators; verify original↔translation pairs (AI-assisted, advisory).'
    key_inputs = ('documents', 'translations')
    key_outputs = ('translations', 'verification', 'reading')
    integrations = ('Translator network API', 'OCR/validation tools', 'harness:translation.check')
    failure_modes = ('translator-delays', 'non-certified-output', 'mismatch-errors', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'translation.check'
    _ATTEST = ('beglaubigt', 'vereidigt', 'ermächtigt', 'öffentlich bestellt', 'certified translation',
               'sworn translator', 'true and complete', 'richtigkeit und vollständigkeit')
    _DE_HINTS = ('zeugnis', 'bescheinigung', 'und', 'der', 'die', 'das', 'des', 'universität', 'schule', 'note', 'punkte',
                 'geboren', 'übersetzung', 'beglaubigte', 'vereidigt', 'ermächtigt', 'dokuments', 'übersetzer', 'übersetzerin')
    _EN_HINTS = ('certificate', 'the', 'and', 'of', 'university', 'school', 'grade', 'marks', 'born', 'issued',
                 'translation', 'sworn', 'translator', 'certified')

    # ---------------- helpers ----------------
    @staticmethod
    def _numbers(text: str) -> dict[str, int]:
        """Format-independent digit signature: each maximal digit run with its
        multiplicity (Arabic-Indic/Persian digits mapped to ASCII; decimal
        separators ٫ , . split runs). '82.4' -> {82:1, 4:1}; '2002/05/01' and
        '01.05.2002' give the same signature; '84.2' does not match '82.4'."""
        import re
        from collections import Counter
        t = str(text or '')
        table = {ord(c): str(i) for i, c in enumerate('٠١٢٣٤٥٦٧٨٩')}
        table.update({ord(c): str(i) for i, c in enumerate('۰۱۲۳۴۵۶۷۸۹')})
        t = t.translate(table)
        return dict(Counter(m.lstrip('0') or '0' for m in re.findall(r'\d+', t)))

    @classmethod
    def _lang_guess(cls, text: str) -> str:
        """Judge the Latin-script portion (a translation may quote the original).
        Only when there is essentially no Latin text does the source script decide."""
        t = str(text or '').lower()
        latin = ''.join(ch if (ch.isascii() or ch in 'äöüßéèáàâêîôûçñ') else ' ' for ch in t)
        words = latin.split()
        if len(words) < 3:
            if any('\u0600' <= ch <= '\u06ff' for ch in t):
                return 'ar'
            if any('\u0900' <= ch <= '\u097f' for ch in t):
                return 'hi'
            if any('\u4e00' <= ch <= '\u9fff' for ch in t):
                return 'zh'
            return 'unknown'
        bag = f" {' '.join(words)} "
        de = sum(1 for w in cls._DE_HINTS if f' {w} ' in bag)
        en = sum(1 for w in cls._EN_HINTS if f' {w} ' in bag)
        if de == en == 0:
            return 'unknown'
        return 'de' if de >= en else 'en'

    def _floor(self, pairs: list[tuple[dict, dict]]) -> list[Finding]:
        floor: list[Finding] = []
        for d, tr in pairs:
            ref = str(tr.get('client_ref') or tr.get('translation_id') or d.get('client_ref') or d.get('type') or '?')
            src, tgt = str(d.get('content') or ''), str(tr.get('content') or '')
            if not tgt.strip():
                floor.append(Finding(code='TRANSLATION_EMPTY', severity=Severity.BLOCK, document_ref=ref,
                                     message=f"{d.get('type')}: translation file is empty", confidence=1.0))
                continue
            lang = str(tr.get('target_lang') or '').lower()
            if lang not in ACCEPTED_LANGS and self._lang_guess(tgt) not in ACCEPTED_LANGS:
                floor.append(Finding(code='TRANSLATION_WRONG_LANGUAGE', severity=Severity.BLOCK, document_ref=ref,
                                     message=f"{d.get('type')}: translation is not in DE/EN (looks like '{self._lang_guess(tgt)}')",
                                     confidence=1.0))
            if not any(k in tgt.lower() for k in self._ATTEST) and not tr.get('certified'):
                floor.append(Finding(code='TRANSLATION_UNCERTIFIED', severity=Severity.WARN, document_ref=ref,
                                     message=f"{d.get('type')}: no sworn-translator attestation found", confidence=1.0))
            if src.strip():
                sn, tn = self._numbers(src), self._numbers(tgt)
                missing = sorted((k for k, n in sn.items() if tn.get(k, 0) < n), key=lambda x: (len(x), x))
                if missing:
                    floor.append(Finding(code='TRANSLATION_NUMBER_MISMATCH', severity=Severity.BLOCK, document_ref=ref,
                                         message=f"{d.get('type')}: numbers in original not found in translation: {missing[:6]}",
                                         evidence=f"original digit runs {sorted(sn)[:10]} vs translation {sorted(tn)[:10]}",
                                         confidence=1.0))
                if len(tgt) < 0.4 * len(src):
                    floor.append(Finding(code='TRANSLATION_PARTIAL', severity=Severity.WARN, document_ref=ref,
                                         message=f"{d.get('type')}: translation is {len(tgt)/max(len(src),1):.0%} the length of the original",
                                         confidence=1.0))
        return floor

    def _read(self, pairs: list[tuple[dict, dict]], profile: dict, floor: list[Finding]):
        payload = {'declared_full_name': profile.get('full_name', ''),
                   'pairs': [{'ref': str(tr.get('client_ref') or tr.get('translation_id') or d.get('client_ref') or d.get('type')),
                              'type': d.get('type'), 'source_lang': d.get('original_language'),
                              'original': str(d.get('content') or '')[:_MAX_PREVIEW],
                              'translation': str(tr.get('content') or '')[:_MAX_PREVIEW],
                              'translator': tr.get('translator', '')}
                             for d, tr in pairs]}
        return harness_for(self.name).read(self.harness_task, payload, floor=floor)

    # ---------------- modes ----------------
    def _dispatch(self, ctx: AgentContext, docs: list) -> AgentResult:
        out = []
        for d in docs:
            if isinstance(d, dict) and (not d.get('needs_translation', True)) and (d.get('original_language') in ACCEPTED_LANGS):
                continue
            dtype = d.get('type') if isinstance(d, dict) else str(d)
            tr = {'translation_id': str(uuid.uuid4())[:8], 'document_id': d.get('document_id') if isinstance(d, dict) else None, 'type': dtype, 'source_lang': d.get('original_language') if isinstance(d, dict) else 'ar', 'target_lang': 'de' if str(dtype) in ('DegreeCertificate', 'Transcript') else 'en', 'translator': 'Certified-DE-042 (vereidigt)', 'status': 'CERTIFIED', 'certified': True, 'completed_at': datetime.now(timezone.utc).isoformat()}
            out.append(tr)
            if isinstance(d, dict) and d.get('document_id'):
                d['status'] = 'TRANSLATED'
                d['translation_id'] = tr['translation_id']
        return self.ok(f'Certified translations completed: {len(out)}.', data={'translations': out, 'documents': docs, 'mode': 'DISPATCH'}, next_events=['translation.done'])

    def _verify(self, ctx: AgentContext, docs: list, supplied: list) -> AgentResult:
        by_id = {d.get('document_id'): d for d in docs if isinstance(d, dict)}
        by_type = {d.get('type'): d for d in docs if isinstance(d, dict)}
        pairs: list[tuple[dict, dict]] = []
        orphans: list[str] = []
        for tr in supplied:
            if not isinstance(tr, dict):
                continue
            d = by_id.get(tr.get('document_id')) or by_type.get(tr.get('type'))
            if d is None:
                orphans.append(str(tr.get('type') or tr.get('translation_id')))
                continue
            pairs.append((d, tr))
        if not pairs:
            return self.needs_input('Translations do not match any document in the vault.', ['documents'], data={'orphans': orphans})
        floor = self._floor(pairs)
        reading = self._read(pairs, ctx.payload.get('profile') or {}, floor)
        by_ref: dict[str, list[Finding]] = {}
        for f in reading.findings:
            by_ref.setdefault(f.document_ref, []).append(f)
        out, issues, blocks = [], [], []
        for d, tr in pairs:
            ref = str(tr.get('client_ref') or tr.get('translation_id') or d.get('client_ref') or d.get('type') or '?')
            fs = [f for k in {ref, str(tr.get('translation_id')), str(d.get('client_ref')), str(d.get('type'))}
                  for f in by_ref.get(k, [])]
            d_blocks = [f for f in fs if f.severity == Severity.BLOCK]
            rec = {'translation_id': tr.get('translation_id') or str(uuid.uuid4())[:8], 'document_id': d.get('document_id'),
                   'type': d.get('type'), 'source_lang': d.get('original_language'),
                   'target_lang': tr.get('target_lang') or self._lang_guess(str(tr.get('content') or '')),
                   'translator': tr.get('translator', ''), 'client_ref': ref,
                   'certified': bool(tr.get('certified')) or not any(f.code == 'TRANSLATION_UNCERTIFIED' for f in fs),
                   'checked_at': datetime.now(timezone.utc).isoformat(),
                   'findings': [f.model_dump(mode='json') for f in fs]}
            if d_blocks:
                first = d_blocks[0]
                rec['status'] = 'REJECTED'
                issues.append(f"{d.get('type')}: {first.code} — {first.message} → compliant re-translation needed.")
                blocks.append(f"{ref}: {first.code}")
            else:
                rec['status'] = 'VERIFIED'
                d['status'] = 'TRANSLATED'
                d['translation_id'] = rec['translation_id']
                for w in (f for f in fs if f.severity != Severity.BLOCK):
                    issues.append(f"{d.get('type')}: {w.code} — {w.message}")
            out.append(rec)
        for o in orphans:
            issues.append(f"{o}: translation has no matching original in the vault.")
        rd = {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
              'needs_human': reading.needs_human, 'reason': reading.reason, 'blocking': blocks,
              'provenance': reading.provenance}
        data = {'translations': out, 'documents': docs, 'mode': 'VERIFY', 'issues': issues, 'reading': rd,
                'verification': {'pairs': len(pairs), 'verified': sum(1 for t in out if t['status'] == 'VERIFIED'),
                                 'rejected': len(blocks)}}
        tail = (f" [reader={rd['reader']} conf={rd['confidence']:.2f}" + (' NEEDS HUMAN' if rd['needs_human'] else '') + ']')
        if blocks:
            from ..core.failures import advise
            data.update({'failure_code': 'C', 'recovery': advise('C')['recovery'], 'escalate': advise('C')['escalate']})
            r = self.blocked(f"Translation check FAILED ({len(blocks)} pair(s) rejected). First: {issues[0]}{tail}", data=data)
            r.next_events = ['translation.rejected', 'escalation.required']
            return r
        return self.ok(f"Translations verified: {len(out)} pair(s)." + (f" Notes: {issues}" if issues else '') + tail,
                       data=data, next_events=['translation.done'])

    def handle(self, ctx: AgentContext) -> AgentResult:
        docs = list(ctx.payload.get('documents') or [])
        if not docs:
            return self.needs_input('Documents required for translation triage.', ['documents'])
        supplied = ctx.payload.get('translations')
        if supplied:
            return self._verify(ctx, docs, list(supplied))
        return self._dispatch(ctx, docs)

class DocumentQCAgent(BaseAgent):
    """Validate document integrity/completeness (also part-orchestrator §3).

    Harnessed (Build 4.2). Robot floor: identity, pages, translation state.
    AI eyes (`document.qc`): cross-document consistency — NAME_VARIANT vs
    NAME_MISMATCH, grade/date consistency. The floor's exact-name check is a
    WARN unless the AI (or the student's confirmed reading) shows a different
    person; a name written in another script is a variant, not a stranger.
    """
    name = 'DocumentQCAgent'
    domain = 'documents'
    responsibilities = 'QC gate: name/grade/stamp checks; pass/fail + issues; AI-assisted cross-document consistency (advisory).'
    key_inputs = ('documents', 'profile')
    key_outputs = ('qc_status', 'issues', 'reading')
    integrations = ('OCR/text comparison', 'university-specific rules', 'harness:document.qc')
    failure_modes = ('overlooked-mismatch', 'false-positives', 'missing-page', 'reader-unavailable', 'overconfident-reading')
    harnessed = True
    harness_task = 'document.qc'

    # ---------------- robot floor ----------------
    @staticmethod
    def _norm(name: str) -> str:
        import unicodedata
        n = unicodedata.normalize('NFKD', str(name or ''))
        n = ''.join(ch for ch in n if not unicodedata.combining(ch))
        return ' '.join(n.lower().replace('-', ' ').split())

    @staticmethod
    def _script(name: str) -> str:
        import unicodedata
        for ch in str(name or ''):
            if ch.isalpha():
                try:
                    return unicodedata.name(ch).split(' ')[0]  # LATIN | ARABIC | CJK | DEVANAGARI ...
                except ValueError:
                    return 'UNKNOWN'
        return 'NONE'

    def _floor(self, docs: list[dict], expected_name: str) -> tuple[list[Finding], list[str]]:
        """Deterministic checks. Same-script name difference and missing pages
        BLOCK; cross-script difference is a WARN (a human or the AI decides)."""
        floor: list[Finding] = []
        pending: list[str] = []
        want = self._norm(expected_name)
        want_script = self._script(expected_name)
        for d in docs:
            if not isinstance(d, dict):
                continue
            ref = str(d.get('client_ref') or d.get('document_id') or d.get('type') or '?')
            holder = d.get('holder_name')
            if want and holder and self._norm(holder) != want:
                if self._script(holder) == want_script:
                    floor.append(Finding(code='NAME_MISMATCH', severity=Severity.BLOCK, document_ref=ref,
                                         message=f"{d.get('type')}: name '{holder}' vs profile '{expected_name}'",
                                         evidence='same script, different normalised name', confidence=1.0))
                else:
                    floor.append(Finding(code='NAME_SCRIPT_DIFFERS', severity=Severity.WARN, document_ref=ref,
                                         message=f"{d.get('type')}: name written in {self._script(holder)} script "
                                                 f"vs profile in {want_script} — needs a reader or a human",
                                         evidence=f"'{holder}' vs '{expected_name}'", confidence=1.0))
            if d.get('pages_missing') or (isinstance(d.get('pages_seen'), int) and isinstance(d.get('pages_expected'), int)
                                          and d['pages_seen'] < d['pages_expected']):
                floor.append(Finding(code='MISSING_PAGE', severity=Severity.BLOCK, document_ref=ref,
                                     message=f"{d.get('type')}: missing pages detected", confidence=1.0))
            if d.get('needs_translation') and d.get('status') != 'TRANSLATED' and (not d.get('translation_id')):
                pending.append(f"{d.get('type')}: translation to DE/EN still pending.")
        return floor, pending

    # ---------------- AI eyes ----------------
    def _read(self, docs: list[dict], prof: dict, floor: list[Finding]):
        payload = {'declared_full_name': prof.get('full_name', ''),
                   'declared_birthdate': prof.get('birthdate', ''),
                   'declared_grade': prof.get('gpa_percent', ''),
                   'documents': [{'ref': str(d.get('client_ref') or d.get('document_id') or d.get('type')),
                                  'type': d.get('type'), 'language': d.get('original_language'),
                                  'holder_name': d.get('holder_name', ''), 'grade': d.get('grade', ''),
                                  'issue_date': d.get('issue_date', ''), 'issuer': d.get('issuer', ''),
                                  'pages_seen': d.get('pages_seen'), 'pages_expected': d.get('pages_expected')}
                                 for d in docs if isinstance(d, dict)]}
        return harness_for(self.name).read(self.harness_task, payload, floor=floor)

    def handle(self, ctx: AgentContext) -> AgentResult:
        docs = list(ctx.payload.get('documents') or [])
        prof = ctx.payload.get('profile') or {}
        expected_name = str(prof.get('full_name', '') or ctx.payload.get('full_name', '')).strip()
        if not docs:
            return self.needs_input('No documents in vault to QC.', ['documents'])
        floor, pending = self._floor(docs, expected_name)
        reading = self._read(docs, prof, floor)
        # --- resolve: a script-difference WARN is settled by the AI (NAME_VARIANT clears it,
        #     NAME_MISMATCH escalates it) or stays a WARN for a human. The floor is never removed;
        #     the resolution is recorded next to it.
        by_ref: dict[str, list[Finding]] = {}
        for f in reading.findings:
            by_ref.setdefault(f.document_ref, []).append(f)
        issues: list[str] = []
        blocks: list[str] = []
        checked = 0
        for d in docs:
            if not isinstance(d, dict):
                continue
            checked += 1
            ref = str(d.get('client_ref') or d.get('document_id') or d.get('type') or '?')
            fs = [f for k in {ref, str(d.get('document_id')), str(d.get('client_ref')), str(d.get('type'))}
                  for f in by_ref.get(k, [])]
            codes = {f.code: f for f in fs}
            d_blocks = [f for f in fs if f.severity == Severity.BLOCK]
            notes: list[str] = []
            if 'NAME_SCRIPT_DIFFERS' in codes:
                if 'NAME_VARIANT' in codes and codes['NAME_VARIANT'].confidence >= harness_for(self.name).config.threshold:
                    d_blocks = [f for f in d_blocks if f.code != 'NAME_MISMATCH']
                    notes.append(f"{d.get('type')}: name variant accepted ({codes['NAME_VARIANT'].evidence or 'transliteration'}).")
                elif 'NAME_MISMATCH' not in codes:
                    notes.append(f"{d.get('type')}: name in another script — not verified by a reader; "
                                 f"a human should confirm it is the same person.")
            if d_blocks:
                first = d_blocks[0]
                issues.append(f"{d.get('type')}: {first.code} — {first.message} → REJECTED, re-upload needed.")
                blocks.append(f"{ref}: {first.code}")
                d['status'] = 'REJECTED'
                d['verification_notes'] = first.code.lower().replace('_', ' ')
            elif d.get('status') != 'REJECTED':
                d['status'] = 'VALIDATED'
                d['verification_notes'] = 'QC pass'
            issues.extend(notes)  # blocking issue first, then the notes and warns
            warns = [f for f in fs if f.severity == Severity.WARN and f.code != 'NAME_SCRIPT_DIFFERS']
            for w in warns:
                issues.append(f"{d.get('type')}: {w.code} — {w.message}")
            d['qc_findings'] = [f.model_dump(mode='json') for f in fs]
        issues.extend(pending)
        status = 'PASS' if not blocks else 'FAIL'
        rd = {'reader': reading.reader, 'ok': reading.ok, 'confidence': reading.confidence,
              'needs_human': reading.needs_human, 'reason': reading.reason, 'blocking': blocks,
              'provenance': reading.provenance}
        data = {'qc_status': status, 'issues': issues, 'checked': checked, 'documents': docs, 'reading': rd}
        tail = (f" [reader={rd['reader']} conf={rd['confidence']:.2f}"
                + (' NEEDS HUMAN' if rd['needs_human'] else '') + ']')
        if status == 'FAIL':
            from ..core.failures import advise
            # classify by what BLOCKED, not by incidental notes: a stranger's passport is a
            # document problem (B) even if a translation happens to be pending too
            code = 'C' if any(('translation' in b.lower() for b in blocks)) else 'B'
            data.update({'failure_code': code, 'recovery': advise(code)['recovery'], 'escalate': advise(code)['escalate']})
            r = self.blocked(f'QC FAIL ({len(blocks)} blocking). First: {issues[0]}{tail}', data=data)
            r.next_events = ['documents.qc_failed', 'escalation.required']
            return r
        return self.ok(f'QC PASS: {checked} documents validated.' + (f' Notes: {issues}' if issues else '') + tail,
                       data=data, next_events=['documents.validated'])

from .narrate import Narrates


class VPDPreparationAgent(Narrates, BaseAgent):
    """Handle uni-assist preliminary review documentation (VPD) if required."""
    name = 'VPDPreparationAgent'
    domain = 'application'
    responsibilities = 'Prepare + submit VPD request; track VPD status/expiry.'
    key_inputs = ('documents', 'programme', 'route')
    key_outputs = ('vpd_id', 'vpd_status')
    integrations = ('uni-assist portal', 'payment gateway')
    failure_modes = ('uni-assist-backlog', 'missed-uni-deadline')
    sla_hours = 24.0

    def handle(self, ctx: AgentContext) -> AgentResult:
        route = str(ctx.payload.get('route', 'UNI_ASSIST')).upper()
        prog = ctx.payload.get('programme') or {}
        hzb = str(ctx.payload.get('hzb_category', 'DIRECT_GENERAL')).upper()
        needs_vpd = bool(ctx.payload.get('needs_vpd', route == 'UNI_ASSIST' and hzb in ('SUBJECT_RESTRICTED', 'DIRECT_GENERAL') and ('VPD' in str(prog.get('notes', 'VPD')).upper()) or ctx.payload.get('programme_needs_vpd', False)))
        if 'needs_vpd' not in ctx.payload and 'programme_needs_vpd' not in ctx.payload:
            needs_vpd = route == 'UNI_ASSIST'
        if not needs_vpd:
            return self.ok('VPD not required for this route — skipping.', data={'vpd_required': False}, next_events=['vpd.skipped'])
        vpd_id = f'VPD-{uuid.uuid4().hex[:8].upper()}'
        rec = {'vpd_id': vpd_id, 'application_id': ctx.application_id, 'status': 'SUBMITTED', 'expiry': '', 'submitted_at': datetime.now(timezone.utc).isoformat(), 'note': 'Evaluation ~4–6 weeks; missing-doc re-processing costs another 4–6 weeks. After VPD receipt you must still apply to the university before its deadline. VPD valid 1 year. Apply ≥8 weeks before deadline (uni-assist guidance).'}
        res = self.ok(f'VPD {vpd_id} submitted to uni-assist (eval ~4–6 weeks).', data={'vpd_required': True, 'vpd_id': vpd_id, 'vpd_status': 'SUBMITTED'}, next_events=['vpd.submitted'])
        return self.narrated(ctx, res, 'vpd', f'vpd:{vpd_id}', receipt={'vpd_id': vpd_id, 'vpd_status': 'SUBMITTED', 'route': route, 'note': rec['note']},
                             citable=[f"programme:{prog['programme_id']}"] if prog.get('programme_id') else [])
