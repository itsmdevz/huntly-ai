/* Huntly AI dashboard. Every piece of lead data goes through textContent / setAttribute (never innerHTML),
   and links are only rendered when they are http(s). Works under a strict CSP (no inline script or style). */
'use strict';

const SVG = 'http://www.w3.org/2000/svg';
const GROUPS = {
  drafts: ['drafted', 'followup_1_drafted', 'followup_2_drafted'],
  waiting: ['sent', 'followup_1_sent', 'followup_2_sent'],
  replied: ['replied'],
  apply_ready: ['apply_ready'],
};
const TABS = [
  ['today', 'Today', '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>'],
  ['leads', 'Leads', '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.5 3-6 6.5-6s6.5 2.5 6.5 6M16 5a3.5 3.5 0 0 1 0 7M18 14c2.5.6 4 2.6 4 5"/>'],
  ['queue', 'Apply', '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>'],
  ['insights', 'Insights', '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'],
  ['run', 'Run', '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>'],
];
const TITLES = {
  today: 'Today', leads: 'Leads', queue: 'Apply queue', insights: 'Insights', run: 'Run Huntly',
};

let D = { leads: [], counts: {}, statuses: [], analytics: null };
let tab = 'today', filter = '', query = '', source = 'all', loaded = false, runNode = null, pollTimer = null;

const $ = (s) => document.querySelector(s);

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'vars') for (const [n, val] of Object.entries(v)) el.style.setProperty(n, val);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
function icon(path) {
  const s = document.createElementNS(SVG, 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('aria-hidden', 'true');
  const g = new DOMParser().parseFromString(`<svg xmlns="${SVG}">${path}</svg>`, 'image/svg+xml').documentElement;
  for (const n of [...g.childNodes]) s.append(document.importNode(n, true));
  return s;
}
function safeHref(u) {
  try { const p = new URL(u); return p.protocol === 'https:' || p.protocol === 'http:' ? p.href : ''; } catch { return ''; }
}
const words = (s) => String(s || '').replace(/_/g, ' ');
const pct = (x) => `${Math.round((x || 0) * 100)}%`;
const find = (id) => D.leads.find((l) => l.id === id);

async function api(path, body) {
  const opts = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opts);
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON error */ }
  if (!r.ok) {
    if (r.status === 401 && path !== '/api/login') showLogin();
    throw new Error(j.error || `Request failed (${r.status})`);
  }
  if (path === '/api/login') $('#logout').hidden = false;
  return j;
}

function showLogin() {
  if ($('#login-overlay')) return;
  $('#logout').hidden = true;
  const message = h('p', { class: 'login-error', role: 'alert', hidden: true });
  const password = h('input', { type: 'password', name: 'password', autocomplete: 'current-password', required: true, placeholder: 'Enter your password', 'aria-label': 'Password' });
  const submit = h('button', { class: 'btn login-submit', type: 'submit', text: 'Sign in' });
  const form = h('form', { class: 'login-form', onsubmit: async (event) => {
    event.preventDefault(); submit.disabled = true; submit.textContent = 'Signing in…'; message.hidden = true;
    try {
      await api('/api/login', { password: password.value });
      $('#login-overlay')?.remove(); $('#logout').hidden = false; password.value = ''; await load(true);
    } catch (error) {
      message.textContent = error.message; message.hidden = false;
    } finally { submit.disabled = false; submit.textContent = 'Sign in'; }
  } }, h('label', { class: 'login-label', text: 'Dashboard password' }), password, message, submit);
  const overlay = h('div', { id: 'login-overlay', class: 'login-overlay' },
    h('section', { class: 'login-card', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'login-title' },
      h('div', { class: 'login-mark', text: 'H' }),
      h('p', { class: 'login-eyebrow', text: 'HUNTLY WORKSPACE' }),
      h('h1', { id: 'login-title', text: 'Welcome back.' }),
      h('p', { class: 'login-copy', text: 'Sign in to access your private lead workspace.' }),
      form,
      h('p', { class: 'login-foot', text: 'Protected workspace · Secure session' })));
  document.body.append(overlay);
  password.focus();
}

function toast(text) {
  const t = h('div', { class: 'toast', text });
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 1800);
}
function tone(status) {
  if (['replied', 'meeting', 'won'].includes(status)) return 'win';
  if (['bounced', 'unsubscribed', 'lost'].includes(status)) return 'bad';
  if (['drafted', 'apply_ready', 'followup_1_drafted', 'followup_2_drafted'].includes(status)) return 'draft';
  if (['sent', 'applied', 'followup_1_sent', 'followup_2_sent'].includes(status)) return 'done';
  return '';
}
const chip = (status) => h('span', { class: `chip ${tone(status)}`, text: words(status) });
const scoreBox = (n) => h('span', { class: 'ring', vars: { '--p': Math.min(Math.max(n, 0), 100) } }, h('span', { text: String(n) }));
const empty = (title, text) => h('div', { class: 'empty' }, h('b', { text: title }), text);

/* ---------------------------------------------------------------- shell */

function renderNav() {
  const a = D.analytics ? D.analytics.next_actions : null;
  const badge = { queue: D.counts.apply_ready || 0, today: a ? a.replies.count : 0 };
  $('#nav').replaceChildren(
    h('div', { class: 'brand' }, logo(), 'Huntly'),
    ...TABS.map(([key, label, path]) => h('button', {
      class: 'tab', type: 'button', 'aria-current': key === tab ? 'page' : null, onclick: () => go(key),
    }, icon(path), label, badge[key] ? h('span', { class: 'badge', text: String(badge[key]) }) : null)),
    h('div', { class: 'rail-foot' }, h('span', { class: 'dot' }), D.demo ? 'Demo data' : 'Drafts only (safe)'),
  );
}
function logo() {
  const s = document.createElementNS(SVG, 'svg');
  s.setAttribute('viewBox', '0 0 32 32');
  s.setAttribute('aria-hidden', 'true');
  for (const [d, c] of [['M16 5v22', 'var(--accent)'], ['M9 11h14M9 16h9M9 21h12', 'var(--ink)']]) {
    const p = document.createElementNS(SVG, 'path');
    p.setAttribute('d', d); p.setAttribute('stroke', '#1a1300'); p.setAttribute('stroke-width', '2.6'); p.setAttribute('stroke-linecap', 'round');
    s.append(p);
  }
  return s;
}
function go(next, opts = {}) {
  tab = next;
  if (opts.filter !== undefined) filter = opts.filter;
  if (location.hash.slice(1) !== next) history.replaceState(null, '', `#${next}`);
  render();
  window.scrollTo({ top: 0 });
}
function render() {
  renderNav();
  $('#title').textContent = TITLES[tab];
  document.title = `${TITLES[tab]} · Huntly AI`;
  $('#subtitle').textContent = {
    today: 'What needs you right now, and how the pipeline is converting.',
    leads: 'Every lead, best score first. Open one to read the message or change its status.',
    queue: 'Job openings with no public email. Copy the message, apply on the site, then mark it applied.',
    insights: 'Which sources, scores and days produce replies.',
    run: 'Find new leads and write messages. Huntly only creates drafts; you press send.',
  }[tab];
  const views = { today: todayView, leads: leadsView, queue: queueView, insights: insightsView, run: runView };
  if (!loaded) { $('#view').replaceChildren(...[1, 2, 3].map(() => h('div', { class: 'skel' }))); return; }
  $('#view').replaceChildren(views[tab]());
  [...$('#view').querySelectorAll('.panel, .qcard, .figures')].forEach((el, i) => {
    el.classList.add('rise'); el.style.setProperty('--i', Math.min(i, 8));
  });
  countUp();
}
function countUp() {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  document.querySelectorAll('[data-n]').forEach((el) => {
    const to = +el.dataset.n, dec = +(el.dataset.dec || 0), suf = el.dataset.suffix || '', t0 = performance.now();
    const step = (t) => {
      const p = Math.min((t - t0) / 900, 1), v = to * (1 - Math.pow(1 - p, 3));
      el.textContent = v.toFixed(dec) + suf;
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

async function load(manual) {
  try {
    D = await api('/api/leads');
    loaded = true;
    $('#mode').textContent = D.demo ? 'Demo data' : 'Draft mode';
    $('#mode').classList.toggle('demo', !!D.demo);
    const href = safeHref(D.sheet_url);
    $('#sheet').hidden = !href;
    if (href) $('#sheet').href = href;
    const banner = $('#banner');
    banner.hidden = !D.stale;
    banner.textContent = D.stale ? 'Huntly is running. Showing the last saved view; refresh when it finishes.' : '';
    render();
    if (manual) toast('Refreshed');
  } catch (e) {
    loaded = true;
    const banner = $('#banner');
    banner.hidden = false; banner.className = 'banner bad';
    banner.textContent = `Could not load leads: ${e.message}. Run "huntly doctor" in the terminal to check your .env and Google sign-in.`;
    $('#view').replaceChildren();
  }
}

/* ---------------------------------------------------------------- today */

function figures(t) {
  const fig = (value, label, note, count) => h('div', { class: 'fig' },
    h('b', { text: value, 'data-n': count ? count[0] : null, 'data-suffix': count ? count[1] : null, 'data-dec': count ? count[2] : null }),
    h('span', { text: label }), note ? h('small', { text: note }) : null);
  return h('div', { class: 'figures rise' },
    fig(pct(t.reply_rate), 'Reply rate', `${t.replied} of ${t.contacted} contacted`, [Math.round(t.reply_rate * 100), '%', 0]),
    fig(String(t.leads), 'Leads in pipeline', `${t.found_this_week} found this week`, [t.leads, '', 0]),
    fig(String(t.avg_score), 'Average score', 'out of 100', [t.avg_score, '', 1]),
    fig(t.daily_limit ? `${t.sent_today}/${t.daily_limit}` : String(t.sent_today), 'Sent today', t.daily_limit ? 'daily cap' : 'emails'),
  );
}
function actionsPanel(a) {
  const rows = [
    ['replies', 'Replies to answer', 'Reply fast. This is where clients come from.', 'replied', 'win'],
    ['drafts', 'Drafts to review', 'Check each draft in Gmail, then press send.', 'drafts'],
    ['apply', 'Jobs to apply for', 'Messages are written. Paste and submit on the job site.', null],
    ['stale', 'Sent, no answer for 10+ days', 'Consider a last nudge or mark them lost.', 'waiting'],
  ];
  return h('div', { class: 'panel' }, h('h2', { text: 'Next actions' }), h('p', { class: 'sub', text: 'Most valuable first.' }),
    h('div', { class: 'actions' }, rows.map(([key, title, hint, f, cls]) => {
      const n = a[key].count;
      const go1 = () => { if (!n) return; key === 'apply' ? go('queue') : go('leads', { filter: f }); };
      return h('button', { class: `act ${n ? '' : 'zero'} ${n && cls ? 'urgent' : ''}`, type: 'button', onclick: go1, disabled: n ? null : true },
        h('span', { class: 'n', text: String(n) }), h('span', {}, h('strong', { text: title }), h('small', { text: hint })),
        n ? h('span', { class: 'go', text: key === 'apply' ? 'Open queue' : 'View' }) : h('span'));
    })));
}
function funnelPanel(f, withTitle = true) {
  const ramp = ['#6f5a1c', '#8a6a12', '#b08a1e', '#d4af37', '#e6c75a', '#f6e08f'];
  const top = Math.max(f[0].count, 1);
  const hint = { Found: 'All leads', Prepared: 'Message written', Contacted: 'Sent or applied', Replied: 'They answered', Meeting: 'Call booked', Won: 'Client' };
  return h('div', { class: 'panel' },
    withTitle ? h('h2', { text: 'Pipeline' }) : null,
    h('p', { class: 'sub', text: 'Each track is a stage; the clip length is how many leads got that far.' }),
    h('div', { class: 'tl' },
      h('div', { class: 'ruler' }, h('span'), h('div', { class: 'ticks' }, ['0', '25%', '50%', '75%', '100%'].map((t) => h('span', { text: t }))), h('span')),
      f.map((s, i) => h('div', { class: 'track', title: hint[s.stage] },
        h('span', { class: 'lab', text: s.stage }),
        h('div', { class: 'lane' }, h('div', { class: 'clip', vars: { '--w': `${Math.max(s.count / top * 100, 3)}%`, '--c': ramp[i], '--glow': i > 2 ? 'rgba(246,224,143,.35)' : 'rgba(212,175,55,.12)', '--i': i }, text: String(s.count) })),
        h('span', { class: 'pc', text: i === 0 ? '' : pct(s.of_previous) })))),
    h('p', { class: 'sub' }, 'Percent on the right is the share of the stage above that moved on.'));
}
function activityPanel(act, title = 'Leads found, last 30 days') {
  const max = Math.max(...act.map((d) => d.leads), 1);
  return h('div', { class: 'panel' }, h('h2', { text: title }),
    h('div', { class: 'bars', role: 'img', 'aria-label': `${act.reduce((a, d) => a + d.leads, 0)} leads in 30 days` },
      act.map((d, k) => h('i', { class: d.leads ? '' : 'zero', title: `${d.date}: ${d.leads}`, vars: { '--h': `${Math.max(d.leads / max * 100, 3)}%`, '--i': k } }))),
    h('div', { class: 'axis' }, h('span', { text: act[0].date.slice(5) }), h('span', { text: act[act.length - 1].date.slice(5) })));
}
function todayView() {
  const A = D.analytics;
  if (!D.leads.length) return h('div', { class: 'panel' }, empty('No leads yet', 'Open Run and press Run Huntly to find your first leads.'));
  return h('div', {}, figures(A.totals), h('div', { class: 'grid2' }, funnelPanel(A.funnel), actionsPanel(A.next_actions)), h('div', { class: 'gap' }), activityPanel(A.activity));
}

/* ---------------------------------------------------------------- leads */

function leadRow(l, i = 0, animate = false) {
  return h('button', { class: animate ? 'lead rise' : 'lead', vars: animate ? { '--i': Math.min(i, 12) * 0.5 } : null, type: 'button', onclick: () => openLead(l.id) },
    scoreBox(l.score),
    h('span', { class: 'who' }, h('b', { text: l.name || '(no name)' }), h('small', { text: `${l.title || l.url || ''} · ${l.source}` })),
    h('span', { class: 'contact', text: l.email || 'Apply through the link' }), chip(l.status));
}
function matches(l) {
  const set = GROUPS[filter];
  if (filter && !(set ? set.includes(l.status) : l.status === filter)) return false;
  return !query || `${l.name} ${l.title} ${l.email} ${l.source}`.toLowerCase().includes(query);
}
function leadsView() {
  const list = h('div', { class: 'list' });
  const count = h('span', { class: 'count' });
  const fill = (animate = false) => {
    const rows = D.leads.filter(matches);
    count.textContent = `${rows.length} lead${rows.length === 1 ? '' : 's'}`;
    list.replaceChildren(...(rows.length ? rows.map((l, i) => leadRow(l, i, animate)) : [empty('No matching leads', 'Clear the search or choose another status.')]));
  };
  let t;
  const search = h('input', { type: 'search', placeholder: 'Search name, role, email or source', value: query, 'aria-label': 'Search leads',
    oninput: (e) => { query = e.target.value.toLowerCase(); clearTimeout(t); t = setTimeout(fill, 120); } });
  const sel = h('select', { 'aria-label': 'Filter by status', onchange: (e) => { filter = e.target.value; fill(); } },
    h('option', { value: '', text: 'All statuses' }),
    ...Object.keys(GROUPS).filter((g) => g === 'drafts' || g === 'waiting').map((g) => h('option', { value: g, text: g === 'drafts' ? 'Drafts to review' : 'Sent, waiting' })),
    ...D.statuses.map((s) => h('option', { value: s, text: words(s) })));
  sel.value = filter;
  fill(true);
  return h('div', {}, h('div', { class: 'tools' }, search, sel, count), list);
}

function queueView() {
  const rows = D.leads.filter((l) => l.status === 'apply_ready');
  if (!rows.length) return h('div', { class: 'panel' }, empty('Nothing to apply for', 'Run Huntly to find openings. Messages appear here ready to paste.'));
  return h('div', {}, rows.map((l) => {
    const href = safeHref(l.url);
    return h('div', { class: 'qcard' },
      h('div', { class: 'qhead' }, scoreBox(l.score),
        h('div', { class: 't' }, h('b', { text: l.title || l.name }), h('small', { text: `${l.name}${l.budget ? ` · ${l.budget}` : ''}` })),
        h('div', { class: 'btns' },
          h('button', { class: 'btn sm', type: 'button', onclick: () => copy(l.id), text: 'Copy message' }),
          href ? h('a', { class: 'btn quiet sm', href, target: '_blank', rel: 'noopener noreferrer', text: 'Open job' }) : null,
          h('button', { class: 'btn quiet sm', type: 'button', onclick: () => mark([l.id], 'applied'), text: 'Mark applied' }),
          h('button', { class: 'btn quiet sm', type: 'button', onclick: () => mark([l.id], 'skipped'), text: 'Skip' }))),
      h('pre', { text: l.message }));
  }));
}

/* ---------------------------------------------------------------- insights */

function insightsView() {
  const A = D.analytics;
  if (!D.leads.length) return h('div', { class: 'panel' }, empty('No data yet', 'Insights appear after your first run.'));
  const maxRate = Math.max(...A.by_source.map((s) => s.reply_rate), 0.01);
  const src = h('div', { class: 'panel' }, h('h2', { text: 'Sources' }), h('p', { class: 'sub', text: 'Reply rate is replies divided by leads contacted.' }),
    h('div', { class: 'scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, ['Source', 'Leads', 'Contacted', 'Replied', 'Reply rate', 'Avg score'].map((c, i) => h('th', { class: i ? 'r' : '', text: c })))),
      h('tbody', {}, A.by_source.map((s) => h('tr', {},
        h('td', { class: 'name', text: s.source }), h('td', { class: 'r num', text: String(s.leads) }), h('td', { class: 'r num', text: String(s.contacted) }),
        h('td', { class: 'r num', text: String(s.replied) }),
        h('td', { class: 'r num' }, h('span', { class: 'meter' }, h('i', { vars: { '--w': `${s.reply_rate / maxRate * 100}%` } })), pct(s.reply_rate)),
        h('td', { class: 'r num', text: String(s.avg_score) })))))));
  const maxB = Math.max(...A.score_distribution.map((b) => b.leads), 1);
  const dist = h('div', { class: 'panel' }, h('h2', { text: 'Score mix' }), h('p', { class: 'sub', text: 'How many leads fall in each score band.' }),
    h('div', { class: 'dist' }, A.score_distribution.map((b, k) => h('div', {}, h('b', { text: String(b.leads) }), h('i', { vars: { '--h': `${b.leads / maxB * 78}%`, '--i': k } }), b.bucket))));
  const conv = h('div', { class: 'panel' }, h('h2', { text: 'Stage conversion' }),
    h('table', {}, h('tbody', {}, A.funnel.slice(1).map((s) => h('tr', {}, h('td', { text: s.stage }), h('td', { class: 'r num', text: String(s.count) }), h('td', { class: 'r num muted', text: `${pct(s.of_previous)} of previous` }))))));
  return h('div', {}, src, h('div', { class: 'grid2' }, dist, conv), h('div', { class: 'gap' }), activityPanel(A.activity, 'Leads found per day'));
}

/* ---------------------------------------------------------------- run */

function runView() {
  if (runNode) return runNode;
  const out = h('div', { id: 'runout' });
  const go1 = h('button', { class: 'btn', type: 'button', text: 'Run Huntly', onclick: () => startRun('run') });
  const lim = h('input', { type: 'number', value: '25', min: '1', max: '100', 'aria-label': 'Lead limit', class: 'w84' });
  const dry = h('input', { type: 'checkbox' }), fu = h('input', { type: 'checkbox', checked: true });
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Source' }, ['all', 'youtube', 'onlinejobs', 'remote', 'jobs'].map((s) =>
    h('button', { type: 'button', 'aria-pressed': String(s === source), text: s, onclick: (e) => {
      source = s; seg.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b === e.currentTarget)));
    } })));
  async function startRun(kind) {
    try {
      const r = await api(kind === 'sync' ? '/api/sync' : '/api/run', { source, limit: +lim.value || 25, dry_run: dry.checked, followups: fu.checked });
      if (!r.started) { toast(r.message); return; }
      go1.disabled = true; go1.textContent = 'Running…';
      poll();
    } catch (e) { toast(e.message); }
  }
  function poll() {
    clearInterval(pollTimer);
    const tick = async () => {
      let s;
      try { s = await api('/api/run/status'); } catch (e) { return; }
      if (s.running) { out.replaceChildren(h('div', { class: 'progress' }, h('i')), h('p', { class: 'sub', text: s.log })); return; }
      clearInterval(pollTimer); go1.disabled = false; go1.textContent = 'Run Huntly';
      if (s.error) { out.replaceChildren(h('p', { class: 'err', text: `Run failed: ${s.error}` })); return; }
      if (!s.report) { out.replaceChildren(); return; }
      const r = s.report;
      const m = [['Found', r.fetched], ['Drafts', r.drafted], ['To apply', r.apply_ready], ['Follow-ups', r.followups_drafted], ['Replies', r.replies], ['Duplicates', r.duplicates], ['Low score', r.low_score]];
      out.replaceChildren(
        h('p', { class: 'ok mt16', text: r.dry_run ? 'Finished. Dry run: nothing was saved.' : 'Finished.' }),
        h('div', { class: 'mini' }, m.map(([k, v], i) => h('div', { vars: { '--i': i } }, h('b', { text: String(v) }), h('span', { text: k })))),
        h('p', { class: 'sub', text: `Sources: ${Object.entries(r.source_counts).map(([k, v]) => `${k} ${v}`).join(', ') || 'none'}` }),
        ...r.errors.map((e) => h('p', { class: 'err', text: e })));
      if (!r.dry_run) load();
    };
    tick(); pollTimer = setInterval(tick, 2000);
  }
  runNode = h('div', { class: 'panel' }, h('h2', { text: 'Find new leads' }),
    h('p', { class: 'sub', text: 'Choose where to look. Nothing is sent until you press send in Gmail.' }), seg,
    h('div', { class: 'opts' }, h('label', {}, 'Limit', lim), h('label', {}, dry, 'Dry run (preview only)'), h('label', {}, fu, 'Follow-ups')),
    h('div', { class: 'btns' }, go1, h('button', { class: 'btn quiet', type: 'button', text: 'Sync Gmail and follow-ups', onclick: () => startRun('sync') })), out);
  return runNode;
}

/* ---------------------------------------------------------------- actions */

async function copy(id) {
  const text = (find(id) || {}).message || '';
  try { await navigator.clipboard.writeText(text); } catch {
    const a = h('textarea', { 'aria-hidden': 'true' }); a.value = text; document.body.append(a); a.select(); document.execCommand('copy'); a.remove();
  }
  toast('Copied');
}
async function mark(ids, status) {
  try { await api('/api/mark', { ids, status }); toast(`Marked ${words(status)}`); $('#dlg').close(); await load(); } catch (e) { toast(e.message); }
}
function openLead(id) {
  const l = find(id); if (!l) return;
  const href = safeHref(l.url), dlg = $('#dlg');
  dlg.replaceChildren(
    h('div', { class: 'dhead' }, scoreBox(l.score),
      h('div', { class: 'grow' }, h('h2', { text: l.name }), h('div', { class: 'kv', text: [l.title, l.source, l.budget, l.location].filter(Boolean).join(' · ') })), chip(l.status)),
    h('div', {}, l.email ? l.email : h('span', { class: 'muted', text: 'No public email' }), href ? ' · ' : null,
      href ? h('a', { href, target: '_blank', rel: 'noopener noreferrer', text: 'Open link' }) : null),
    l.subject ? h('p', { class: 'mt10' }, h('span', { class: 'muted', text: 'Subject: ' }), h('b', { text: l.subject })) : null,
    l.message ? h('pre', { text: l.message }) : null,
    l.notes ? h('p', { class: 'muted mt10', text: `Notes: ${l.notes}` }) : null,
    h('div', { class: 'label', text: 'Set status' }),
    h('div', { class: 'btns' }, ['applied', 'sent', 'replied', 'meeting', 'won', 'lost', 'skipped'].map((s) => h('button', { class: 'btn quiet sm', type: 'button', text: words(s), onclick: () => mark([l.id], s) }))),
    h('div', { class: 'btns end mt16' },
      l.message ? h('button', { class: 'btn sm', type: 'button', text: 'Copy message', onclick: () => copy(l.id) }) : null,
      h('button', { class: 'btn quiet sm', type: 'button', text: 'Close', onclick: () => dlg.close() })));
  dlg.showModal();
}

document.addEventListener('mousemove', (e) => {
  const c = e.target.closest && e.target.closest('.panel, .lead, .qcard, .act, .figures');
  if (c) { const r = c.getBoundingClientRect(); c.style.setProperty('--mx', `${e.clientX - r.left}px`); c.style.setProperty('--my', `${e.clientY - r.top}px`); }
});
$('#dlg').addEventListener('click', (e) => { if (e.target.id === 'dlg') e.target.close(); });
$('#refresh').addEventListener('click', () => load(true));
$('#logout').addEventListener('click', async () => {
  try { await api('/api/logout', {}); } catch (e) { /* local session may already have expired */ }
  showLogin();
});
window.addEventListener('hashchange', () => { const t = location.hash.slice(1); if (TITLES[t] && t !== tab) go(t); });
if (TITLES[location.hash.slice(1)]) tab = location.hash.slice(1);
render();
load();
