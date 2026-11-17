/* Nansen student UI — Build 6.1.
   One file, no framework, no build step. Talks to the JSON API with the bearer key the server minted.
   The whole UI is a renderer for what the spine already knows: the stop card is the primary screen, every other
   view is a read of the case record. The UI NEVER guesses a fact: every form field maps 1:1 to an `inputs` key
   the autopilot planner reads (docs/ui/UX.md §5), and every write is an existing API route.
   Vocabulary: "the car" = autopilot; "stop card" = why the car stopped; "the world answered" = a third party decided.
*/
'use strict';

/* ------------------------------------------------------------------ state + tiny helpers */
const S = {
  key: localStorage.getItem('nansen.key') || '',
  caseId: localStorage.getItem('nansen.case') || '',
  today: localStorage.getItem('nansen.today') || '',
  me: null, bundle: null, last: null, lastInputs: {}, lastError: null, view: 'today', busy: false,
};
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const j = (o) => esc(JSON.stringify(o, null, 2));
const short = (s, n = 19) => (s ? String(s).slice(0, n).replace('T', ' ') : '—');
const tag = (text, cls = '') => `<span class="tag ${cls}">${esc(text)}</span>`;
const isOwner = () => S.me && S.me.role === 'owner';
const isAdmin = () => S.me && S.me.role === 'admin';
const todayISO = () => S.today || new Date().toISOString().slice(0, 10);

function toast(msg, bad = false) {
  const t = $('#toast'); t.textContent = msg; t.className = bad ? 'bad' : ''; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => { t.hidden = true; }, bad ? 7000 : 3500);
}
function persist() {
  localStorage.setItem('nansen.key', S.key); localStorage.setItem('nansen.case', S.caseId); localStorage.setItem('nansen.today', S.today);
}
class ApiError extends Error { constructor(status, data) { super(`HTTP ${status}`); this.status = status; this.data = data; } }

async function api(method, path, body) {
  const headers = {};
  if (S.key) headers.Authorization = 'Bearer ' + S.key;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  let data = null; try { data = await res.json(); } catch (_) { data = null; }
  if (res.status === 401) { signOut(false); toast('Your key is not valid any more (keys live in server memory and die on restart). Sign in again.', true); throw new ApiError(401, data); }
  if (!res.ok) {
    const msg = (data && (data.message || data.detail || data.error)) || res.statusText;
    S.lastError = data && data.rejected ? data : { message: typeof msg === 'string' ? msg : JSON.stringify(msg) };
    toast(`${res.status}: ${typeof msg === 'string' ? msg : JSON.stringify(msg)}`, true);
    throw new ApiError(res.status, data);
  }
  return data;
}
const q = (path) => path + (S.today ? (path.includes('?') ? '&' : '?') + 'today=' + encodeURIComponent(S.today) : '');

/* ------------------------------------------------------------------ session */
async function loadMe() {
  S.me = await api('GET', '/me');
  if (S.me.case_id) S.caseId = S.me.case_id;
  persist(); paintChrome();
}
async function loadBundle() {
  if (!S.caseId) { S.bundle = null; return; }
  S.bundle = await api('GET', q(`/case/${encodeURIComponent(S.caseId)}/ui`));
  paintChrome();
}
function signOut(repaint = true) {
  S.key = ''; S.caseId = ''; S.me = null; S.bundle = null; S.last = null; persist();
  if (repaint) go('/app/home');
}
function paintChrome() {
  const c = S.bundle && S.bundle.case;
  $('#case-pill').textContent = c ? `${c.case_id} · ${c.status} · v${c.version}` : (S.caseId || 'no case');
  $('#case-pill').className = 'pill' + (c ? '' : ' muted');
  const rp = $('#role-pill');
  rp.textContent = S.me ? `${S.me.role}: ${S.me.actor}` : 'signed out';
  rp.className = 'pill ' + (S.me ? S.me.role : 'muted');
  $('#nav').hidden = !S.me;
  $('#signout').hidden = !S.me;
  $$('#nav a[data-admin]').forEach((a) => { a.hidden = !isAdmin(); });
  $$('#nav a').forEach((a) => a.classList.toggle('active', a.dataset.view === S.view));
  $('#today').value = S.today;
}

/* ------------------------------------------------------------------ router */
const VIEWS = {};
const PATH_VIEW = { '/app': 'home', '/app/': 'home', '/app/home': 'home', '/app/vault': 'vault', '/app/outreach': 'outreach', '/app/settings/privacy': 'privacy', '/app/journey': 'journey', '/app/approvals': 'approvals', '/app/deadlines': 'deadlines', '/app/ledger': 'ledger', '/app/ops': 'ops' };
function go(path) { history.pushState({}, '', path); render(); }
function render() {
  S.view = PATH_VIEW[location.pathname] || 'home';
  paintChrome();
  const main = $('#main');
  if (!S.me) { main.innerHTML = welcomeHTML(); return; }
  if (!S.caseId && S.view !== 'ops') { main.innerHTML = pickCaseHTML(); return; }
  main.innerHTML = '<p class="sub">Loading…</p>';
  Promise.resolve(VIEWS[S.view]()).then((html) => { main.innerHTML = html; afterRender(); })
    .catch((e) => { main.innerHTML = `<div class="panel"><b>Could not load this view.</b><p class="sub">${esc(e.message)}</p>${errorHTML()}</div>`; });
}
window.addEventListener('popstate', render);

/* ------------------------------------------------------------------ welcome */
function welcomeHTML() {
  return `<div class="welcome">
  <h1>Your German university application, one button at a time.</h1>
  <p class="sub">Nansen drives your case as far as the rules allow and stops exactly where <b>you</b> are needed: a fact only you know,
  a document, your signature, or a letter from the outside world. It never guesses, never picks a programme for you, and never signs for you.</p>
  <div class="kinds">
    <div style="border-color:var(--input)"><b>✎ Input</b><br>a fact only you know</div>
    <div style="border-color:var(--upload)"><b>⇧ Upload</b><br>a document</div>
    <div style="border-color:var(--approval)"><b>✍ Approval</b><br>your signature on exact facts</div>
    <div style="border-color:var(--external)"><b>⏳ External</b><br>waiting on uni-assist, the university, the mission</div>
    <div style="border-color:var(--blocked)"><b>⛔ Blocked</b><br>a rule said no — a human looks</div>
    <div style="border-color:var(--done)"><b>★ Done</b><br>active student</div>
  </div>
  <div class="panel" style="margin-top:22px"><h2 style="margin-top:0">Start a new case</h2>
    <form data-form="create"><div class="grid2">
      <div class="field"><label>Full name</label><input name="full_name" required placeholder="Layla Haddad"></div>
      <div class="field"><label>E-mail</label><input name="email" type="email" placeholder="you@example.com"></div>
      <div class="field"><label>Nationality</label><input name="nationality" required placeholder="Syrian"></div>
      <div class="field"><label>Country you live in now</label><input name="residence_country" required placeholder="Jordan"></div>
      <div class="field"><label>Country of your school certificate</label><input name="education_country" required placeholder="Syria"></div>
      <div class="field"><label>Programme id (optional — the shortlist can pick it later)</label><input name="programme_id" placeholder="tu-berlin-bsc-cs"></div>
    </div>
    <p class="hint">You will get an <b>owner key</b>. It is the only thing that can sign. Keep it; the beta stores keys in server memory (a restart invalidates them).</p>
    <div class="actions"><button class="primary big" type="submit">Create my case</button><button type="button" data-action="sample" class="ghost">fill sample values</button></div></form></div>
  <div class="panel"><h2 style="margin-top:0">I already have a key</h2>
    <form data-form="login" class="row"><input name="key" placeholder="owner / delegate / admin key" required style="flex:1;min-width:220px">
    <input name="case_id" placeholder="case id (admin only)" style="width:200px"><button class="primary" type="submit">Sign in</button></form></div>
  <div class="panel"><h2 style="margin-top:0">Just looking?</h2>
    <p class="sub">Load a fully driven demo case (Layla, Syria → TU Berlin, already an active student) to browse every screen.</p>
    <button data-action="demo">Load the demo case</button></div>
  <p class="hint">Demo clock: the sample catalogue is for WiSe 2026/27 (deadline 15 July 2026). If today's date is past that, set the 📅 clock in the header to an earlier date to rehearse a season — or just press the button on the red deadline card, it offers to set the clock for you. The clock only changes what "today" means to the deadline robot.</p>
</div>`;
}
function pickCaseHTML() {
  return `<div class="welcome"><h1>Which case?</h1><p class="sub">Your key is an admin key: it is not scoped to one case. Enter a case id.</p>
  <form data-form="pickcase" class="row"><input name="case_id" placeholder="CASE-…" required style="flex:1"><button class="primary" type="submit">Open</button></form>
  <p><a data-go href="/app/ops">Or go to Ops →</a></p></div>`;
}

/* ------------------------------------------------------------------ TODAY: the stop card */
const KIND_WORD = { INPUT: '✎ Input — a fact only you know', UPLOAD: '⇧ Upload — a document', APPROVAL: '✍ Approval — your signature', EXTERNAL: '⏳ External — waiting on the world', BLOCKED: '⛔ Blocked — a rule said no', DONE: '★ Done' };
const LEVELS = ['', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'];
const LANGS = [['en', 'English'], ['de', 'German'], ['ar', 'Arabic'], ['fr', 'French'], ['tr', 'Turkish'], ['fa', 'Persian'], ['ru', 'Russian'], ['es', 'Spanish'], ['zh', 'Chinese'], ['hi', 'Hindi'], ['ur', 'Urdu'], ['other', 'other']];
const VISA_DOSSIER = ['Passport', 'AdmissionLetter', 'BlockedAccountProof', 'HealthInsurance', 'BiometricPhotos', 'VisaForms', 'CV_Motivation', 'APS_IF_REQUIRED'];
const sel = (name, options, value = '', attrs = '') => `<select name="${name}" ${attrs}>${options.map((o) => { const [v, l] = Array.isArray(o) ? o : [o, o || '—']; return `<option value="${esc(v)}" ${v === value ? 'selected' : ''}>${esc(l)}</option>`; }).join('')}</select>`;
const field = (label, inner, help = '') => `<div class="field"><label>${esc(label)}</label>${inner}${help ? `<div class="hint">${esc(help)}</div>` : ''}</div>`;

/* INPUT forms: one entry per planner input key. `html(case)` renders, `read(fd)` returns the `inputs` object. */
const FORMS = {
  consents: {
    html: () => ['admissions', 'visa', 'finance', 'housing'].map((k) => `<div class="field check"><input type="checkbox" name="${k}" id="c_${k}" checked><label for="c_${k}">Process my data for <b>${k}</b></label></div>`).join('') +
      `<p class="hint">Nothing is processed for a purpose you leave unticked. You can change this later (PrivacyGDPR never lets a model decide).</p>`,
    read: (fd) => ({ consents: Object.fromEntries(['admissions', 'visa', 'finance', 'housing'].map((k) => [k, fd.get(k) === 'on'])) }),
  },
  certificate: {
    html: (c) => `<div class="grid2">${field('Country of the certificate', `<input name="country" required value="${esc(c.student.education_country || '')}">`)}
      ${field('Exact title (as printed)', '<input name="title" required placeholder="Al-Shahada Al-Thanawiyya">')}
      ${field('Year awarded', '<input name="year" type="number" min="1980" max="2030" required>')}
      ${field('Grade as a percentage', '<input name="gpa_percent" type="number" step="0.1" min="0" max="100" required>', 'The robot classifies it against the anabin table; it never rounds up.')}
      ${field('Main subjects (comma separated, optional)', '<input name="subjects" placeholder="Maths, Physics">')}</div>`,
    read: (fd) => ({ certificate: { country: fd.get('country'), title: fd.get('title'), year: Number(fd.get('year')), gpa_percent: Number(fd.get('gpa_percent')), ...(fd.get('subjects') ? { subjects: fd.get('subjects').split(',').map((s) => s.trim()).filter(Boolean) } : {}) } }),
  },
  field_of_interest: {
    html: () => `<div class="grid2">${field('What do you want to study?', '<input name="field_of_interest" required placeholder="Computer Science">')}
      ${field('Degree level', sel('degree_level', [['', 'any'], ['BACHELOR', 'Bachelor'], ['MASTER', 'Master']]))}</div><p class="hint">The catalogue filter builds a shortlist. Nansen never selects a programme for you.</p>`,
    read: (fd) => ({ field_of_interest: fd.get('field_of_interest'), ...(fd.get('degree_level') ? { degree_level: fd.get('degree_level') } : {}) }),
  },
  programme_id: {
    html: (c) => {
      const opts = (c.programmes.shortlist || []).map((p) => [p.programme_id, `${p.university} — ${p.degree} ${p.field_of_study} (${p.language}; deadline ${p.international_deadline || p.deadline || '?'}; route ${p.application_route || '?'})`]);
      return opts.length ? field('Pick one programme', sel('programme_id', opts)) : '<p class="empty">The shortlist is empty — go back one step (field of interest) or widen the catalogue.</p>';
    },
    read: (fd) => ({ programme_id: fd.get('programme_id') }),
  },
  language_profile: {
    html: () => `<div class="grid2">${field('German level', sel('german_level', LEVELS))}${field('German test (optional)', '<input name="german_test" placeholder="TestDaF 4x4 / DSH-2 / Goethe C1">')}
      ${field('English level', sel('english_level', LEVELS))}${field('English test (optional)', '<input name="english_test" placeholder="IELTS 6.5 / TOEFL 90">')}</div>
      <p class="hint">Levels you don't have yet: leave blank. The robot compares against the programme's language rule; it never assumes a level.</p>`,
    read: (fd) => ({ language_profile: Object.fromEntries(['german_level', 'english_level', 'german_test', 'english_test'].filter((k) => fd.get(k)).map((k) => [k, fd.get(k)])) }),
  },
  amount_provided: {
    html: (c) => `<div class="grid2">${field('Amount available (EUR)', '<input name="amount_provided" type="number" step="0.01" min="0" required>', c.finance && c.finance.amount_required ? `The rule currently requires €${c.finance.amount_required} (money_facts).` : 'The robot compares it with the versioned money facts.')}
      ${field('Type of proof', sel('finance_type', [['BLOCKED_ACCOUNT', 'Blocked account (Sperrkonto)'], ['SPONSOR', 'Sponsor / Verpflichtungserklärung'], ['SCHOLARSHIP', 'Scholarship']]))}</div>`,
    read: (fd) => ({ amount_provided: Number(fd.get('amount_provided')), finance_type: fd.get('finance_type') }),
  },
  appointment_date: { html: () => field('Visa appointment date', '<input name="appointment_date" type="date" required>', 'Booking is a gate: the next card asks for your signature.'), read: (fd) => ({ appointment_date: fd.get('appointment_date') }) },
  visa_documents: {
    html: () => `<p class="hint">Tick what you are actually handing the mission. The dossier is checked against the mission's list; nothing is assumed.</p>` +
      VISA_DOSSIER.map((d) => `<div class="field check"><input type="checkbox" name="vd" value="${d}" id="vd_${d}"><label for="vd_${d}">${d}</label></div>`).join('') + field('Other (comma separated)', '<input name="vd_other">'),
    read: (fd) => ({ visa_documents: [...fd.getAll('vd'), ...String(fd.get('vd_other') || '').split(',').map((s) => s.trim()).filter(Boolean)] }),
  },
  housing_choice: {
    html: (c) => {
      const opts = (c.housing.options || []).map((o) => [o.id, `${o.type} — ${o.provider} (€${o.rent}/month${o.waitlist ? '; ' + o.waitlist : ''}${o.anmeldung_ok ? '; Anmeldung ok' : ''})`]);
      return `<div class="grid2">${opts.length ? field('Option', sel('housing_id', opts)) : field('Housing id', '<input name="housing_id" required>')}
        ${field('Contract start', '<input name="contract_start" type="date" required>')}</div>`;
    },
    read: (fd, c) => { const o = (c.housing.options || []).find((x) => x.id === fd.get('housing_id')) || {}; return { housing_choice: { id: fd.get('housing_id'), type: o.type || 'OTHER', provider: o.provider || '', contract_start: fd.get('contract_start') } }; },
  },
  travel: {
    html: () => `<div class="grid2">${field('From (airport / city)', '<input name="origin" required placeholder="AMM">')}${field('To (airport / city)', '<input name="destination" required placeholder="BER">')}${field('Arrival date you booked', '<input name="arrival_date" type="date" required>')}</div>`,
    read: (fd) => ({ travel: { origin: fd.get('origin'), destination: fd.get('destination'), arrival_date: fd.get('arrival_date') } }),
  },
  arrived: { html: () => field('The day you landed', `<input name="arrival_date" type="date" value="${todayISO()}" required>`), read: (fd) => ({ arrived: true, arrival_date: fd.get('arrival_date') }) },
  move_in_date: { html: () => field('Move-in date on the Wohnungsgeberbestätigung', '<input name="move_in_date" type="date" required>'), read: (fd) => ({ move_in_date: fd.get('move_in_date') }) },
  insurance: {
    html: () => `<div class="grid2">${field('Provider', '<input name="provider" required placeholder="TK / AOK / Barmer">')}${field('Policy number', '<input name="policy_number" required>')}</div><p class="hint">Travel insurance is refused for enrolment — the robot checks the provider type.</p>`,
    read: (fd) => ({ insurance: { provider: fd.get('provider'), policy_number: fd.get('policy_number') } }),
  },
};

/* EXTERNAL cards: which world event the need maps to, and what the letter says. `arrived` is an input, not a world event. */
const WORLD = {
  'uniassist.decided': { event: 'uniassist.decided', label: 'uni-assist answered', html: () => field('Their decision', sel('decision', [['FORWARDED', 'Forwarded to the university'], ['VPD_ISSUED', 'VPD issued'], ['REJECTED_FORMAL', 'Rejected on formal grounds']])), read: (fd) => ({ decision: fd.get('decision') }) },
  'vpd.issued': { event: 'vpd.issued', label: 'The VPD arrived', html: () => '', read: () => ({}) },
  'admission.decided': { event: 'admission.decided', label: 'The university answered', html: () => `<div class="grid2">${field('Decision', sel('decision', [['ADMITTED', 'Admitted'], ['CONDITIONAL', 'Admitted with conditions'], ['REJECTED', 'Rejected']]))}${field('Conditions (one per line, if any)', '<textarea name="conditions"></textarea>')}${field('Reason (if rejected)', '<input name="reason">')}</div>`, read: (fd) => ({ decision: fd.get('decision'), conditions: String(fd.get('conditions') || '').split('\n').map((s) => s.trim()).filter(Boolean), reason: fd.get('reason') || '' }) },
  'visa.granted': { event: 'visa.decided', label: 'The mission answered', html: () => `<div class="grid2">${field('Decision', sel('decision', [['GRANTED', 'Visa granted'], ['REFUSED', 'Visa refused']]))}${field('Validity end printed on the sticker', '<input name="expiry" type="date">')}${field('Refusal reason (if refused)', '<input name="refusal_reason">')}</div>`, read: (fd) => ({ decision: fd.get('decision'), expiry: fd.get('expiry') || null, refusal_reason: fd.get('refusal_reason') || '' }) },
  'permit.issued': { event: 'permit.issued', label: 'The permit was issued', html: () => '', read: () => ({}) },
  'first_day': { event: 'firstday.reached', label: 'It was my first day', html: () => '', read: () => ({}) },
  'study.activated': { event: 'study.activated', label: 'My student account is active', html: () => '', read: () => ({}) },
};

function progressHTML(view) {
  const stages = view.stages || []; const idx = view.stage_index ?? -1;
  return `<div class="spine" aria-label="Application route">${stages.map((sg, i) => `<div class="st ${i < idx ? 'done' : i === idx ? 'now' : ''}">${i > 0 ? '<span class="seg"></span>' : ''}<span class="dot"></span><span class="lab">${esc(sg)}</span></div>`).join('')}</div>
  <div class="hint" style="margin-top:6px"><b>${esc(stages[idx] || '')}</b> · ${view.progress_pct ?? 0}% of the journey</div>`;
}
function errorHTML() {
  if (!S.lastError) return '';
  const e = S.lastError;
  return `<div class="panel" style="border-color:var(--blocked)"><b>The spine said no.</b> <span class="mono">${esc(e.rejected || '')}</span><p class="sub">${esc(e.message || '')}</p>${e.details ? `<details><summary>details</summary><pre class="json">${j(e.details)}</pre></details>` : ''}
  <button data-action="clear-error" class="ghost">dismiss</button></div>`;
}
function journeyLogHTML(last) {
  if (!last || !last.journey || !last.journey.length) return '';
  return `<details class="journey-log" open><summary>What the car did on this drive (${last.steps} step${last.steps === 1 ? '' : 's'}, ${esc(last.from)} → ${esc(last.to)})</summary><ul>${last.journey.map((s) => `<li class="${s.ok ? '' : 'bad'}">${s.ok ? '✓' : '✗'} <span class="mono">${esc(s.step)}</span>${s.gate ? ' · ' + tag(s.gate + ' gate', 'warn') : ''}${s.state_after ? ' → ' + esc(s.state_after) : ''}${s.error ? ' — ' + esc(s.error) : ''}</li>`).join('')}</ul></details>`;
}

function stopHTML(stop, c) {
  const kind = stop.kind; const need = stop.need || [];
  let body = '';
  if (kind === 'INPUT' || (kind === 'EXTERNAL' && need[0] === 'arrived')) {
    const f = FORMS[need[0]];
    body = f ? `<form data-form="drive" data-key="${esc(need[0])}">${f.html(c)}<div class="actions"><button class="primary big" type="submit">▶ Send and drive on</button></div></form>`
      : `<p class="empty">This card needs <code>${esc(need.join(', '))}</code> and the UI has no form for it yet (see docs/ui/UX.md §5). Resume hint: <code>${esc(stop.resume_hint)}</code></p>`;
  } else if (kind === 'UPLOAD') {
    if (need[0] === 'visa_documents') {
      body = `<form data-form="drive" data-key="visa_documents">${FORMS.visa_documents.html(c)}<div class="actions"><button class="primary big" type="submit">▶ Send and drive on</button></div></form>`;
    } else if (/HOLD/i.test(stop.title)) {
      body = heldDocsHTML(c, need);
    } else {
      body = filesFormHTML(need, 'drive');
    }
  } else if (kind === 'APPROVAL') {
    body = approvalCardHTML(stop.approval, true);
  } else if (kind === 'EXTERNAL') {
    const w = WORLD[need[0]];
    body = `<p class="hint">Nansen cannot see this portal or letter — portals stay human-driven in the beta. When it arrives, record it here. The ledger will say <i>you</i> reported it (a reported decision is never mistaken for an observed one).</p>` +
      (w ? `<form data-form="world" data-event="${w.event}">${w.html()}<div class="actions"><button class="primary big" type="submit">📬 ${esc(w.label)}</button></div></form>` : `<p class="empty">No form for <code>${esc(need[0])}</code> yet. Resume hint: <code>${esc(stop.resume_hint)}</code></p>`);
  } else if (kind === 'BLOCKED') {
    const pf = c.documents.preflight || {};
    const lines = need.map((n) => `<li><code>${esc(n)}</code></li>`).join('');
    const dl = /deadline/i.test(JSON.stringify(need)) ? `<p class="hint">The clock says <b>${todayISO()}</b>. If you are rehearsing a season, set the 📅 clock in the header to a date before the programme deadline and press Drive again. If this is real, the intake has closed: talk to a counsellor about the next intake.</p>${todayISO() > '2026-07-15' ? `<div class="actions"><button data-action="setclock" data-date="2026-04-01" class="primary">📅 Rehearsing? Set the clock to 1 April 2026 and drive again</button></div>` : ''}` : '';
    body = `<p>A deterministic rule (the robot floor) said no. Nansen never lets a model — or itself — override that. A human must look.</p><ul>${lines}</ul>${dl}
      ${pf.failures && pf.failures.length && /preflight/i.test(stop.title) ? `<details open><summary>preflight failures</summary><pre class="json">${j(pf.failures)}</pre></details>` : ''}
      ${/QC/i.test(stop.title) ? '<p><a href="#documents">Open Documents → fix the flagged files</a></p>' : ''}
      <div class="actions"><button data-action="drive" class="primary">▶ Try to drive again</button></div>`;
  } else if (kind === 'DONE') {
    const e = c.enrolment || {};
    body = `<p>🎓 Matriculation <b>${esc(e.matriculation_number || '—')}</b> · ${esc(e.semester || '')} · ${(e.courses || []).length} courses registered. Nothing left to drive. Deadlines, outreach and the ledger stay available.</p>`;
  }
  return `<section class="stop ${kind}"><div class="kind">${esc(KIND_WORD[kind] || kind)}</div><h2>${esc(stop.title)}</h2>${stop.detail ? `<p class="detail">${esc(stop.detail)}</p>` : ''}${body}
  ${stop.next_step ? `<p class="hint" style="margin-top:12px">then the robot runs <code>${esc(stop.next_step)}</code></p>` : ''}</section>`;
}
function filesFormHTML(types, formName) {
  const row = (t, i) => `<tr><td><input name="type_${i}" value="${esc(t)}" required></td><td>${sel(`lang_${i}`, LANGS, 'en')}</td><td style="text-align:center"><input type="checkbox" name="cert_${i}" style="width:auto"></td>
    <td><textarea name="content_${i}" placeholder="Paste the text of the scan (the beta stores text, not files — F-22)." required></textarea></td></tr>`;
  const list = types.length ? types : ['Passport'];
  return `<form data-form="${formName}" data-key="files"><table><thead><tr><th>Document type (as on the checklist)</th><th>Original language</th><th>Certified copy?</th><th>Content</th></tr></thead>
    <tbody>${list.map(row).join('')}</tbody></table>
    <p class="hint">Declare the type yourself; the AI reads the file and <i>proposes</i> what it sees. If it disagrees with your label the file goes on HOLD until you confirm or replace it — the AI never relabels a document.</p>
    <div class="actions"><button class="primary big" type="submit">⇧ Upload and drive on</button></div></form>`;
}
function heldDocsHTML(c, held) {
  const docs = (c.documents.items || []).filter((d) => d.status === 'HOLD');
  if (!docs.length) return `<p class="empty">Held types: ${esc(held.join(', '))} — but no HOLD item is on the record. Press Drive to re-check.</p>`;
  return docs.map((d) => docCardHTML(d, true)).join('') + `<div class="actions"><button data-action="drive" class="primary">▶ Drive again</button></div>`;
}
function approvalCardHTML(ap, live) {
  if (!ap) return '<p class="empty">No approval attached.</p>';
  const facts = Object.entries(ap.bound_paths || {}).map(([k, v]) => `<dt>${esc(k)}</dt><dd><code>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</code></dd>`).join('');
  const pol = Object.entries(ap.bound_policy || {}).map(([k, v]) => `${esc(k)}@${esc(v)}`).join(' · ');
  const status = ap.status || 'PENDING';
  const canSign = isOwner() && status === 'PENDING';
  return `<div class="facts"><dl style="margin:0"><dt>you are signing</dt><dd><b>${esc(ap.summary)}</b> ${tag(ap.scope + ' / ' + ap.op)} ${tag(status, status === 'PENDING' ? 'warn' : status === 'EXECUTED' ? 'ok' : status === 'INVALIDATED' ? 'bad' : 'info')}</dd>
    ${facts ? `<dt>bound to exactly these facts</dt><dd><dl style="margin:4px 0 0 10px">${facts}</dl></dd>` : ''}
    <dt>under these rule versions</dt><dd><code>${esc(pol || '—')}</code> · facts hash <code>${esc(ap.facts_hash)}</code></dd>
    <dt>requested by</dt><dd><code>${esc(ap.requested_by)}</code> at ${short(ap.requested_at)}${ap.approved_by ? ` · signed by <code>${esc(ap.approved_by)}</code> at ${short(ap.approved_at)}` : ''}${ap.executed_at ? ` · executed ${short(ap.executed_at)}` : ''}${ap.invalidated_reason ? ` · invalidated: ${esc(ap.invalidated_reason)}` : ''}</dd></dl></div>
    <p class="hint">A signature binds you to these exact facts under these rule versions. If any fact or rule changes before execution, the spine invalidates it and asks you again — nothing is ever executed on stale consent.</p>
    <div class="actions">${canSign ? `<button class="primary big" data-action="sign" data-id="${esc(ap.approval_id)}" data-live="${live ? 1 : 0}">✍ Sign ${esc(ap.approval_id)}${live ? ' and drive on' : ''}</button>`
      : status === 'PENDING' ? `<span class="tag warn">Only the case owner can sign this card.</span> <span class="hint">You are ${esc(S.me ? S.me.role : '')}. Share the card with the owner.</span>` : ''}</div>`;
}

VIEWS.today = async () => {
  await loadBundle();
  const { case: c, view, preview } = S.bundle;
  const stop = (S.last && S.last.case_id === c.case_id && S.last.stop) ? S.last.stop : preview.stop;
  let card;
  if (stop) card = stopHTML(stop, c);
  else card = `<section class="stop DONE" style="border-color:var(--brand)"><div class="kind" style="color:var(--brand)">▶ Ready — the car can move on its own</div><h2>Next: ${esc(preview.next.step)}</h2><p class="detail">${esc(preview.next.why)}${preview.next.gate ? ` — this step is the <b>${esc(preview.next.gate)}</b> gate; the car will stop for your signature.` : ''}</p>
    <div class="actions"><button data-action="drive" class="primary big">▶ Drive</button></div></section>`;
  const att = (view.attention || []).length ? `<div class="panel"><b>Needs attention</b> ${view.attention.map((a) => tag(a, 'warn')).join(' ')} <a href="#deadlines">deadlines →</a></div>` : '';
  return `<p class="kicker">// Your journey</p><h1>Today</h1><p class="sub">${esc(c.student.full_name || 'Student')} · ${esc(c.programmes.selected && c.programmes.selected.university || c.university || 'no programme yet')} · state <code>${esc(c.status)}</code></p>
  <div class="panel">${progressHTML(view)}</div>${errorHTML()}${card}${journeyLogHTML(S.last && S.last.case_id === c.case_id ? S.last : null)}${att}
  <p class="hint" style="margin-top:20px">The record: <a data-go href="/app/journey">journey</a> · <a data-go href="/app/approvals">approvals</a> · <a data-go href="/app/deadlines">deadlines</a> · <a data-go href="/app/ledger">ledger</a></p>
  <p class="hint">One button. The car drives every step the rules allow, then stops and tells you why. Every step is a normal service call on the spine (same events, same approvals, same rules) and the drive itself is one ledger row. Autopilot ${esc(preview.autopilot_version)}.</p>`;
};

/* ------------------------------------------------------------------ JOURNEY */
VIEWS.journey = async () => {
  await loadBundle();
  const { case: c, view } = S.bundle; const lc = view.lifecycle || {}; const mn = lc.main_next || {};
  return `<h1>Journey</h1><p class="sub">Where the case is, read from the spine — not from a model.</p>
  <div class="panel">${progressHTML(view)}<h3>Lifecycle</h3><p>State <b>${esc(lc.state)}</b> (${lc.state_index}/${lc.states_total}) <div class="bar"><i style="width:${lc.progress_pct || 0}%"></i></div></p>
  ${mn.event ? `<h3>Main next transition</h3><table><tr><th>event</th><td><code>${esc(mn.event)}</code> → <b>${esc(mn.to)}</b></td></tr><tr><th>who acts</th><td>${esc(mn.actor)}</td></tr><tr><th>evidence</th><td>${esc(mn.evidence)}</td></tr>
   <tr><th>required / missing</th><td>${(mn.required || []).map((r) => tag(r, (mn.missing || []).includes(r) ? 'bad' : 'ok')).join(' ')}</td></tr>
   ${(mn.documents || []).length ? `<tr><th>documents</th><td>${mn.documents.map((d) => tag(d)).join(' ')}</td></tr>` : ''}${mn.deadline ? `<tr><th>deadline</th><td>${esc(mn.deadline)}</td></tr>` : ''}
   ${(mn.failures || []).length ? `<tr><th>known failure modes</th><td>${mn.failures.map((f) => tag(f, 'warn')).join(' ')} — recovery: ${esc(mn.recovery || '')}${mn.escalation ? ' · escalation: ' + esc(mn.escalation) : ''}</td></tr>` : ''}</table>` : ''}
  ${(lc.outgoing || []).length > 1 ? `<details><summary>all ${lc.outgoing.length} possible next transitions</summary><ul>${lc.outgoing.map((o) => `<li><code>${esc(o.event)}</code> → ${esc(o.to)} (${esc(o.actor)})</li>`).join('')}</ul></details>` : ''}
  ${(lc.next_agents || []).length ? `<p class="hint">Agents that act next: ${lc.next_agents.map((a) => tag(a)).join(' ')}</p>` : ''}</div>
  <div class="panel"><h3>Ask about your case</h3><form data-form="explain" class="row"><input name="question" placeholder="Where am I and what happens next?" style="flex:1;min-width:240px"><button class="primary" type="submit">Ask</button></form>
  <div id="explain-out"></div><p class="hint">Answers are read from the case and the lifecycle table. If a model is connected it narrates them (cited rule ids only); without a model you get the robot's plain answer. Nothing you ask changes the case.</p></div>
  <div class="panel"><h3>Facts on record</h3><table>
   <tr><th>qualification</th><td>${esc(c.qualification.hzb_category || '—')} ${c.qualification.rule_id ? tag(c.qualification.rule_id + '@' + (c.qualification.rules_version || ''), 'info') : ''} <span class="hint">${esc(c.qualification.pathway || '')}</span></td></tr>
   <tr><th>programme</th><td>${c.programmes.selected && c.programmes.selected.programme_id ? `${esc(c.programmes.selected.university)} — ${esc(c.programmes.selected.field_of_study)} (${esc(c.programmes.selected.degree)}, ${esc(c.programmes.selected.language)})` : '—'}</td></tr>
   <tr><th>route</th><td>${esc(c.route.route || (c.route.proposal ? 'proposed: ' + c.route.proposal.application_route + ' (unconfirmed)' : '—'))}</td></tr>
   <tr><th>language</th><td>${esc(c.language.status || '—')} ${(c.language.required || []).map((r) => tag(r)).join(' ')}</td></tr>
   <tr><th>admission</th><td>${esc(c.admission.status)} ${(c.admission.conditions || []).map((x) => tag(x, 'warn')).join(' ')}</td></tr>
   <tr><th>finance</th><td>${esc(c.finance.status)} ${c.finance.amount_required ? `€${c.finance.amount_provided} of €${c.finance.amount_required} (${esc(c.finance.type)})` : ''}</td></tr>
   <tr><th>visa</th><td>${esc(c.visa.status)} ${c.visa.mission ? '· ' + esc(c.visa.mission) : ''} ${c.visa.appointment_date ? '· appointment ' + esc(c.visa.appointment_date) : ''}${c.visa.expiry ? ' · valid until ' + esc(c.visa.expiry) : ''}</td></tr>
   <tr><th>housing</th><td>${c.housing.secured && c.housing.secured.provider ? `${esc(c.housing.secured.type)} — ${esc(c.housing.secured.provider)} from ${esc(c.housing.secured.contract_start)}` : '—'}</td></tr>
   <tr><th>residence</th><td>${c.residence.anmeldung && c.residence.anmeldung.certificate ? 'Anmeldung ' + esc(c.residence.anmeldung.certificate) : '—'} ${c.residence.permit && c.residence.permit.status ? '· permit ' + esc(c.residence.permit.status) : ''}</td></tr>
   <tr><th>enrolment</th><td>${c.enrolment.matriculation_number ? `${esc(c.enrolment.matriculation_number)} · ${esc(c.enrolment.semester)}` : '—'}</td></tr>
   <tr><th>policy versions</th><td>${Object.entries(c.policy_versions || {}).map(([k, v]) => tag(k + '@' + v)).join(' ')}</td></tr></table></div>`;
};

/* ------------------------------------------------------------------ DOCUMENTS */
function docCardHTML(d, expanded = false) {
  const rd = d.reading || {}; const prop = rd.proposed || {}; const findings = d.findings || [];
  const st = d.status || ''; const cls = st === 'HOLD' ? 'bad' : st === 'VALIDATED' ? 'ok' : st === 'SUPERSEDED' ? '' : 'info';
  const canConfirm = isOwner() && Object.keys(prop).length && !rd.confirmed;
  const readingHTML = Object.keys(prop).length ? `<details ${expanded ? 'open' : ''}><summary>AI reading ${rd.confirmed ? tag('confirmed by you', 'ok') : tag(`proposal · ${esc(rd.reader || '')} · confidence ${Number(rd.confidence || 0).toFixed(2)}`, 'warn')}${rd.label_mismatch ? ' ' + tag('label mismatch', 'bad') : ''}</summary>
      <form data-form="confirm" data-doc="${esc(d.document_id)}"><div class="grid2">${Object.entries(prop).map(([k, v]) => field(k, `<input name="${esc(k)}" value="${esc(typeof v === 'object' ? JSON.stringify(v) : v)}" ${canConfirm ? '' : 'disabled'}>`)).join('')}</div>
      ${canConfirm ? '<div class="actions"><button class="primary" type="submit">Confirm (edit any value you know is wrong first)</button></div>' : rd.confirmed ? `<p class="hint">Confirmed ${short(rd.confirmed_at)}${rd.corrections && Object.keys(rd.corrections).length ? ' with corrections: ' + esc(JSON.stringify(rd.corrections)) : ''}.</p>` : '<p class="hint">Only the case owner can confirm an AI reading (R-AI-ADVISORY).</p>'}</form></details>` : '';
  const findHTML = findings.length ? `<ul>${findings.map((f) => `<li>${tag(f.severity, f.severity === 'BLOCK' ? 'bad' : 'warn')} <code>${esc(f.code)}</code> ${esc(f.detail || f.message || '')}</li>`).join('')}</ul>` : '';
  const replace = st === 'HOLD' ? `<details><summary>replace this file</summary><form data-form="replace" data-doc="${esc(d.document_id)}"><div class="grid2">${field('Type', `<input name="type" value="${esc(d.type)}">`)}${field('Language', sel('language', LANGS, d.original_language || 'en'))}
      <div class="field check"><input type="checkbox" name="certified" id="rc_${esc(d.document_id)}"><label for="rc_${esc(d.document_id)}">certified copy</label></div></div>${field('Content', '<textarea name="content" required></textarea>')}<div class="actions"><button class="primary" type="submit">Upload replacement</button></div></form></details>` : '';
  return `<div class="panel"><div class="row"><b>${esc(d.type)}</b> ${tag(st, cls)} ${tag(d.original_language || '?')} ${d.certified === true || d.certified === 'True' ? tag('certified', 'ok') : ''} ${d.needs_translation === true || d.needs_translation === 'True' ? tag('needs translation', 'warn') : ''} <span class="hint">${esc(d.document_id)} · ${short(d.upload_date, 10)}</span></div>
    ${d.verification_notes ? `<p class="hint">${esc(d.verification_notes)}</p>` : ''}${findHTML}${readingHTML}${replace}</div>`;
}
VIEWS.documents = async () => {
  await loadBundle();
  const c = S.bundle.case; const cl = c.documents.checklist || {}; const qc = c.documents.qc || {}; const pf = c.documents.preflight || {};
  const items = c.documents.items || [];
  return `<h1>Documents</h1><p class="sub">Your vault. The checklist comes from route + programme + country; the AI only <i>proposes</i> what it reads.</p>
  <div class="panel"><h3>Checklist</h3>${(cl.required || []).length ? (cl.required || []).map((r) => tag(r, (cl.missing || []).includes(r) ? 'bad' : (cl.held || []).includes(r) ? 'warn' : 'ok')).join(' ') : '<span class="empty">not built yet — it appears once the route is confirmed</span>'}
   ${(cl.missing || []).length ? `<p class="hint">missing: ${esc(cl.missing.join(', '))}</p>` : ''}${(cl.held || []).length ? `<p class="hint">on hold: ${esc(cl.held.join(', '))}</p>` : ''}</div>
  <div class="row" style="align-items:flex-start"><div class="panel" style="flex:1;min-width:260px"><h3>QC</h3>${qc.qc_status ? `${tag(qc.qc_status, qc.qc_status === 'PASS' ? 'ok' : 'bad')} checked ${qc.checked || 0} · reader ${esc(qc.reader || 'none')}${qc.needs_human ? ' ' + tag('needs human', 'warn') : ''}${(qc.issues || []).length ? `<pre class="json">${j(qc.issues)}</pre>` : ''}` : '<span class="empty">not run yet</span>'}</div>
  <div class="panel" style="flex:1;min-width:260px"><h3>Preflight</h3>${pf.checked ? `${tag(pf.passed ? 'PASSED' : 'FAILED', pf.passed ? 'ok' : 'bad')} ${pf.checked} checks${pf.for_university ? ' (university set)' : ''}${(pf.failures || []).length ? `<pre class="json">${j(pf.failures)}</pre>` : ''}${(pf.warnings || []).length ? `<details><summary>${pf.warnings.length} warning(s)</summary><pre class="json">${j(pf.warnings)}</pre></details>` : ''}` : '<span class="empty">not run yet</span>'}</div>
  <div class="panel" style="flex:1;min-width:200px"><h3>VPD</h3>${c.documents.vpd && c.documents.vpd.status ? `${tag(c.documents.vpd.status, c.documents.vpd.status === 'ISSUED' ? 'ok' : 'info')} ${esc(c.documents.vpd.vpd_id || '')}${c.documents.vpd.expiry ? ' · valid until ' + esc(c.documents.vpd.expiry) : ''}` : '<span class="empty">not requested</span>'}</div></div>
  <h2>Files (${items.length})</h2>${items.length ? items.map((d) => docCardHTML(d)).join('') : '<p class="empty">nothing uploaded yet</p>'}
  ${(c.documents.translations || []).length ? `<h2>Translations</h2><table><tr><th>document</th><th>from → to</th><th>translator</th><th>status</th></tr>${c.documents.translations.map((t) => `<tr><td>${esc(t.type)}</td><td>${esc(t.source_lang)} → ${esc(t.target_lang)}</td><td>${esc(t.translator || '')}</td><td>${tag(t.status, t.status === 'CERTIFIED' ? 'ok' : 'info')}</td></tr>`).join('')}</table>` : ''}
  <h2>Add files</h2><div class="panel">${filesFormHTML(cl.missing || [], 'ingest')}</div>`;
};

/* ------------------------------------------------------------------ APPROVALS */
VIEWS.approvals = async () => {
  await loadBundle();
  const aps = (await api('GET', `/case/${S.caseId}/approvals`)).approvals || [];
  const pending = aps.filter((a) => a.status === 'PENDING'); const rest = aps.filter((a) => a.status !== 'PENDING');
  return `<h1>Approvals</h1><p class="sub">Every gate the case has met. Only the owner signs; the spine binds each signature to exact facts and rule versions.</p>
  ${pending.length ? `<h2>Waiting for your signature (${pending.length})</h2>` + pending.map((a) => `<section class="stop APPROVAL"><div class="kind">✍ Approval</div><h2>${esc(a.summary)}</h2>${approvalCardHTML(a, false)}</section>`).join('') : '<div class="panel">Nothing is waiting for a signature.</div>'}
  <h2>History (${rest.length})</h2>${rest.length ? rest.slice().reverse().map((a) => `<details class="panel"><summary><b>${esc(a.summary)}</b> ${tag(a.status, a.status === 'EXECUTED' ? 'ok' : a.status === 'INVALIDATED' ? 'bad' : 'info')} <span class="hint">${esc(a.approval_id)} · ${short(a.requested_at, 10)}</span></summary>${approvalCardHTML(a, false)}</details>`).join('') : '<p class="empty">none yet</p>'}`;
};

/* ------------------------------------------------------------------ DEADLINES */
VIEWS.deadlines = async () => {
  await loadBundle();
  const c = S.bundle.case; const t = todayISO();
  const rows = (c.deadlines || []).filter((d) => d && d.due_date).slice().sort((a, b) => String(a.due_date).localeCompare(String(b.due_date)));
  return `<h1>Deadlines</h1><p class="sub">Computed by the deadline cascade from the programme's anchor date — never estimated by a model. Clock: <b>${t}</b>.</p>
  ${rows.length ? `<table><tr><th>due</th><th>what</th><th>kind</th><th>who</th><th>evidence</th><th>status</th></tr>${rows.map((d) => { const over = !d.completed && d.due_date < t; const soon = !d.completed && !over && d.due_date <= addDays(t, 14); return `<tr><td class="mono">${esc(d.due_date)}</td><td>${esc(d.type)}${d.notes ? `<div class="hint">${esc(d.notes)}</div>` : ''}</td><td>${esc(d.kind || '')}</td><td>${esc(d.actor || '')}</td><td>${esc(d.evidence || '')}</td><td>${d.completed ? tag('done', 'ok') : over ? tag('overdue', 'bad') : soon ? tag('due soon', 'warn') : tag('open')}</td></tr>`; }).join('')}</table>` : '<p class="empty">No deadlines yet — they appear once a programme is selected and the cascade runs.</p>'}`;
};
function addDays(iso, n) { const d = new Date(iso + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }

/* ------------------------------------------------------------------ OUTREACH */
VIEWS.outreach = async () => {
  await loadBundle();
  const b = await api('GET', q(`/case/${S.caseId}/outreach`));
  const c = S.bundle.case; const contacts = b.contacts || []; const threads = c.outreach.threads || [];
  const stCls = (s) => ({ DUE: 'bad', WAITING: 'info', ANSWERED: 'ok', PARKED: '', NEW: 'warn' }[s] || '');
  return `<h1>Outreach</h1><p class="sub">Who you asked, what you asked, when to follow up. You send every e-mail yourself; Nansen drafts, clocks and files. Rules ${esc(b.rules_version || '')}.</p>
  ${(b.next_actions || []).length ? `<div class="panel"><b>Today</b><ul>${b.next_actions.map((a) => `<li>${esc(a)}</li>`).join('')}</ul></div>` : ''}
  <h2>Threads (${(b.board || []).length})</h2>${(b.board || []).length ? `<table><tr><th>contact</th><th>question</th><th>sent / replies</th><th>follow-up due</th><th>status</th></tr>${b.board.map((r) => `<tr><td>${esc(r.contact)}<div class="hint">${esc(r.university)} · ${esc(r.kind)}</div></td><td>${esc(r.question)}</td><td>${r.touches} / ${r.replies}<div class="hint">last ${esc(r.last_sent || '—')}</div></td><td class="mono">${esc(r.due_on || '—')}</td><td>${tag(r.status, stCls(r.status))}</td></tr>`).join('')}</table>` : '<p class="empty">no threads yet</p>'}
  ${c.outreach.proposals && c.outreach.proposals.reply && !c.outreach.proposals.reply.confirmed ? replyProposalHTML(c.outreach.proposals.reply) : ''}
  <div class="row" style="align-items:flex-start">
   <div class="panel" style="flex:1;min-width:300px"><h3>Contacts (${contacts.length})</h3>${contacts.length ? `<table>${contacts.map((k) => `<tr><td><b>${esc(k.name)}</b><div class="hint">${esc(k.email)} · ${esc(k.kind)} · ${esc(k.university)}</div></td><td>${k.confirmed ? tag('confirmed', 'ok') : tag('proposal', 'warn')}</td></tr>`).join('')}</table>` : '<p class="empty">none</p>'}
    <details><summary>add a contact</summary><form data-form="contact"><div class="grid2">${field('Name', '<input name="name" required>')}${field('E-mail', '<input name="email" type="email" required>')}${field('Kind', sel('kind', ['ADMISSIONS_OFFICE', 'INTERNATIONAL_OFFICE', 'FACULTY', 'STUDIERENDENWERK', 'OTHER']))}${field('University', `<input name="university" value="${esc(c.programmes.selected && c.programmes.selected.university || '')}">`)}${field('Language', sel('language', [['de', 'German'], ['en', 'English']]))}${field('Source URL', '<input name="source_url">')}</div><div class="actions"><button class="primary" type="submit">Add</button></div></form></details>
    ${c.outreach.proposals && (c.outreach.proposals.contacts || []).length ? `<details><summary>${c.outreach.proposals.contacts.length} researched contact proposal(s)</summary><form data-form="confirm-contacts">${c.outreach.proposals.contacts.map((p) => `<div class="field check"><input type="checkbox" name="emails" value="${esc(p.email)}" id="pc_${esc(p.email)}"><label for="pc_${esc(p.email)}">${esc(p.name || p.email)} — ${esc(p.email)} (${esc(p.kind || '')})</label></div>`).join('')}<div class="actions"><button class="primary" type="submit" ${isOwner() ? '' : 'disabled'}>Confirm selected (owner)</button></div></form></details>` : ''}
    <details><summary>research contacts from a page</summary><form data-form="research">${field('Public URL of the programme/admissions page', '<input name="url" placeholder="https://www.tu.berlin/…">')}${field('…or paste the page text', '<textarea name="text"></textarea>')}<div class="actions"><button class="primary" type="submit">Research</button></div></form><p class="hint">Findings are proposals until you confirm them.</p></details></div>
   <div class="panel" style="flex:1;min-width:300px"><h3>Write</h3><form data-form="draft"><div class="grid2">${field('To', contacts.length ? sel('contact_id', contacts.map((k) => [k.contact_id, `${k.name} (${k.kind})`])) : '<input name="contact_id" placeholder="add a contact first" disabled>')}${field('Suggested questions for', sel('qkind', ['ADMISSIONS_OFFICE', 'INTERNATIONAL_OFFICE', 'FACULTY', 'STUDIERENDENWERK']) + '<button type="button" data-action="questions" class="ghost" style="margin-top:6px">suggest</button>')}</div>
    ${field('Question', '<textarea name="question" required placeholder="One question per e-mail."></textarea>')}<div id="qsuggest"></div><div class="actions"><button class="primary" type="submit" ${contacts.length ? '' : 'disabled'}>Draft</button></div></form><div id="draft-out"></div>
    <h3>A reply came in</h3><form data-form="reply"><div class="grid2">${field('Thread', threads.length ? sel('thread_id', threads.map((t) => [t.thread_id, `${t.thread_id} — ${(t.question || '').slice(0, 50)}`])) : '<input name="thread_id" disabled placeholder="no threads">')}${field('Received on', `<input name="received_at" type="date" value="${todayISO()}">`)}</div>${field('Paste the reply', '<textarea name="reply_text" required></textarea>')}<div class="actions"><button class="primary" type="submit" ${threads.length ? '' : 'disabled'}>Log reply</button></div></form></div></div>`;
};
function replyProposalHTML(p) {
  return `<section class="stop UPLOAD"><div class="kind">✎ Confirm what the reply means</div><h2>Reply on ${esc(p.thread_id)} (${esc(p.received_at)})</h2>
  <p class="detail">The AI proposes class <b>${esc(p.class)}</b>${p.summary ? ` — “${esc(p.summary)}”` : ''}${p.referred_contact ? ` · refers you to <code>${esc(p.referred_contact.email || JSON.stringify(p.referred_contact))}</code>` : ''}${p.reading && p.reading.needs_human ? ' ' + tag('needs human', 'warn') : ''}. Nothing lands on the record until you confirm.</p>
  <form data-form="confirm-reply" data-thread="${esc(p.thread_id)}"><div class="grid2">${field('Class', sel('reply_class', ['ANSWERED', 'PARTIAL', 'REFERRAL', 'REQUEST_INFO', 'UNCLEAR', 'AUTO_REPLY'], p.class))}${field('Summary in your words', `<input name="summary" value="${esc(p.summary || '')}">`)}
  ${p.referred_contact ? '<div class="field check"><input type="checkbox" name="add_referred_contact" id="arc"><label for="arc">add the referred contact</label></div>' : ''}</div><div class="actions"><button class="primary" type="submit" ${isOwner() ? '' : 'disabled'}>Confirm (owner)</button></div></form></section>`;
}

/* ------------------------------------------------------------------ LEDGER */
VIEWS.ledger = async () => {
  await loadBundle();
  const ev = (await api('GET', `/case/${S.caseId}/events`)).events || [];
  const actorCls = (a) => a.startsWith('student:') ? 'ok' : a.startsWith('svc:') ? 'info' : a.startsWith('delegate:') ? 'warn' : '';
  return `<h1>Ledger</h1><p class="sub">Append-only history. Every row names who acted and what it was based on; approvals are spoken only by the spine.</p>
  <table><tr><th>#</th><th>when</th><th>who</th><th>event</th><th>summary</th></tr>${ev.slice().reverse().map((e) => { const b = e.data && e.data.basis; return `<tr><td class="mono">${e.seq}</td><td class="mono">${short(e.ts)}</td><td>${tag(e.actor, actorCls(e.actor))}</td><td><code>${esc(e.event)}</code></td><td>${esc(e.summary)}${b && Object.keys(b).length ? `<details><summary>basis</summary><pre class="json">${j(b)}</pre></details>` : ''}</td></tr>`; }).join('')}</table>`;
};

/* ------------------------------------------------------------------ OPS (admin) */
VIEWS.ops = async () => {
  if (!isAdmin()) return '<h1>Ops</h1><p class="sub">Admin key required.</p>';
  const [health, harness, audit] = await Promise.all([api('GET', '/health'), api('GET', '/harness'), api('GET', '/audit/consistency')]);
  const hs = Object.entries(harness.harnessed || {});
  return `<h1>Ops</h1><p class="sub">Solo-dev cockpit: is the process healthy, are the leashes on, is every case consistent.</p>
  <div class="row" style="align-items:flex-start"><div class="panel" style="flex:1"><h3>Health</h3>${tag(health.ok ? 'ok' : 'down', health.ok ? 'ok' : 'bad')} ${health.cases} case(s) · ${health.advisory_agents} agents · ${esc(health.auth)}</div>
  <div class="panel" style="flex:1"><h3>Consistency scan</h3>${tag(audit.clean ? 'clean' : 'findings', audit.clean ? 'ok' : 'bad')} <details><summary>report</summary><pre class="json">${j(audit)}</pre></details></div></div>
  <div class="panel"><h3>Harness (${hs.length} agents)</h3><table><tr><th>agent</th><th>task</th><th>reader · model</th><th>calls</th><th>fallbacks</th><th>threshold</th></tr>${hs.map(([n, h]) => `<tr><td>${esc(n)}</td><td><code>${esc(h.task)}</code></td><td>${esc(h.reader || '')} · ${esc(h.model || '')}</td><td>${h.calls ?? ''}</td><td>${h.fallbacks ? tag(h.fallbacks, 'warn') : (h.fallbacks ?? '')}</td><td>${h.threshold ?? ''}</td></tr>`).join('')}</table><p class="hint">${esc(harness.note || '')}</p></div>
  <div class="panel"><h3>Open a case</h3><form data-form="pickcase" class="row"><input name="case_id" placeholder="CASE-…" value="${esc(S.caseId)}" style="flex:1"><button class="primary" type="submit">Open</button></form></div>`;
};

VIEWS.home = VIEWS.today;
VIEWS.vault = VIEWS.documents;
VIEWS.privacy = async () => {
  await loadBundle();
  const c = S.bundle.case; const cons = c.consents || {}; const cats = cons.categories || cons;
  const rows = ['admissions', 'visa', 'finance', 'housing', 'analytics', 'marketing'].map((k) => (k in cats || k in (c.consents || {})) ? `<tr><td>${k}</td><td>${cats[k] ? tag('granted', 'ok') : tag('not granted', 'bad')}</td></tr>` : '').join('');
  return `<h1>Privacy</h1><p class="sub">What Nansen may process, and the GDPR levers on your case. Every change here is a spine event — logged and versioned.</p>
  <div class="panel"><h3>Consents</h3><table><tr><th>purpose</th><th>state</th></tr>${rows}</table>
  <p class="hint">You gave these on the first card of your journey. Nothing is processed for an unticked purpose, and the robot re-reads them on every drive.${cons.updated_at ? ` Last change ${esc(String(cons.updated_at)).slice(0, 10)}.` : ''}${cons.retention_until ? ` Kept until ${esc(cons.retention_until)}, then deleted.` : ''}</p></div>
  <div class="row">
    <button class="primary" data-action="export" ${isOwner() ? '' : 'disabled'}>Export my data (DSAR)</button>
    <button class="danger" data-action="erase" ${isOwner() ? '' : 'disabled'}>Erase my personal data</button>
    ${isOwner() ? '' : '<span class="hint">Only the case owner can export or erase.</span>'}
  </div>
  <p class="hint">Erasure redacts name, e-mail and birthdate on the spine and revokes consents. The ledger keeps the fact that erasure happened — that is the law.</p>`;
};

/* ------------------------------------------------------------------ actions */
async function drive(inputs = {}) {
  S.lastError = null;
  // Remember what we handed the car: after the owner signs a gate card, the next drive re-sends the SAME inputs, because
  // some gated steps consume an input (visa_book needs appointment_date). The planner ignores inputs it no longer needs.
  S.lastInputs = inputs;
  const r = await api('POST', `/case/${S.caseId}/autopilot`, { inputs, today: S.today || null });
  S.last = r;
  const st = r.stop || {};
  toast(`${r.steps} step${r.steps === 1 ? '' : 's'} · ${r.from} → ${r.to} · stop: ${st.kind} — ${st.title}`, st.kind === 'BLOCKED');
  if (S.view !== 'home') go('/app/home');
}
const HANDLERS = {
  async create(fd) {
    const student = Object.fromEntries(['full_name', 'email', 'nationality', 'residence_country', 'education_country'].map((k) => [k, fd.get(k) || '']));
    const r = await api('POST', '/cases', { student, programme_id: fd.get('programme_id') || '' });
    S.key = r.owner_key; S.caseId = r.case_id; persist(); await loadMe();
    toast(`Case ${r.case_id} created. Your owner key is stored in this browser.`); go('/app/home');
  },
  async login(fd) { S.key = fd.get('key').trim(); S.caseId = (fd.get('case_id') || '').trim(); persist(); await loadMe(); go(S.caseId ? '/app/home' : (isAdmin() ? '/app/ops' : '/app/home')); },
  async pickcase(fd) { S.caseId = fd.get('case_id').trim(); persist(); location.hash = '#today'; },
  async drive(fd, form) { const key = form.dataset.key; const f = FORMS[key]; await drive(key === 'files' ? readFiles(fd) : f.read(fd, S.bundle.case)); },
  async world(fd, form) {
    const ev = form.dataset.event; const w = Object.values(WORLD).find((x) => x.event === ev);
    const r = await api('POST', `/case/${S.caseId}/world`, { event: ev, payload: w.read(fd) });
    toast(`${ev} recorded (${r.ok ? 'ok' : 'refusal recorded'}) — case is now ${r.status}`, !r.ok);
    await drive({});
  },
  async ingest(fd) { const r = await api('POST', `/case/${S.caseId}/documents`, readFiles(fd)); toast(`Uploaded — ${r.status}${(r.holds || []).length ? ` · ${r.holds.length} on hold` : ''}`); },
  async confirm(fd, form) {
    const accept = {}; for (const [k, v] of fd.entries()) accept[k] = v;
    const r = await api('POST', `/case/${S.caseId}/documents/${form.dataset.doc}/confirm`, { accept });
    toast(r.ok ? `Reading confirmed${Object.keys(r.corrections || {}).length ? ' with corrections' : ''}.` : (r.error || 'not confirmed'), !r.ok);
  },
  async replace(fd, form) {
    const file = { type: fd.get('type'), language: fd.get('language'), certified: fd.get('certified') === 'on', content: fd.get('content') };
    const r = await api('POST', `/case/${S.caseId}/documents/${form.dataset.doc}/replace`, { file }); toast(r.ok ? 'Replacement uploaded.' : (r.error || 'not replaced'), !r.ok);
  },
  async explain(fd) {
    const r = await api('POST', `/case/${S.caseId}/explain`, { question: fd.get('question') || 'Where am I?', today: S.today || null, record: false });
    const out = $('#explain-out'); if (!out) return;
    const v = r.view || {}; const mn = (v.lifecycle || {}).main_next || {};
    out.innerHTML = `<div class="facts">${r.explanation ? `<p>${esc(r.explanation)}</p><p class="hint">narrated · ${esc(r.explanation_status)}</p>` : `<p><b>Robot answer:</b> you are at <b>${esc(v.unified_status)}</b> (state ${esc(v.lifecycle_status)}, ${v.progress_pct}% of the journey). Next: <code>${esc(mn.event || '—')}</code> by ${esc(mn.actor || '—')}${(mn.missing || []).length ? `; still missing: ${esc(mn.missing.join(', '))}` : ''}.</p><p class="hint">No model narration (explanation_status: ${esc(r.explanation_status)}). This is the deterministic answer.</p>`}</div>`;
    throw new NoRender();
  },
  async contact(fd) { const body = Object.fromEntries(fd.entries()); const r = await api('POST', `/case/${S.caseId}/outreach/contacts`, body); toast(r.ok ? 'Contact added.' : (r.error || 'not added'), !r.ok); },
  async research(fd) { const body = fd.get('url') ? { urls: [fd.get('url')] } : { pages: [{ url: 'pasted', text: fd.get('text') || '' }] }; const r = await api('POST', `/case/${S.caseId}/outreach/research`, body); toast(`Research done: ${(r.proposals || r.contacts || []).length || 0} proposal(s). Confirm the ones you trust.`); },
  async 'confirm-contacts'(fd) { const r = await api('POST', `/case/${S.caseId}/outreach/contacts/confirm`, { emails: fd.getAll('emails') }); toast(r.ok ? 'Contacts confirmed.' : (r.error || 'not confirmed'), !r.ok); },
  async draft(fd) {
    const r = await api('POST', `/case/${S.caseId}/outreach/draft`, { contact_id: fd.get('contact_id'), question: fd.get('question'), today: S.today || null });
    const d = r.draft || {}; const out = $('#draft-out'); if (!out) return;
    out.innerHTML = `<div class="facts"><dt>to</dt><dd>${esc(d.to)}</dd><dt>subject</dt><dd><input id="d_subject" value="${esc(d.subject || '')}"></dd><dt>body ${d.status === 'none' ? tag('no model — write it yourself; the robot still clocks the thread', 'warn') : tag(`${d.words}/${d.cap} words · ${esc(d.language)}`, 'info')}</dt><dd><textarea id="d_body" style="min-height:160px">${esc(d.body || '')}</textarea></dd>
      ${(r.floor_findings || d.findings || []).length ? `<dt>checks</dt><dd><pre class="json">${j(r.floor_findings || d.findings)}</pre></dd>` : ''}
      <div class="actions"><button data-action="sent" data-contact="${esc(d.contact_id)}" data-question="${esc(d.question)}" class="primary">✉ I sent it (from my own mailbox)</button></div></div>`;
    throw new NoRender();
  },
  async reply(fd) { const r = await api('POST', `/case/${S.caseId}/outreach/reply`, { thread_id: fd.get('thread_id'), reply_text: fd.get('reply_text'), received_at: fd.get('received_at') || null }); toast(r.ok ? `Reply logged — proposed class ${(r.proposed || {}).class}. Confirm it below.` : (r.error || 'not logged'), !r.ok); },
  async 'confirm-reply'(fd, form) { const r = await api('POST', `/case/${S.caseId}/outreach/reply/confirm`, { thread_id: form.dataset.thread, reply_class: fd.get('reply_class'), summary: fd.get('summary') || null, add_referred_contact: fd.get('add_referred_contact') === 'on' }); toast(r.ok ? 'Reply confirmed.' : (r.error || 'not confirmed'), !r.ok); },
};
class NoRender extends Error {}
function readFiles(fd) {
  const files = []; for (let i = 0; i < 40; i++) { if (!fd.has(`type_${i}`)) break; files.push({ type: fd.get(`type_${i}`), language: fd.get(`lang_${i}`), certified: fd.get(`cert_${i}`) === 'on', content: fd.get(`content_${i}`) }); }
  return { files };
}
const ACTIONS = {
  async demo() { const r = await api('POST', '/cases/demo'); S.key = r.owner_key; S.caseId = r.case_id; persist(); await loadMe(); toast(`Demo case ${r.case_id} loaded (${r.status || 'ACTIVE_STUDENT'}).`); go('/app/home'); },
  async setclock(btn) { S.today = btn.dataset.date; S.last = null; persist(); paintChrome(); await drive({}); },
  async sample() {
    const f = $('form[data-form=create]'); if (!f) return;
    const v = { full_name: 'Layla Haddad', email: 'layla@example.com', nationality: 'Syrian', residence_country: 'Jordan', education_country: 'Syria' };
    for (const [k, val] of Object.entries(v)) { const i = f.querySelector(`[name=${k}]`); if (i) i.value = val; }
    throw new NoRender();
  },
  async drive() { await drive({}); },
  async sign(btn) {
    const ap = await api('POST', `/case/${S.caseId}/approve`, { approval_id: btn.dataset.id });
    toast(`Signed ${ap.approval_id} (${ap.status}).`);
    if (btn.dataset.live === '1') await drive(S.lastInputs || {});
  },
  async export() {
    const r = await api('GET', `/case/${S.caseId}/privacy/export`);
    const blob = new Blob([JSON.stringify(r.dsar, null, 2)], { type: 'application/json' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `${S.caseId}-dsar.json`; a.click(); URL.revokeObjectURL(a.href);
    toast('DSAR export downloaded.');
  },
  async erase() {
    if (!confirm('Erase your personal data on this case? This redacts name, e-mail and consents. It cannot be undone.')) return;
    const r = await api('POST', `/case/${S.caseId}/privacy/erase`);
    toast(r.ok ? 'Personal data erased.' : 'not erased', !r.ok);
  },
  async 'clear-error'() { S.lastError = null; },
  async questions() {
    const kind = $('select[name=qkind]').value; const r = await api('GET', `/case/${S.caseId}/outreach/questions?kind=${encodeURIComponent(kind)}`);
    const box = $('#qsuggest'); if (box) box.innerHTML = (r.questions || []).map((qq) => `<button type="button" class="ghost" data-action="pickq" style="margin:3px 4px 3px 0;font-size:13px">${esc(qq)}</button>`).join('');
    throw new NoRender();
  },
  async pickq(btn) { const ta = $('textarea[name=question]'); if (ta) ta.value = btn.textContent; throw new NoRender(); },
  async sent(btn) {
    const r = await api('POST', `/case/${S.caseId}/outreach/sent`, { contact_id: btn.dataset.contact, question: btn.dataset.question, subject: $('#d_subject').value, body: $('#d_body').value, sent_at: todayISO(), draft_status: 'manual' });
    toast(r.ok ? `Thread ${(r.thread || {}).thread_id} opened; follow-up is clocked.` : (r.error || 'not recorded'), !r.ok);
  },
};
async function runAction(fn, arg, src) {
  if (S.busy) return; S.busy = true; let rerender = true;
  const btn = src && (src.tagName === 'BUTTON' ? src : (src.querySelector ? src.querySelector('button[type=submit]') : null));
  if (btn) { btn.disabled = true; btn.classList.add('busy'); }
  try { await fn(arg); } catch (e) { if (e instanceof NoRender) rerender = false; else if (!(e instanceof ApiError)) { console.error(e); toast(e.message, true); } }
  finally { S.busy = false; if (rerender) render(); }
}
document.addEventListener('submit', (ev) => {
  const form = ev.target.closest('form[data-form]'); if (!form) return; ev.preventDefault();
  const h = HANDLERS[form.dataset.form]; if (!h) return;
  runAction((fd) => h(fd, form), new FormData(form), form);
});
document.addEventListener('click', (ev) => {
  const link = ev.target.closest('a[data-go]'); if (link) { ev.preventDefault(); go(link.getAttribute('href')); return; }
  const btn = ev.target.closest('[data-action]'); if (!btn) return; ev.preventDefault();
  const a = ACTIONS[btn.dataset.action]; if (a) runAction(a, btn, btn);
});
$('#signout').addEventListener('click', () => signOut());
$('#today').addEventListener('change', (ev) => { S.today = ev.target.value; persist(); S.last = null; render(); });
function afterRender() {
  const t = $('#main .stop h2') || $('#main h1');
  if (t) { t.setAttribute('tabindex', '-1'); t.focus({ preventScroll: true }); }
}

/* boot */
(async () => {
  if (S.key) { try { await loadMe(); } catch (_) { /* signOut already ran on 401 */ } }
  render();
})();
