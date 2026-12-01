/* TSE research workbench — all data comes from /api/*. No hardcoded numbers. */
'use strict';

const $ = id => document.getElementById(id);
const fmt = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : Number(n).toLocaleString('fa-IR', { maximumFractionDigits: 0 });
const fmt2 = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : Number(n).toLocaleString('fa-IR', { maximumFractionDigits: 2 });
const pct = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : (n >= 0 ? '+' : '') + (n * 100).toFixed(2) + '٪';
const cls = n => (n === null || n === undefined || isNaN(n)) ? 'mut' : (n > 0 ? 'up' : n < 0 ? 'down' : 'mut');
const esc = s => String(s ?? '').replace(/[<>&"]/g, c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' }[c]));
const fa = s => String(s ?? '').replace(/[0-9]/g, d => '۰۱۲۳۴۵۶۷۸۹'[d]);
const shortDate = d => fa(String(d ?? '').slice(0, 10));
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

/* Map a mouse event to SVG user coordinates. Using getScreenCTM().inverse()
   is essential: the SVG is width:100% and may be letterboxed by
   preserveAspectRatio, so rect.width alone puts the hover line in the wrong
   place on wide/narrow panels. */
function svgCoords(svg, ev) {
  const ctm = svg.getScreenCTM && svg.getScreenCTM();
  if (ctm && typeof ctm.inverse === 'function') {
    const p = svg.createSVGPoint ? svg.createSVGPoint() : new DOMPoint();
    p.x = ev.clientX; p.y = ev.clientY;
    const q = p.matrixTransform(ctm.inverse());
    return { x: q.x, y: q.y };
  }
  const r = svg.getBoundingClientRect();
  const vb = svg.viewBox && svg.viewBox.baseVal;
  return {
    x: (ev.clientX - r.left) / (r.width || 1) * (vb?.width || 980),
    y: (ev.clientY - r.top) / (r.height || 1) * (vb?.height || 340),
  };
}

const S = {
  overview: null, symbols: [], strategies: null, config: null,
  selected: null, detail: null, range: 120, theme: 'light',
  panel: 'assistant', state: null,
  explain: null, advisor: null, league: null, sens: null, goal: null, preview: null,
  advisorCore: null, advisorPreview: null,
  leagueLog: false, glossGroup: 'همه',
  lab: { items: null, audit: null, result: null },
};

async function get(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

/* ---------------- theme ---------------- */
(function initTheme() {
  const saved = localStorage.getItem('tse-theme');
  const prefersDark = matchMedia('(prefers-color-scheme: dark)').matches;
  S.theme = saved || (prefersDark ? 'dark' : 'light');
  document.documentElement.setAttribute('data-theme', S.theme);
})();
$('theme-btn').onclick = () => {
  S.theme = S.theme === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', S.theme);
  localStorage.setItem('tse-theme', S.theme);
  if (S.detail) drawChart();
  if (S.league) renderLeague(S.league);
  if (S.sens) renderSensitivity(S.sens);
};

/* ---------------- tabs ---------------- */
document.querySelectorAll('.tab').forEach(b => {
  b.onclick = () => showPanel(b.dataset.panel);
});
function showPanel(name) {
  S.panel = name;
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.panel === name));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + name));
  if (name === 'portfolio' || name === 'news') loadLegacy();
  if (name === 'symbol' && S.selected && !S.detail) loadSymbol(S.selected);
  if (name === 'league' && !S.league) loadLeague();
  if (name === 'lab' && !S.lab.items) loadLab();
  if (name === 'advisor') {
    if (!S.advisor) loadAdvisor();
    if (!S.sens) loadSensitivity();
  }
  if (name === 'advisor-core' && !S.advisorCore) loadAdvisorCore();
}

/* ---------------- overview ---------------- */
function renderOverview(o) {
  S.overview = o;
  const m = o.meta;
  $('mode-badge').textContent = m.trading_enabled ? 'معاملهٔ کاغذی فعال' : 'فقط رصد';
  $('mode-badge').className = 'badge ' + (m.trading_enabled ? 'open' : 'observe');
  $('market-badge').textContent = m.market === 'open' ? 'بازار باز' : 'بازار بسته';
  $('market-badge').className = 'badge ' + (m.market === 'open' ? 'open' : 'closed');
  const mismatch = m.scorer_actual !== m.scorer_declared;
  $('scorer-badge').textContent = 'امتیازدهنده: ' + (m.scorer_actual || '—') +
    (mismatch ? ' (اعلان‌شده: ' + m.scorer_declared + ')' : '');
  const dm = $('decision-badge');
  if (dm) {
    dm.textContent = 'تصمیم: ' + (m.decision_mode === 'llm' ? 'LLM (پژوهش)' : 'قاعدهٔ صریح');
    dm.className = 'badge ' + (m.decision_mode === 'llm' ? 'live' : 'observe');
  }
  $('clock').textContent = 'تهران ' + fa((m.server_time || '').slice(11));
  const fresh = m.data_freshness || {};
  const fb = $('freshness-badge');
  if (fb) {
    fb.textContent = 'داده: ' + (fresh.ok ? 'تازه' : 'کهنه');
    fb.className = 'badge ' + (fresh.ok ? 'live' : 'closed');
    fb.title = fresh.reason || '';
  }
  $('side-foot').textContent = fa(m.counts.bars_daily) + ' کندل · ' +
    fa(m.counts.news_symbols) + ' پیوند خبر · ' + fa(m.counts.events) + ' رویداد';
}

async function loadOverview() {
  try { renderOverview(await get('/api/overview')); $('conn').textContent = 'زنده'; }
  catch (e) { $('conn').textContent = 'قطع'; console.warn(e); }
}

/* ---------------- sidebar ---------------- */
function renderSidebar() {
  const q = $('search').value.trim().toLowerCase();
  const list = S.symbols.filter(x =>
    !q || (x.symbol || '').toLowerCase().includes(q) || (x.name || '').toLowerCase().includes(q));
  $('sym-count').textContent = fa(list.length) + ' نماد';
  $('sym-list').innerHTML = list.length ? list.map(x => {
    const sc = x.score;
    return `<div class="sym-item ${S.selected === x.symbol ? 'active' : ''}" data-sym="${esc(x.symbol)}">
      <div class="sym-rank">${sc ? fa(sc.rank) : '–'}</div>
      <div>
        <div class="sym-name">${esc(x.symbol)}</div>
        <div class="sym-sub">${esc(x.name || '')}</div>
      </div>
      <div class="sym-right">
        <div class="num" style="font-size:11px">${fmt(x.last)}</div>
        <div class="sym-pct ${cls(x.change_pct)}">${pct(x.change_pct)}</div>
      </div>
    </div>`;
  }).join('') : '<div class="empty">نتیجهای نیست</div>';

  document.querySelectorAll('.sym-item').forEach(el => {
    el.onclick = () => { S.selected = el.dataset.sym; S.detail = null; showPanel('symbol'); loadSymbol(S.selected); renderSidebar(); };
  });
}

async function loadSymbols() {
  try { S.symbols = (await get('/api/symbols')).symbols || []; renderSidebar(); }
  catch (e) { $('sym-list').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}
$('search').oninput = renderSidebar;

/* ---------------- assistant ---------------- */
function verdictClass(v) {
  if (v.includes('BEST')) return 'good';
  if (v.includes('IMPROVEMENT')) return 'mixed';
  return 'bad';
}
function evidencePairs(ev) {
  const keys = {
    ic: 'IC', auc: 'AUC', cagr: 'CAGR', cagr_vs_gold: 'CAGR مقابل طلا',
    sharpe: 'Sharpe', maxdd: 'MaxDD', oos_maxdd: 'MaxDD بروننمونه',
    total: 'بازده کل', trades: 'معاملات', excess: 'اضافه بازده',
    switches_per_year: 'سوئیچ/سال', delta_vs_control: 'نسبت به کنترل',
    zero_cost: 'بدون هزینه', best_gate: 'بهترین دروازه',
    annualised_excess: 'اضافه سالانه', resolved_rows: 'نمونهها',
  };
  return Object.entries(ev)
    .filter(([k]) => keys[k] && typeof ev[k] === 'number')
    .slice(0, 4)
    .map(([k, v]) => `<div>${keys[k]}<b class="${k === 'cagr_vs_gold' || k === 'excess' || k === 'annualised_excess' ? cls(v) : ''}">${Math.abs(v) < 2 ? pct(v) : fmt2(v)}</b></div>`)
    .join('');
}
function renderStrategies() {
  const c = S.strategies;
  const ctx = c.context;
  $('research-text').innerHTML =
    `<b>به زبان ساده:</b> تا امروز ${fa(ctx.strategies_tested_total)} استراتژی تست کردهایم. ` +
    `وقتی اینهمه روش را امتحان کنی، یکیشان حتی از روی شانس هم خوب به نظر میرسد — ` +
    `حدود شارپ ${fa(ctx.expected_max_sharpe_by_chance)} — در حالی که شارپ طلا ${fa(ctx.gold_sharpe)} بوده. ` +
    `پس «بالاترین سطر جدول» مدرک خوب بودن نیست. ` +
    `برای توضیح کامل هر اصطلاح و هر پارامتر به تب «مشاور من» برو.`;
  $('strategy-count').textContent =
    `${fa(c.counts.total)} استراتژی · ${fa(c.counts.live)} قابل اجرا · ${fa(c.counts.research)} فقط پژوهش`;

  $('strategy-grid').innerHTML = c.strategies.map(s => {
    const live = s.status === 'live';
    const active = live && (s.scorer === S.config.settings.scorer);
    return `<div class="strategy ${active ? 'selected' : ''}">
      <div class="strategy-top">
        <h3>${esc(s.name_fa)}</h3>
        <span class="verdict ${verdictClass(s.evidence.verdict)}">${esc(s.evidence.verdict)}</span>
      </div>
      <p>${esc(s.description)}</p>
      ${s.plain ? `<div class="plain-line"><b>به زبان ساده:</b> ${esc(s.plain)}</div>` : ''}
      <div class="evidence">${evidencePairs(s.evidence)}</div>
      <div class="strategy-foot">
        <span class="tag">${live ? 'قابل اجرا' : 'فقط پژوهش'}</span>
        <span>${esc(s.evidence.source || '')}</span>
        <button class="btn btn-sm" style="margin-inline-start:auto"
          ${live ? '' : 'disabled'} data-strategy="${esc(s.id)}">
          ${active ? 'انتخاب شده' : live ? 'انتخاب' : '—'}
        </button>
      </div>
    </div>`;
  }).join('');

  document.querySelectorAll('[data-strategy]').forEach(b => {
    b.onclick = async () => {
      const s = c.strategies.find(x => x.id === b.dataset.strategy);
      if (!s || !s.scorer) return;
      await saveConfig({ scorer: s.scorer });
      renderStrategies();
    };
  });
}

function renderGoals() {
  const goals = S.config?.goals || [];
  const grid = $('goal-grid');
  if (!grid) return;
  grid.innerHTML = goals.map(g => `<button class="goal ${S.goal === g.id ? 'active' : ''}" data-goal="${esc(g.id)}">
    <b>${esc(g.label)}</b>
    <span>${esc(g.plain)}</span>
    <em>${esc(g.honest_note)}</em>
  </button>`).join('');
  document.querySelectorAll('[data-goal]').forEach(b => {
    b.onclick = () => applyGoal(b.dataset.goal);
  });
}

function applyGoal(id) {
  const g = (S.config?.goals || []).find(x => x.id === id);
  if (!g) return;
  S.goal = id;
  Object.entries(g.patch).forEach(([k, v]) => {
    const el = $('cfg-' + k);
    if (!el) return;
    const t = S.config.tunables[k];
    if (t?.type === 'bool') el.checked = !!v;
    else el.value = v;
    const out = $('val-' + k);
    if (out) out.textContent = fa(v);
  });
  $('goal-note').innerHTML = `<b>${esc(g.label)}</b> روی فرم اعمال شد. ` +
    `هنوز ذخیره نشده است — با «پیشنمایش بدون ذخیره» اثر تاریخیاش را ببین یا مستقیم ذخیره کن.`;
  renderGoals();
  previewConfig();
}

function resetConfigForm() {
  if (!S.config) return;
  S.goal = null;
  Object.entries(S.config.tunables).forEach(([k, t]) => {
    const el = $('cfg-' + k);
    if (!el) return;
    const v = S.config.settings[k];
    if (t.type === 'bool') el.checked = !!v;
    else el.value = v;
    const out = $('val-' + k);
    if (out) out.textContent = fa(v);
  });
  $('goal-note').textContent = 'فرم به آخرین تنظیمات ذخیرهشده برگشت.';
  renderGoals();
  renderGoalPreview();
}

function renderGoalPreview() {
  const box = $('goal-preview');
  if (!box) return;
  const d = S.preview;
  if (!d) {
    box.innerHTML = '<div class="mut" style="font-size:11.5px">پیشنمایشی وجود ندارد. یک هدف انتخاب کن یا دکمهٔ «پیشنمایش بدون ذخیره» را بزن.</div>';
    return;
  }
  const h3 = (d.arms || []).find(a => a.id === 'h3_top1') || {};
  const mom = (d.arms || []).find(a => a.id === 'momentum_top1') || {};
  box.innerHTML = `<div class="goal-kpis">
      <div><span>h3 / طلا</span><b class="${cls(h3.cagr_vs_gold)}">${pct(h3.cagr_vs_gold)}</b></div>
      <div><span>مومنتوم / طلا</span><b class="${cls(mom.cagr_vs_gold)}">${pct(mom.cagr_vs_gold)}</b></div>
      <div><span>معاملات h3</span><b>${fa(h3.trades)}</b></div>
    </div>
    <div class="goal-disclose">${esc((d.preview?.note || '') + ' ' + (d.verdict?.message || ''))}</div>`;
}

async function previewConfig() {
  const box = $('goal-preview');
  if (!box) return;
  box.innerHTML = '<div class="loading">در حال محاسبهٔ replay تاریخی…</div>';
  try {
    const d = await get('/api/config/preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch: readConfigPatch(), window: 'all' }),
    });
    S.preview = d;
    renderGoalPreview();
    $('config-msg').textContent = 'پیشنمایش آماده شد';
  } catch (e) {
    S.preview = null;
    box.innerHTML = `<div class="err">${esc(e.message)}</div>`;
    $('config-msg').textContent = 'خطا در پیشنمایش';
  }
}

function renderConfig() {
  const c = S.config;
  const f = c.frozen;
  $('frozen-box').innerHTML = `
    <div><b>برچسب:</b> ${fa(f.label_barrier.up * 100)}٪ / ${fa(f.label_barrier.dn * 100)}٪ · ${fa(f.label_barrier.h)} جلسه · ${esc(f.label_barrier.unit)}</div>
    <div><b>آموزش:</b> ${esc(f.training)}</div>
    <div><b>کالیبراسیون:</b> ${esc(f.calibration)}</div>
    <div><b>اجرا:</b> ${esc(f.execution)}</div>
    <div><b>لغزش:</b> ${esc(f.slippage)}</div>
    <div><b>هزینه RT:</b> ${fa(f.cost_round_trip_main * 100)}٪ / تنش ${fa(f.cost_round_trip_stress * 100)}٪</div>
    <div><b>توقف:</b> ${f.kill_criteria.map(x => esc(x)).join(' · ')}</div>
    <div style="margin-top:8px;color:var(--ink-3)">${esc(f.source)}</div>`;

  $('config-form').innerHTML = Object.entries(c.tunables).map(([k, t]) => {
    const v = c.settings[k];
    let ctl;
    if (t.type === 'bool') {
      ctl = `<div class="switch"><input type="checkbox" id="cfg-${k}" ${v ? 'checked' : ''}><span class="range-val">${v ? 'فعال' : 'غیرفعال'}</span></div>`;
    } else if (t.type === 'enum') {
      ctl = `<select id="cfg-${k}">${t.options.map(o =>
        `<option value="${esc(o)}" ${o === v ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
    } else {
      ctl = `<div style="display:flex;align-items:center;gap:8px">
        <input type="range" id="cfg-${k}" min="${t.min}" max="${t.max}"
          step="${t.type === 'int' ? 1 : 0.01}" value="${v}">
        <span class="range-val" id="val-${k}">${fa(v)}</span></div>`;
    }
    const ex = t.explain || {};
    const rows = [
      ['یعنی چی؟', ex.plain], ['کمتر بگذارم', ex.low], ['بیشتر بگذارم', ex.high],
      ['اندازهگیری ما', ex.measured], ['مراقب باش', ex.risk], ['مثال', ex.example],
    ].filter(([, v]) => v);
    const range = t.options
      ? 'گزینهها: ' + t.options.map(esc).join('، ')
      : t.min !== undefined ? `بازهٔ مجاز: ${fa(t.min)} تا ${fa(t.max)}` : 'روشن / خاموش';
    const help = rows.length ? `<details class="help">
      <summary>این پارامتر یعنی چی؟ کم و زیادش چه نتایجی دارد؟</summary>
      <div class="help-body">
        ${rows.map(([k, v]) => `<div class="row"><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join('')}
        <div class="src-line">${range} · ${esc(ex.title || '')}</div>
      </div></details>` : '';
    return `<div class="field"><label>${esc(t.label)}<span class="hint">${esc(t.hint)}</span></label>${ctl}${help}</div>`;
  }).join('');

  Object.entries(c.tunables).forEach(([k, t]) => {
    const el = $('cfg-' + k);
    if (t.type !== 'enum' && t.type !== 'bool') {
      el.oninput = () => { const x = $('val-' + k); if (x) x.textContent = fa(el.value); };
    }
    if (t.type === 'bool') {
      el.onchange = () => { el.nextElementSibling.textContent = el.checked ? 'فعال' : 'غیرفعال'; };
    }
  });
}

function readConfigPatch() {
  const patch = {};
  Object.entries(S.config.tunables).forEach(([k, t]) => {
    const el = $('cfg-' + k);
    if (!el) return;
    if (t.type === 'bool') patch[k] = el.checked;
    else if (t.type === 'enum') patch[k] = el.value;
    else patch[k] = t.type === 'int' ? parseInt(el.value, 10) : parseFloat(el.value);
  });
  return patch;
}

async function saveConfig(patch) {
  try {
    const r = await get('/api/config', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    S.config.settings = r.settings;
    // Server-side league cache was invalidated by PUT /api/config; refresh any
    // open comparison so the numbers match the settings just saved.
    if (S.league) loadLeague();
    if (S.sens) loadSensitivity();
    return true;
  } catch (e) { console.warn(e); return false; }
}

$('save-config').onclick = async () => {
  const patch = readConfigPatch();
  const ok = await saveConfig(patch);
  const msg = $('config-msg');
  if (ok) {
    const label = (S.config.goals || []).find(g => g.id === S.goal)?.label;
    msg.textContent = 'ذخیره شد — از چرخهٔ بعدی اجرای کاغذی اعمال میشود' +
      (label ? ' · هدف: ' + label : '');
    msg.style.color = 'var(--up)';
    $('goal-note').innerHTML = '<b>تنظیمات ذخیره شد.</b> وضعیت بالا و محک استراتژیها حالا با همین تنظیمات بهروز میشوند.';
    renderConfig(); renderStrategies(); renderGoals();
  } else {
    msg.textContent = 'خطا در ذخیره';
    msg.style.color = 'var(--down)';
  }
  setTimeout(() => { msg.textContent = ''; }, 6000);
};

$('preview-config').onclick = previewConfig;
$('reset-config').onclick = resetConfigForm;

async function loadAssistant() {
  try {
    const [st, cf, ex] = await Promise.all([
      get('/api/strategies'), get('/api/config'), get('/api/explain')]);
    S.strategies = st; S.config = cf; S.explain = ex;
    renderStrategies(); renderGoals(); renderConfig(); renderGoalPreview(); renderGlossaryChips(); renderGlossary();
  } catch (e) {
    $('strategy-grid').innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
}

/* ---------------- candlestick chart (dependency-free SVG) ---------------- */
function drawChart() {
  const d = S.detail;
  const host = $('chart');
  if (!host || !d || !d.candles || !d.candles.length) return;
  const all = d.candles;
  const n = Math.min(S.range, all.length);
  const bars = all.slice(-n);
  const W = 980, H = 340, R = 66, L = 12, T = 12, B = 26;
  const PW = W - R - L, PH = 228, VH = 58;
  const cs = window.getComputedStyle(document.documentElement);
  const UP = cs.getPropertyValue('--up').trim() || '#0f7b3f';
  const DN = cs.getPropertyValue('--down').trim() || '#c02a2a';
  const GRID = cs.getPropertyValue('--line').trim() || '#e4e7ec';
  const INK3 = cs.getPropertyValue('--ink-3').trim() || '#8a93a1';
  const INK = cs.getPropertyValue('--ink').trim() || '#161a20';

  const lo = Math.min(...bars.map(b => b.low || b.px));
  const hi = Math.max(...bars.map(b => b.high || b.px));
  const pad = (hi - lo) * 0.06 || hi * 0.02;
  const y0 = lo - pad, y1 = hi + pad;
  const y = v => T + PH - (v - y0) / (y1 - y0) * PH;
  const step = PW / n;
  const bw = Math.max(1.5, Math.min(9, step * 0.62));
  const x = i => L + i * step + step / 2;
  const maxVol = Math.max(...bars.map(b => b.volume || 0), 1);

  let g = '';
  for (let k = 0; k <= 4; k++) {
    const v = y0 + (y1 - y0) * k / 4, yy = y(v);
    g += `<line x1="${L}" y1="${yy}" x2="${W - R}" y2="${yy}" stroke="${GRID}" stroke-width="1"/>
          <text x="${W - R + 6}" y="${yy + 4}" fill="${INK3}" font-size="10" direction="ltr" text-anchor="start">${fmt(v)}</text>`;
  }
  let bodies = '', vols = '';
  bars.forEach((b, i) => {
    const o = b.open ?? b.px, c = b.px ?? b.close, h = b.high ?? c, l = b.low ?? c;
    const col = c >= o ? UP : DN;
    const xc = x(i);
    bodies += `<line x1="${xc}" y1="${y(h)}" x2="${xc}" y2="${y(l)}" stroke="${col}" stroke-width="1"/>
      <rect x="${xc - bw / 2}" y="${Math.min(y(o), y(c))}" width="${bw}"
        height="${Math.max(1, Math.abs(y(o) - y(c)))}" fill="${col}" opacity="0.9"/>`;
    const vh = (b.volume || 0) / maxVol * VH;
    vols += `<rect x="${xc - bw / 2}" y="${T + PH + 18 + VH - vh}" width="${bw}"
      height="${vh}" fill="${col}" opacity="0.28"/>`;
  });
  const labels = [0, Math.floor(n / 3), Math.floor(2 * n / 3), n - 1].filter((v, i, a) => a.indexOf(v) === i);
  const xlabels = labels.map(i =>
    `<text x="${x(i)}" y="${H - 6}" fill="${INK3}" font-size="9.5" text-anchor="middle" direction="ltr">${esc(String(bars[i].date).slice(2))}</text>`).join('');

  host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="340" role="img"
      aria-label="نمودار کندل استیک ${esc(d.symbol)}" id="chart-svg" style="direction:ltr">
      ${g}
      <line x1="${L}" y1="${T + PH + 12}" x2="${W - R}" y2="${T + PH + 12}" stroke="${GRID}" stroke-width="1"/>
      ${vols}${bodies}${xlabels}
      <line id="crosshair" x1="0" y1="${T}" x2="0" y2="${T + PH}" stroke="${INK3}"
        stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
      <line id="crosshair-y" x1="${L}" y1="0" x2="${W - R}" y2="0" stroke="${INK3}"
        stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
    </svg>`;

  const svg = $('chart-svg'), tip = $('chart-tip'), cross = $('crosshair');
  const crossY = $('crosshair-y');
  svg.onmousemove = ev => {
    const p = svgCoords(svg, ev);
    const px = clamp(p.x, L, W - R);
    const py = clamp(p.y, T, T + PH);
    const i = clamp(Math.floor((px - L) / step), 0, n - 1);
    const b = bars[i];
    cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('opacity', '1');
    crossY.setAttribute('y1', py); crossY.setAttribute('y2', py); crossY.setAttribute('opacity', '1');
    tip.style.display = 'block';
    tip.innerHTML = `<b>${esc(b.date)}</b> · باز ${fmt(b.open ?? b.px)} · بالا ${fmt(b.high ?? b.px)} · پایین ${fmt(b.low ?? b.px)} · پایانی ${fmt(b.px)} · حجم ${fmt(b.volume)}`;
    const wrap = svg.parentElement.getBoundingClientRect();
    let left = ev.clientX - wrap.left + 12;
    if (left > wrap.width - 340) left = wrap.width - 350;
    tip.style.left = Math.max(4, left) + 'px';
    tip.style.top = '18px';
  };
  svg.onmouseleave = () => {
    tip.style.display = 'none';
    cross.setAttribute('opacity', '0');
    crossY.setAttribute('opacity', '0');
  };
}

/* ---------------- symbol detail ---------------- */
const SRC_LABEL = {
  company: 'نام شرکت', ticker: 'نماد', ticker_context: 'نماد + زمینهٔ بازار',
  ticker_weak: 'اشارهٔ ضعیف', model: 'مدل', ticker_context_strict: 'نماد تأییدشده',
  lexicon: 'واژگان', ollama: 'qwen محلی', llm: 'مدل GGUF',
};

function renderSymbol(d) {
  S.detail = d;
  const q = d.quote || {}, sc = d.score || {};
  const halted = d.halted
    ? `<span class="badge halt">متوقف — ${esc(d.halt_note || '')}</span>` : '';
  $('symbol-body').innerHTML = `
    <div class="sym-header">
      <div><h1>${esc(d.symbol)}</h1><div class="sub">${esc(d.name || '')} · ${esc(d.ins_code)}</div></div>
      ${halted}
      <div class="sym-price ${cls(q.change_pct)}">${fmt(q.last || q.close)}
        <span style="font-size:13px;font-weight:600">${pct(q.change_pct)}</span></div>
    </div>

    <div class="grid-3" style="margin-bottom:16px">
      <div class="kpi"><div class="l">رتبهٔ امتیاز</div><div class="v">${sc.rank ? fa(sc.rank) + ' / ' + fa(20) : '—'}</div><div class="s">${esc(sc.scorer || '')}</div></div>
      <div class="kpi"><div class="l">امتیاز / آستانه</div><div class="v" style="font-size:16px">${sc.score != null ? fmt2(sc.score) : '—'} / ${sc.threshold != null ? fmt2(sc.threshold) : '—'}</div><div class="s">${sc.gate_passed ? 'دروازه باز' : 'دروازه بسته'}</div></div>
      <div class="kpi"><div class="l">پوشش داده</div><div class="v" style="font-size:16px">${fa(d.coverage.candles)}</div><div class="s">کندل · ${fa(d.coverage.news_headlines)} خبر · ${fa(d.coverage.exchange_events)} رویداد رسمی</div></div>
    </div>

    <div class="card">
      <div class="card-head"><h2>نمودار قیمت</h2>
        <span class="note">${fa(d.candles.length)} کندل نمایش داده شده · ${esc(sc.detail || '')}</span></div>
      <div class="chart-ranges" id="chart-ranges">
        ${[['20','۱ ماه'],['60','۳ ماه'],['120','۶ ماه'],['240','۱ سال'],['1500','همه']].map(([v,l]) =>
          `<button data-range="${v}" class="${S.range == v ? 'active' : ''}">${l}</button>`).join('')}
      </div>
      <div class="chart-wrap"><div class="chart-tip" id="chart-tip"></div><div id="chart"></div></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><h2>اخبار مرتبط</h2>
          <span class="note">${fa(d.news_strict)} تأییدشده · ${fa(d.news_weak)} ضعیف</span></div>
        <div style="font-size:10.5px;color:var(--ink-3);padding:9px 14px;border-bottom:1px solid var(--line)">${esc(d.attribution_note)}</div>
        <div style="max-height:420px;overflow-y:auto">${renderNews(d.news)}</div>
      </div>
      <div class="card">
        <div class="card-head"><h2>رویدادهای رسمی ناظر</h2>
          <span class="note">${fa(d.coverage.exchange_events)} مورد</span></div>
        <div style="max-height:420px;overflow-y:auto">${renderExchange(d.exchange_events)}</div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h2>تاریخچهٔ تصمیمها</h2>
        <span class="note">${fa(d.coverage.decisions)} مورد</span></div>
      <div class="scroll"><table><thead><tr>
        <th>زمان</th><th>امتیاز</th><th>آستانه</th><th>امتیاز مرکززدایی (نمایشی)</th>
        <th>هزینه</th><th>اقدام</th><th>دلیل</th>
      </tr></thead><tbody>${renderSymbolDecisions(d.decisions)}</tbody></table></div>
    </div>`;

  $('chart-ranges').querySelectorAll('button').forEach(b => {
    b.onclick = () => { S.range = parseInt(b.dataset.range, 10); renderSymbol(d); };
  });
  drawChart();
}

function renderNews(items) {
  if (!items || !items.length) return '<div class="empty">خبری به این نماد متصل نشده — منبع خبر عمدتاً کلان است</div>';
  return items.map(n => {
    const dir = n.direction === 'positive' ? 'pos' : n.direction === 'negative' ? 'neg' : 'neu';
    const dirFa = n.direction === 'positive' ? 'مثبت' : n.direction === 'negative' ? 'منفی' : 'خنثی';
    const weak = (n.confidence || 0) < 0.55;
    return `<div class="news-item">
      <div class="news-meta">
        ${n.event_type ? `<span class="badge ${dir}">${esc(n.event_type)} · ${dirFa}</span>` : ''}
        <span class="src ${weak ? 'weak' : ''}">${esc(SRC_LABEL[n.source] || n.source || '')} · ${fmt2((n.confidence || 0) * 100)}٪</span>
        <span class="mut" style="font-size:10px">${shortDate(n.posted_at)}</span>
        ${n.model ? `<span class="tag">${esc(n.model)}</span>` : ''}
        ${n.symbol_source ? `<span class="tag">${esc(SRC_LABEL[n.symbol_source] || n.symbol_source)}</span>` : ''}
      </div>
      <div class="news-text">${esc((n.text || '').slice(0, 260))}</div>
    </div>`;
  }).join('');
}

function renderExchange(items) {
  if (!items || !items.length) return '<div class="empty">رویداد رسمی ثبت نشده</div>';
  return items.map(e => `<div class="news-item">
    <div class="news-meta">
      <span class="tag">${esc(e.event_type || '')}</span>
      <span class="mut" style="font-size:10px">${shortDate(e.gregorian)}</span>
    </div>
    <div class="news-text"><b>${esc(e.title || '')}</b><br>${esc((e.description || '').slice(0, 200))}</div>
  </div>`).join('');
}

function renderSymbolDecisions(items) {
  if (!items || !items.length) return '<tr><td colspan="7" class="empty">تصمیمی برای این نماد ثبت نشده</td></tr>';
  return items.map(d => `<tr>
    <td class="num mut">${fa((d.decided_at || '').slice(0, 16))}</td>
    <td class="num">${d.score_raw == null ? '—' : fmt2(d.score_raw)}</td>
    <td class="num mut">${d.threshold == null ? '—' : fmt2(d.threshold)}</td>
    <td class="num ${cls(d.expected_excess)}">${d.expected_excess == null ? '—' : pct(d.expected_excess)}</td>
    <td class="num mut">${d.cost == null ? '—' : pct(d.cost)}</td>
    <td><span class="tag ${(d.action || '').toLowerCase()}">${esc(d.action)}</span></td>
    <td class="reason">${esc(d.reason)}</td></tr>`).join('');
}

async function loadSymbol(sym) {
  $('symbol-body').innerHTML = '<div class="loading">در حال بارگذاری ' + esc(sym) + ' …</div>';
  try {
    const mc = S.config?.settings?.news_min_confidence;
    const q = `?candles=1500` + (mc === undefined ? '' : `&min_confidence=${encodeURIComponent(mc)}`);
    const d = await get(`/api/symbols/${encodeURIComponent(sym)}${q}`);
    renderSymbol(d);
  } catch (e) { $('symbol-body').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}

/* ---------------- legacy panels ---------------- */
async function loadLegacy() {
  try { S.state = await get('/api/state'); renderPortfolio(S.state); renderGlobalNews(S.state); }
  catch (e) { console.warn(e); }
}
function renderPortfolio(s) {
  const p = s.portfolio;
  $('kpis').innerHTML = [
    ['ارزش پرتفو', fmt(p.equity), 'شروع ' + fmt(p.start_cash), ''],
    ['بازده کل', pct(p.total_return), 'از ابتدا', cls(p.total_return)],
    ['نقد', fmt(p.cash), 'ریال', ''],
    ['ارزش سهام', fmt(p.market_value), 'به قیمت آخرین معامله', ''],
    ['پوزیشن باز', fa(p.positions.length), p.positions.length ? p.positions.map(x => x.symbol).join('، ') : 'بدون پوزیشن', ''],
  ].map(([l, v, sub, c]) => `<div class="kpi"><div class="l">${l}</div><div class="v ${c}">${v}</div><div class="s">${esc(sub)}</div></div>`).join('');

  $('positions').innerHTML = p.positions.length ? `<table><thead><tr>
    <th>نماد</th><th>تعداد</th><th>ورود</th><th>آخرین</th><th>ارزش</th><th>سود/زیان</th><th>بازده</th>
    </tr></thead><tbody>${p.positions.map(x => `<tr>
      <td class="sym">${esc(x.symbol)}</td><td class="num">${fmt(x.qty)}</td>
      <td class="num">${fmt(x.entry)}</td><td class="num">${fmt(x.last)}</td>
      <td class="num">${fmt(x.value)}</td><td class="num ${cls(x.pnl)}">${fmt(x.pnl)}</td>
      <td class="num ${cls(x.pnl_pct)}">${pct(x.pnl_pct)}</td></tr>`).join('')}</tbody></table>`
    : '<div class="empty">پوزیشن بازی نیست — موتور در حال ارزیابی است</div>';

  $('decisions').innerHTML = s.decisions.length ? s.decisions.map(d => `<tr>
    <td class="num mut">${fa((d.decided_at || '').slice(11, 19))}</td>
    <td class="sym">${esc(d.symbol) || '—'}</td>
    <td class="num">${d.score_raw == null ? '—' : fmt2(d.score_raw)}</td>
    <td class="num mut">${d.threshold == null ? '—' : fmt2(d.threshold)}</td>
    <td><span class="tag ${(d.action || '').toLowerCase()}">${esc(d.action)}</span></td>
    <td class="reason">${esc(d.reason)}</td>
    <td class="mut" style="font-size:10.5px">${esc(d.rule_hash)}</td></tr>`).join('')
    : '<tr><td colspan="7" class="empty">هنوز تصمیمی ثبت نشده</td></tr>';

  $('orders').innerHTML = s.orders.length ? s.orders.map(o => `<tr>
    <td class="num mut">${fa((o.created_at || '').slice(11, 19))}</td>
    <td class="sym">${esc(o.symbol)}</td>
    <td><span class="tag ${(o.side || '').toLowerCase()}">${esc(o.side)}</span></td>
    <td class="num">${fmt(o.qty)}</td><td class="num">${fmt(o.ref_price)}</td>
    <td><span class="tag">${esc(o.status)}</span></td>
    <td class="reason">${esc(o.note)}</td></tr>`).join('')
    : '<tr><td colspan="7" class="empty">سفارشی ثبت نشده</td></tr>';
}
function renderGlobalNews(s) {
  const m = s.meta;
  $('news-notice').textContent =
    `پیوند خبر به نماد فقط برای نمایش است و وارد موتور معامله نمیشود. ` +
    `منبع و اطمینان هر پیوند مشخص شده؛ «اشارهٔ ضعیف» یعنی نماد مبهم بدون زمینهٔ بازار.`;
  $('news-count').textContent = fa(m.counts.events) + ' رویداد · ' +
    fa(m.counts.news_symbols) + ' پیوند خبر · ' + fa(m.counts.news_raw) + ' خبر خام';
  const dirC = d => d === 'positive' ? 'pos' : d === 'negative' ? 'neg' : 'neu';
  const dirF = d => d === 'positive' ? 'مثبت' : d === 'negative' ? 'منفی' : 'خنثی';
  $('global-news').innerHTML = s.events.length ? s.events.map(e => `<div class="news-item">
    <div class="news-meta">
      <span class="badge ${dirC(e.direction)}">${dirF(e.direction)}</span>
      <span class="tag">${esc(e.event_type)}</span>
      ${e.symbol ? `<span class="badge pos">${esc(e.symbol)}</span>` : '<span class="tag">کلان — بدون نماد</span>'}
      <span class="mut" style="font-size:10px">${esc(e.channel)} · ${fa((e.posted_at || '').slice(0, 10))}</span>
    </div>
    <div class="news-text">${esc(e.text)}</div></div>`).join('')
    : '<div class="empty">رویدادی استخراج نشده</div>';
}

/* ---------------- shared SVG line chart (dependency-free) ---------------- */
const LEAGUE_COLORS = {
  gold: '#e0a91b', equal_weight: '#8895a7',
  momentum_top1: '#5b8def', h3_top1: '#a78bfa',
};
const SHORT = {
  gold: 'طلا', equal_weight: 'سبد مساوی',
  momentum_top1: 'مومنتوم', h3_top1: 'h3',
};

function multiLineChart(host, series, xLabels, opts = {}) {
  if (!host || !series.length || !xLabels.length) return;
  const W = 980, H = opts.height || 310, L = 12, R = 68, T = 14, B = 30;
  const PW = W - R - L, PH = H - T - B;
  const cs = getComputedStyle(document.documentElement);
  const GRID = cs.getPropertyValue('--line').trim() || '#e4e7ec';
  const INK3 = cs.getPropertyValue('--ink-3').trim() || '#8a93a1';
  const ACC = cs.getPropertyValue('--accent').trim() || '#2f5fd0';
  const tf = opts.log ? v => Math.log10(Math.max(v, 1e-4)) : v => v;
  const zero = opts.zero === undefined ? 1 : opts.zero;
  const vals = series.flatMap(s => s.values.filter(Number.isFinite));
  vals.push(zero);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (opts.log) lo = Math.max(lo, 1e-4);
  else lo = lo - (hi - lo) * 0.06;
  hi = hi + (hi - lo) * 0.06 + 1e-9;
  const y0 = tf(lo), y1 = tf(hi), span = (y1 - y0) || 1;
  const y = v => T + PH - (tf(v) - y0) / span * PH;
  const n = xLabels.length;
  const x = i => L + (n === 1 ? PW / 2 : i * PW / (n - 1));

  let grid = '';
  for (let k = 0; k <= 4; k++) {
    const raw = y0 + (y1 - y0) * k / 4, yy = T + PH - k * PH / 4;
    const disp = opts.log ? Math.pow(10, raw) : raw;
    const txt = opts.yLabel ? opts.yLabel(disp) : fmt2(disp);
    grid += `<line x1="${L}" y1="${yy}" x2="${W - R}" y2="${yy}" stroke="${GRID}" stroke-width="1"/>
      <text x="${W - R + 6}" y="${yy + 4}" fill="${INK3}" font-size="10" direction="ltr" text-anchor="start">${esc(txt)}</text>`;
  }
  const zy = Math.max(T, Math.min(T + PH, y(zero)));
  const zeroLine = `<line x1="${L}" y1="${zy}" x2="${W - R}" y2="${zy}"
    stroke="${ACC}" stroke-width="1.3" stroke-dasharray="5 4" opacity=".8"/>`;

  let paths = '';
  series.forEach(s => {
    const pts = s.values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    paths += `<polyline points="${pts}" fill="none" stroke="${s.color}" stroke-width="2"
      stroke-linejoin="round" stroke-linecap="round"/>`;
    s.values.forEach((v, i) => {
      const txt = opts.yLabel ? opts.yLabel(v) : fmt2(v);
      paths += `<circle cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.3" fill="${s.color}">
        <title>${esc(s.name)} · ${esc(String(xLabels[i]))} · ${esc(txt)}</title></circle>`;
    });
  });
  const labels = [0, Math.floor(n / 3), Math.floor(2 * n / 3), n - 1]
    .filter((v, i, a) => a.indexOf(v) === i);
  const xl = labels.map(i => `<text x="${x(i).toFixed(1)}" y="${H - 8}" fill="${INK3}"
    font-size="9.5" text-anchor="middle" direction="ltr">${esc(String(xLabels[i]))}</text>`).join('');

  const cid = `ml-${host.id || 'chart'}`;
  host.innerHTML = `<svg id="${cid}" viewBox="0 0 ${W} ${H}" width="100%" height="${H}"
      role="img" style="direction:ltr">${grid}${zeroLine}${paths}${xl}
      <line class="ml-cross-x" x1="0" y1="${T}" x2="0" y2="${T + PH}"
        stroke="${INK3}" stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
      <line class="ml-cross-y" x1="${L}" y1="0" x2="${W - R}" y2="0"
        stroke="${INK3}" stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
    </svg>
    <div class="chart-tip ml-tip"></div>
    <div class="legend">${series.map(s =>
      `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join('')}
      <span class="mut">خطچین = ${esc(opts.zeroLabel || 'خط مبنا')}</span></div>`;

  const svg = $(cid), tip = host.querySelector('.ml-tip');
  const cxLine = svg.querySelector('.ml-cross-x');
  const cyLine = svg.querySelector('.ml-cross-y');
  svg.onmousemove = ev => {
    const p = svgCoords(svg, ev);
    const mx = clamp(p.x, L, W - R);
    const my = clamp(p.y, T, T + PH);
    const i = clamp(n === 1 ? 0 : Math.round((mx - L) / (PW / (n - 1))), 0, n - 1);
    // Keep the line under the actual cursor; only the tooltip snaps to a point.
    cxLine.setAttribute('x1', mx); cxLine.setAttribute('x2', mx);
    cxLine.setAttribute('opacity', '1');
    cyLine.setAttribute('y1', my); cyLine.setAttribute('y2', my);
    cyLine.setAttribute('opacity', '1');
    tip.innerHTML = `<b>${esc(String(xLabels[i]))}</b>` + series.map(s => {
      const v = s.values[i];
      const txt = Number.isFinite(v) ? (opts.yLabel ? opts.yLabel(v) : fmt2(v)) : '—';
      return `<div>${esc(s.name)}: <b class="${cls(v)}">${esc(txt)}</b></div>`;
    }).join('');
    tip.style.display = 'block';
    const hr = host.getBoundingClientRect();
    let left = ev.clientX - hr.left + 12;
    if (left > hr.width - 260) left = hr.width - 270;
    tip.style.left = Math.max(4, left) + 'px';
    tip.style.top = '10px';
  };
  svg.onmouseleave = () => {
    tip.style.display = 'none';
    cxLine.setAttribute('opacity', '0');
    cyLine.setAttribute('opacity', '0');
  };
}

/* ---------------- strategy league ---------------- */
async function loadLeague() {
  const w = $('league-window').value, p = $('league-preset').value;
  $('league-msg').textContent = 'در حال محاسبه…';
  try {
    S.league = await get(`/api/benchmark?window=${encodeURIComponent(w)}&preset=${encodeURIComponent(p)}`);
    renderLeague(S.league);
    $('league-msg').textContent = '';
  } catch (e) { $('league-msg').textContent = 'خطا: ' + e.message; }
}

function renderLeague(d) {
  S.league = d;
  const w = d.window, g = d.gold, p = d.params;
  $('league-notice').innerHTML =
    `<b>چرا «بیشترین سود» معیار این جدول نیست.</b> در این دوره طلا ${fa(g.nominal_multiple.toFixed(2))} برابر شد؛ ` +
    `سود ریالی بدون مقایسه با طلا گمراهکننده است. همهٔ اعداد زیر «چند گرم طلا شدهای» هستند: ` +
    `۱٫۰۰ یعنی هماندازهٔ طلا، کمتر یعنی عقب ماندن. ` +
    `<b>${esc(d.verdict.message)}</b> ولی برندهٔ یک پنجره مدرک نیست — ` +
    `با ${fa(d.context.strategies_tested_total)} استراتژی، شانس محض هم شارپ ${fa(d.context.expected_max_sharpe_by_chance)} میسازد ` +
    `در حالی که شارپ طلا ${fa(d.context.gold_sharpe)} بوده است.`;
  $('league-meta').textContent =
    `${w.label} · ${fa(w.sessions)} جلسه · ${fa(w.start)} تا ${fa(w.end)} · محدود به ${esc(w.limited_by)}`;

  $('league-kpis').innerHTML = [
    ['ضریب رشد اسمی طلا', fa(g.nominal_multiple.toFixed(2)) + '×',
      `در همین ${fa(w.sessions)} جلسه`, ''],
    ['رشد سالانهٔ اسمی طلا', pct(g.nominal_cagr), 'به ریال؛ مبنای ما نیست', ''],
    ['هزینهٔ رفتوبرگشت', fa((p.cost_rt * 100).toFixed(2)) + '٪',
      `سهم سهام ${fa((p.sleeve * 100).toFixed(0))}٪ · بازنگری هر ${fa(p.rebalance_sessions)} جلسه`, ''],
    ['جلو زدن از طلا', fa(d.verdict.beating_count) + ' / ' + fa(d.verdict.total_count),
      p.preset === 'frozen' ? 'قاعدهٔ قفلشدهٔ پژوهش' : 'تنظیمات شما',
      d.verdict.beating_count ? '' : 'mut'],
  ].map(([l, v, sub, c]) =>
    `<div class="kpi"><div class="l">${esc(l)}</div><div class="v ${c}">${v}</div><div class="s">${esc(sub)}</div></div>`).join('');

  const v = d.validation || {};
  $('league-validation').innerHTML = v.available ?
    `<div class="validation ${v.comparable && v.matches ? '' : 'warn'}">
      <b>راستیآزمایی شبیهساز:</b> ${esc(v.note)}<br>
      عدد مرجع (کنترل R0، آزمایش ازپیشثبتشده): ${pct(v.reference_cagr_vs_gold)} ·
      بازپخش ما: ${pct(v.replay_cagr_vs_gold)} ·
      اختلاف ${fa((v.abs_diff * 100).toFixed(2))} واحد درصد.
      ${v.comparable && v.matches ? '✔ شبیهساز با آزمایش اصلی همخوان است.' : '⚠ با تنظیمات فعلی، مقایسه با R0 معنا ندارد.'}
    </div>` : '';

  const ordered = [d.arms.find(a => a.id === 'gold')]
    .concat(d.arms.filter(a => a.id !== 'gold').sort((a, b) => b.cagr_vs_gold - a.cagr_vs_gold));
  $('league-table').innerHTML = `<table><thead><tr>
      <th>رتبه</th><th>استراتژی</th><th>وضعیت</th>
      <th>سرمایهٔ نهایی<br>(بر حسب طلا)</th><th>نسبت به طلا</th>
      <th>بازده سالانه<br>نسبت به طلا</th><th>بدترین افت</th>
      <th>معاملات</th><th>هزینهٔ پرداختی</th>
    </tr></thead><tbody>${ordered.map((a, i) => {
      const isBase = a.id === 'gold';
      const bar = Math.max(2, Math.min(100, a.terminal_gold_wealth * 100));
      return `<tr>
        <td class="num mut">${isBase ? 'پایه' : fa(i)}</td>
        <td><b>${esc(a.name)}</b><div class="sym-sub">${esc(a.plain)}</div></td>
        <td><span class="tag">${a.status === 'baseline' ? 'خط مبنا' : a.status === 'live' ? 'قابل اجرا' : 'فقط پژوهش'}</span></td>
        <td class="num"><b>${fa(a.terminal_gold_wealth.toFixed(3))}</b></td>
        <td><div class="rank-bar ${a.cagr_vs_gold > 0 ? 'beat' : 'lose'}"><i style="width:${bar.toFixed(1)}%"></i></div></td>
        <td class="num ${cls(a.cagr_vs_gold)}"><b>${pct(a.cagr_vs_gold)}</b></td>
        <td class="num ${cls(a.max_drawdown)}">${pct(a.max_drawdown)}</td>
        <td class="num">${fa(a.trades)}</td>
        <td class="num mut">${fa((a.cost_paid * 100).toFixed(2))}٪</td></tr>`;
    }).join('')}</tbody></table>
    <div class="src-line">منبع: ${esc(d.sources.map(s => s.path).join(' · '))} · ${esc(g.note)}</div>`;

  drawLeagueChart(d);

  const years = d.arms[0].per_year.map(y => y.year);
  $('league-years').innerHTML = `<table><thead><tr><th>سال</th>${d.arms.map(a =>
    `<th>${esc(SHORT[a.id] || a.id)}</th>`).join('')}</tr></thead><tbody>${years.map((y, i) =>
    `<tr><td class="num">${fa(y)}</td>${d.arms.map(a => {
      const val = a.per_year[i] ? a.per_year[i].excess : null;
      return `<td class="num ${cls(val)}">${pct(val)}</td>`;
    }).join('')}</tr>`).join('')}</tbody></table>
    <div class="src-line">هر سلول: اضافه بازده همان سال نسبت به طلا. سالهای ناقص با همان تعداد جلسه محاسبه شدهاند.</div>`;

  $('league-disclosure').innerHTML =
    `<ul>${d.disclosure.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
     <div class="src-line">پارامترها: ${esc(JSON.stringify(d.params))}</div>`;
}

function drawLeagueChart(d) {
  const labels = d.arms[0].curve.map(p2 => String(p2.date).slice(2));
  const series = d.arms.map(a => ({
    name: SHORT[a.id] || a.id,
    color: LEAGUE_COLORS[a.id] || '#8895a7',
    values: a.curve.map(p2 => p2.w),
  }));
  multiLineChart($('league-chart'), series, labels,
    { log: S.leagueLog, zero: 1, zeroLabel: 'طلا = ۱٫۰۰', yLabel: fmt2, height: 330 });
  $('league-chart-note').innerHTML =
    `<button class="btn btn-sm" id="scale-btn">${S.leagueLog ? 'نمایش خطی' : 'نمایش لگاریتمی'}</button>`;
  $('scale-btn').onclick = () => { S.leagueLog = !S.leagueLog; renderLeague(d); };
}

/* ---------------- advisor + sensitivity + glossary ---------------- */
async function loadAdvisor() {
  try {
    S.advisor = await get('/api/advisor');
    renderAdvisor(S.advisor);
  } catch (e) { $('advisor-head').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}

function renderAdvisor(d) {
  $('advisor-head').innerHTML =
    `<div class="big">${esc(d.headline)}</div>
     <div class="small">میزان اطمینان: ${esc(d.confidence)} · ` +
    `همهٔ عددها از گزارشها و دادهٔ همین پروژه خوانده شدهاند، نه از حافظهٔ مدل.</div>`;

  $('advisor-numbers').innerHTML = d.numbers.map(n =>
    `<div class="kpi"><div class="l">${esc(n.label)}</div>
      <div class="v">${n.value === null || n.value === undefined ? '—' : fa(n.value)}${esc(n.unit)}</div>
      <div class="s">${esc(n.source)}</div></div>`).join('');

  $('advisor-sections').innerHTML = d.sections.map(s => `<div class="card adv-section">
    <div class="card-head"><h2>${esc(s.title)}</h2></div>
    <div class="card-body">
      ${s.body ? `<p>${esc(s.body)}</p>` : ''}
      ${s.bullets ? `<ul>${s.bullets.map(b => `<li>${esc(b)}</li>`).join('')}</ul>` : ''}
      ${s.source ? `<div class="src-line">منبع: ${esc(s.source)}</div>` : ''}
    </div></div>`).join('');

  $('advisor-checklist').innerHTML = d.checklist.map((q, i) =>
    `<div class="check-item"><span class="n">${fa(i + 1)}.</span><span>${esc(q)}</span></div>`).join('');

  $('advisor-disclaimer').innerHTML =
    `<b>هشدارها:</b> ${d.warnings.map(esc).join(' · ')}<br>${esc(d.disclaimer)}`;
  renderGlossaryChips(); renderGlossary();
}

async function loadSensitivity() {
  const p = $('sens-param').value, w = $('sens-window').value;
  $('sens-msg').textContent = 'در حال محاسبه…';
  try {
    S.sens = await get(`/api/sensitivity?param=${encodeURIComponent(p)}&window=${encodeURIComponent(w)}`);
    renderSensitivity(S.sens);
    $('sens-msg').textContent = '';
  } catch (e) { $('sens-msg').textContent = 'خطا: ' + e.message; }
}

function renderSensitivity(d) {
  const labels = d.points.map(p =>
    d.param === 'cost_rt' || d.param === 'sleeve'
      ? fa((p.value * 100).toFixed(1)) + '٪' : fa(p.value));
  $('sens-explain').innerHTML =
    `<div class="row"><b>یعنی چی؟</b><span>${esc(d.plain)}</span></div>
     <div class="row"><b>کم بگذاری</b><span>${esc(d.low)}</span></div>
     <div class="row"><b>زیاد بگذاری</b><span>${esc(d.high)}</span></div>
     <div class="row"><b>نتیجهٔ واقعی</b><span>${d.deltas.map(x =>
       `${esc(SHORT[x.id] || x.id)}: ${pct(x.from)} ←→ ${pct(x.to)} (تغییر ${pct(x.delta)})`).join(' · ')}</span></div>
     <div class="src-line">${esc(d.disclosure[0])} · ${esc(d.disclosure[2])}</div>`;

  const arms = d.points[0].arms.filter(a => a.id !== 'gold');
  const series = arms.map(a => ({
    name: SHORT[a.id] || a.id, color: LEAGUE_COLORS[a.id] || '#8895a7',
    values: d.points.map(p => (p.arms.find(x => x.id === a.id) || {}).cagr_vs_gold ?? 0),
  }));
  multiLineChart($('sens-chart'), series, labels,
    { zero: 0, zeroLabel: 'طلا = بدون اضافه بازده', yLabel: pct, height: 300 });

  $('sens-table').innerHTML = `<table><thead><tr><th>${esc(d.label)} (${esc(d.unit)})</th>${arms.map(a =>
    `<th>${esc(SHORT[a.id] || a.id)}</th>`).join('')}</tr></thead><tbody>${d.points.map((p, i) =>
    `<tr><td class="num"><b>${labels[i]}</b></td>${arms.map(a => {
      const v = (p.arms.find(x => x.id === a.id) || {}).cagr_vs_gold;
      return `<td class="num ${cls(v)}">${pct(v)}</td>`;
    }).join('')}</tr>`).join('')}</tbody></table>
    <div class="src-line">منبع: ${esc(d.sources.map(s => s.path).join(' · '))}</div>`;
}

function renderGlossaryChips() {
  if (!S.explain) return;
  const groups = ['همه'].concat(S.explain.groups);
  $('gloss-groups').innerHTML = groups.map(g =>
    `<button class="chip ${S.glossGroup === g ? 'active' : ''}" data-g="${esc(g)}">${esc(g)}</button>`).join('');
  document.querySelectorAll('[data-g]').forEach(b => {
    b.onclick = () => { S.glossGroup = b.dataset.g; renderGlossaryChips(); renderGlossary(); };
  });
}

function renderGlossary() {
  if (!S.explain) return;
  const q = $('gloss-search').value.trim().toLowerCase();
  const items = S.explain.glossary.filter(x =>
    (S.glossGroup === 'همه' || x.group === S.glossGroup) &&
    (!q || (x.term + ' ' + x.plain + ' ' + x.example + ' ' + x.why).toLowerCase().includes(q)));
  $('gloss-count').textContent = fa(items.length) + ' اصطلاح · ' + fa(S.explain.term_count) + ' کل';
  $('glossary').innerHTML = items.length ? items.map(x =>
    `<div class="gloss-item">
      <div class="gloss-term">${esc(x.term)}<span class="tag">${esc(x.group)}</span></div>
      <div class="gloss-plain">${esc(x.plain)}</div>
      <div class="gloss-ex"><b>مثال:</b> ${esc(x.example)}</div>
      <div class="gloss-why"><b>چرا مهم است:</b> ${esc(x.why)}</div>
    </div>`).join('') : '<div class="empty">نتیجهای نیست</div>';
}

/* ---------------- user rules / scripts lab ---------------- */
async function postJson(path, body) {
  const r = await fetch(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let d = {};
  try { d = await r.json(); } catch (e) { /* non-JSON error */ }
  if (!r.ok) {
    const err = new Error(d.error || `HTTP ${r.status}`);
    err.data = d; err.status = r.status;
    throw err;
  }
  return d;
}

function labPayload() {
  const id = $('lab-id').value.trim();
  return {
    id: id,
    kind: $('lab-kind').value,
    fmt: $('lab-fmt').value,
    name: $('lab-name').value.trim() || id,
    content: $('lab-editor').value,
    window: $('lab-window').value,
    preset: 'settings',
  };
}

function setLabErrors(errors, okMsg) {
  if (errors && errors.length) {
    $('lab-errors').innerHTML = `<div class="lab-errors"><ul>${errors.map(e =>
      `<li>${esc(e)}</li>`).join('')}</ul></div>`;
  } else {
    $('lab-errors').innerHTML = okMsg
      ? `<div class="lab-ok">${esc(okMsg)}</div>` : '';
  }
}

function labErrorText(e) {
  return (e.data && e.data.errors) || [e.message];
}

async function loadLab() {
  try {
    const [list, audit] = await Promise.all([
      get('/api/scripts'), get('/api/scripts/audit')]);
    S.lab.items = list.items || [];
    S.lab.audit = audit.items || [];
    $('lab-notice').innerHTML =
      '<b>پیش از نوشتن:</b> قاعده یا اسکریپت تو همیشه با برچسب ' +
      '<b>پژوهش کاربر / UNVALIDATED</b> ثبت میشود و نمیتواند خودش را «تأییدشده» ' +
      'یا «سودآور» معرفی کند. اسکریپت پایتون در یک فرایند جداگانه و محدود اجرا ' +
      'میشود: بدون شبکه، بدون دسترسی به فایلها، با محدودیت زمان و حافظه. ' +
      'در محیط لوکال ویندوز این محدودسازی لایهٔ دفاعی است؛ مرز سخت ایزولاسیون ' +
      'سرویس sandbox در Docker است.';
    renderLabList(); renderLabAudit(); renderLabHelp();
  } catch (e) {
    $('lab-notice').innerHTML = `<div class="err">${esc(e.message)}</div>`;
  }
}

function renderLabList() {
  const items = S.lab.items || [];
  $('lab-count').textContent = fa(items.length) + ' مورد ذخیرهشده';
  $('lab-list').innerHTML = items.length ? `<table><thead><tr>
    <th>شناسه</th><th>نام</th><th>نوع</th><th>rule_hash</th>
    <th>برچسب</th><th>عمل</th></tr></thead><tbody>${items.map(x => `<tr>
      <td class="sym">${esc(x.id)}</td><td>${esc(x.name)}</td>
      <td><span class="tag">${esc(x.kind)}</span></td>
      <td class="mut" style="font-size:10px" dir="ltr">${esc(x.rule_hash)}</td>
      <td><span class="verdict mixed">${esc(x.verdict || 'UNVALIDATED')}</span></td>
      <td><button class="btn btn-sm" data-load="${esc(x.id)}">بارگذاری</button>
          <button class="btn btn-sm" data-del="${esc(x.id)}">حذف</button></td>
    </tr>`).join('')}</tbody></table>`
    : '<div class="empty">چیزی ذخیره نشده — یک قاعده بنویس یا مثال را بارگذاری کن</div>';

  document.querySelectorAll('[data-load]').forEach(b => {
    b.onclick = async () => {
      try {
        const d = await get(`/api/scripts/${encodeURIComponent(b.dataset.load)}`);
        $('lab-id').value = d.id || ''; $('lab-name').value = d.name || '';
        $('lab-kind').value = d.kind || 'dsl'; $('lab-fmt').value = d.fmt || 'json';
        $('lab-editor').value = d.content || '';
        setLabErrors([], 'بارگذاری شد');
      } catch (e) { setLabErrors(labErrorText(e)); }
    };
  });
  document.querySelectorAll('[data-del]').forEach(b => {
    b.onclick = async () => {
      try {
        await fetch(`/api/scripts/${encodeURIComponent(b.dataset.del)}`,
                    { method: 'DELETE' });
        S.lab.items = null; await loadLab();
      } catch (e) { setLabErrors([e.message]); }
    };
  });
}

function renderLabAudit() {
  const rows = S.lab.audit || [];
  $('lab-audit-count').textContent = fa(rows.length) + ' اجرا';
  $('lab-audit').innerHTML = rows.length ? `<table><thead><tr>
    <th>زمان</th><th>مورد</th><th>نوع</th><th> rule_hash</th>
    <th>وضعیت</th><th>حکم</th><th>خلاصه</th></tr></thead><tbody>${rows.map(r =>
    `<tr><td class="num mut">${esc(r.timestamp)}</td>
      <td class="sym">${esc(r.artifact_id)}</td>
      <td>${esc(r.kind)}</td>
      <td class="mut" style="font-size:10px" dir="ltr">${esc(r.rule_hash || '—')}</td>
      <td>${r.ok ? 'اجرا شد' : 'خطا'}</td>
      <td><span class="verdict mixed">${esc(r.verdict || 'UNVALIDATED')}</span></td>
      <td class="mut" style="font-size:10px">${esc(JSON.stringify(r.metrics_summary || {}))}</td>
    </tr>`).join('')}</tbody></table>`
    : '<div class="empty">هنوز اجرایی ثبت نشده</div>';
}

function renderLabHelp() {
  const dsl = S.explain && S.explain.dsl;
  if (!dsl) return;
  $('lab-help').innerHTML =
    `<div class="notice info">فقط اعداد مجاز وارد قاعده میشوند؛ «همهٔ شرطها»،
      «یکی از شرطها» و «نقیض» تنها منطق موجود است. «وضعیت» و «حکم» را تو نمیتوانی
      تعیین کنی — سیستم همیشه research / UNVALIDATED میگذارد.</div>
     <div class="explain-box">${dsl.fields.map(f =>
       `<div class="row"><b>${esc(f.field)}</b><span>${esc(f.plain)}<br>
        <span class="mut">مثال: ${esc(f.example)} · ${esc(f.why)}</span></span></div>`).join('')}</div>
     <div class="src-line">معیارهای مجاز: ${dsl.supported_metrics.map(esc).join(' · ')}<br>
      عملگرها: ${dsl.supported_ops.map(esc).join(' · ')}</div>`;
}

function loadExample() {
  const dsl = S.explain && S.explain.dsl;
  if (!dsl) return;
  $('lab-kind').value = 'dsl'; $('lab-fmt').value = 'json';
  $('lab-id').value = 'example_rule'; $('lab-name').value = 'قاعدهٔ نمونه';
  $('lab-editor').value = JSON.stringify(dsl.example_spec, null, 2);
  setLabErrors([], 'قاعدهٔ نمونه بارگذاری شد — میتوانی آنرا ویرایش کنی');
}

async function validateLab() {
  setLabErrors([]);
  try {
    const d = await postJson('/api/scripts/validate', labPayload());
    setLabErrors([], d.rule_hash
      ? `قاعده معتبر است · rule_hash: ${d.rule_hash}`
      : 'اسکریپت معتبر است');
  } catch (e) { setLabErrors(labErrorText(e)); }
}

async function saveLab() {
  setLabErrors([]);
  try {
    const d = await postJson('/api/scripts', labPayload());
    S.lab.items = null; await loadLab();
    setLabErrors([], `ذخیره شد · ${d.artifact.rule_hash}`);
  } catch (e) { setLabErrors(labErrorText(e)); }
}

function renderLabResult(d) {
  const head = `<div class="lab-kv">
    <div>وضعیت<b>research</b></div>
    <div>حکم<b class="mut">UNVALIDATED</b></div>
    <div>rule_hash<b dir="ltr" style="font-size:11px">${esc(d.rule_hash || '—')}</b></div>
    <div>نوع<b>${esc(d.kind)}</b></div></div>`;
  let body = '';
  if (d.kind === 'dsl') {
    const a = d.result.arm || {};
    body = `<div class="lab-kv">
      <div>سرمایهٔ نهایی / طلا<b>${fa(Number(a.terminal_gold_wealth || 0).toFixed(3))}</b></div>
      <div>بازده سالانه نسبت به طلا<b class="${cls(a.cagr_vs_gold)}">${pct(a.cagr_vs_gold)}</b></div>
      <div>بدترین افت<b>${pct(a.max_drawdown)}</b></div>
      <div>تعداد معاملات<b>${fa(a.trades)}</b></div></div>
      <div class="src-line">پنجره: ${fa(d.result.window.sessions)} جلسه ·
       ${fa(d.result.window.start)} تا ${fa(d.result.window.end)} ·
       ${esc(d.result.verdict || 'UNVALIDATED')}</div>`;
  } else {
    const r = d.result || {};
    body = `<div class="lab-kv">
      <div>اجرا<b>${r.ok ? 'موفق' : 'خطا'}</b></div>
      <div>خطا<b>${esc((r.error && r.error.type) || '—')}</b></div>
      <div>زمان (ثانیه)<b>${fa(Number((r.stats || {}).wall_s || 0).toFixed(3))}</b></div>
      <div>محدودیتها<b style="font-size:10px">${esc((r.stats || {}).limits || '—')}</b></div></div>
      <pre class="lab-json">${esc(JSON.stringify(r.result, null, 2))}</pre>
      ${r.stdout ? `<pre class="lab-json">${esc(r.stdout)}</pre>` : ''}
      ${r.stderr ? `<pre class="lab-json">${esc(r.stderr)}</pre>` : ''}`;
  }
  $('lab-result').innerHTML = head + body;
}

async function runLab() {
  setLabErrors([]);
  $('lab-result').innerHTML = '<div class="loading">در حال اجرا…</div>';
  try {
    const d = await postJson('/api/scripts/run', labPayload());
    renderLabResult(d);
    const a = await get('/api/scripts/audit');
    S.lab.audit = a.items || [];
    renderLabAudit();
    setLabErrors([], 'اجرا و ثبت در سیاههٔ ممیزی انجام شد');
  } catch (e) {
    $('lab-result').innerHTML = `<div class="err">${esc(e.message)}</div>`;
    setLabErrors(labErrorText(e));
  }
}

/* ---------------- boot ---------------- */
$('league-run').onclick = () => loadLeague();
$('league-window').onchange = () => loadLeague();
$('league-preset').onchange = () => loadLeague();
$('sens-run').onclick = () => loadSensitivity();
$('sens-param').onchange = () => loadSensitivity();
$('sens-window').onchange = () => loadSensitivity();
$('gloss-search').oninput = renderGlossary;
$('lab-example').onclick = loadExample;
$('lab-validate').onclick = validateLab;
$('lab-save').onclick = saveLab;
$('lab-run').onclick = runLab;
$('lab-kind').onchange = () => {
  $('lab-fmt').value = $('lab-kind').value === 'python' ? 'py' : 'json';
};

(async function boot() {
  await Promise.all([loadOverview(), loadSymbols(), loadAssistant()]);
  if (S.symbols.length) { S.selected = S.symbols[0].symbol; renderSidebar(); }
  setInterval(loadOverview, 5000);
  setInterval(loadSymbols, 30000);
  setInterval(() => { if (S.panel === 'portfolio' || S.panel === 'news') loadLegacy(); }, 10000);
})();

/* ---------------- deterministic Advisor Core ---------------- */
function acParams() {
  return {
    universe: $('ac-universe').value,
    horizon: Number($('ac-horizon').value),
    scorer: $('ac-scorer').value,
    max_candidates: Number($('ac-max').value),
    risk_tolerance: $('ac-risk').value,
    min_liquidity: Number($('ac-min-liq').value),
    allow_halted: $('ac-allow-halted').value === 'true',
    as_of: $('ac-asof').value.trim(),
    weights: {
      primary: Number($('ac-w-primary').value),
      liquidity: Number($('ac-w-liq').value),
      quality: Number($('ac-w-quality').value),
    },
  };
}

async function loadAdvisorCore() {
  const msg = $('ac-msg');
  msg.textContent = 'در حال محاسبه…';
  try {
    const p = acParams();
    S.advisorCore = await get('/api/advisor/core?' + new URLSearchParams({
      universe: p.universe, horizon: p.horizon,
      scorer_name: p.scorer, max_candidates: p.max_candidates,
      risk_tolerance: p.risk_tolerance, min_liquidity: p.min_liquidity,
      allow_halted: p.allow_halted, as_of: p.as_of,
    }));
    renderAdvisorCore(S.advisorCore);
    msg.textContent = 'hash: ' + S.advisorCore.explanation_hash.slice(0, 16);
  } catch (e) {
    $('ac-head').innerHTML = `<div class="err">${esc(e.message)}</div>`;
    msg.textContent = '';
  }
}

function renderAdvisorCore(d) {
  $('ac-head').innerHTML =
    `<div class="big">Advisor Core — ${esc(d.contract.version)}</div>
     <div class="small">as_of: ${esc(d.as_of || '—')} · session: ${esc(d.session)} ·
     universe: ${fa(d.universe_size)} · scorer: ${esc(d.actual_scorer)} ·
     rule: ${esc(d.rule_hash)} · session_known: ${esc(d.session_known)} ·
     coverage: ${esc(d.coverage_usable)} ·
     ${fa(d.candidates.length)} کاندید قابل بررسی کاغذی</div>`;
  $('ac-candidates').innerHTML = d.candidates.map((c, i) => `<div class="card adv-section">
    <div class="card-head"><h2>${fa(i + 1)}) ${esc(c.symbol)} — ${fa(c.primary_score)}</h2>
      <span class="note">${esc(c.entry_context.status)}</span></div>
    <div class="card-body">
      <p><b>شواهد:</b> price ${esc(c.evidence.last_price ?? '—')} ·
        ref ${esc(c.evidence.reference_price ?? '—')} ·
        sessions ${fa(c.evidence.sessions)}</p>
      <p><b>سهم رتبه:</b> ${c.ranking_contributions.map(x =>
        esc(x.name) + '=' + fa(x.value) + '×' + fa(x.weight)).join(' · ')}</p>
      <p><b>کیفیت داده:</b> ${c.data_quality_flags.map(esc).join(' · ') || '—'}</p>
      <p><b>ریسک:</b> ${c.risk_flags.map(esc).join(' · ') || '—'}</p>
      <p><b>ورود:</b> ${esc(c.entry_context.execution || '—')} ·
        <b>خروج:</b> ${fa(c.exit_context.horizon_sessions)} جلسه · ${esc(c.exit_context.note)}</p>
      <p><b>پرتفو:</b> وزن نمایشی ${esc(c.portfolio_suggestion.illustrative_weight ?? '—')} ·
        ${esc(c.portfolio_suggestion.note)}</p>
      <p><b>پوشش:</b> session=${esc(c.coverage.session)} · usable=${esc(c.coverage.usable)} ·
        <b>uncertainty:</b> ${esc(c.uncertainty.confidence)}</p>
      <p><b>Primary advisor score:</b> ${fa(c.primary_score)} ·
        <b>Qwen (shadow):</b> ${esc(c.shadow_qwen_proposal.status || '—')}
        ${esc(c.shadow_qwen_proposal.action || '')} —
        ${esc(c.shadow_qwen_proposal.excluded_from_ranking ? 'never ranked' : 'check contract')}</p>
      <div class="src-line">explanation: ${esc(d.explanation_hash.slice(0, 16))}</div>
    </div></div>`).join('') || '<div class="card"><div class="card-body">هیچ کاندید قابلاستفادهای با این تنظیمات وجود ندارد.</div></div>';
}

async function previewAdvisorCore() {
  const base = acParams(), patch = {};
  const other = base.universe === 'live' ? 'research' : 'live';
  patch.universe = other;
  $('ac-msg').textContent = 'در حال پیشنمایش…';
  try {
    S.advisorPreview = await postJson('/api/advisor/core/preview', { base, patch });
    const d = S.advisorPreview;
    $('ac-preview-result').innerHTML = `<div class="card adv-section">
      <div class="card-head"><h2>تغییر پارامتر: ${esc(base.universe)} ← ${esc(other)}</h2>
        <span class="note">همان داده، فقط پارامتر عوض شد</span></div>
      <div class="card-body">
        <p>لیست قبل: ${d.before.candidates.map(esc).join(' · ') || '—'}</p>
        <p>لیست بعد: ${d.after.candidates.map(esc).join(' · ') || '—'}</p>
        <p>نتیجه: ${d.same_ranking ? 'بدون تغییر رتبه' : 'رتبه تغییر کرد'} · ${esc(d.note)}</p>
      </div></div>`;
    $('ac-msg').textContent = '';
  } catch (e) { $('ac-msg').textContent = 'خطا: ' + e.message; }
}

async function saveAdvisorCore() {
  $('ac-msg').textContent = 'در حال ذخیره…';
  try {
    const d = await postJson('/api/advisor/core/save', acParams());
    $('ac-msg').textContent = 'ذخیره شد: ' + d.report_hash.slice(0, 16);
  } catch (e) { $('ac-msg').textContent = 'خطا: ' + e.message; }
}

$('ac-load').onclick = loadAdvisorCore;
$('ac-preview').onclick = previewAdvisorCore;
$('ac-save').onclick = saveAdvisorCore;
