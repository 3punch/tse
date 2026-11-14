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

const S = {
  overview: null, symbols: [], strategies: null, config: null,
  selected: null, detail: null, range: 120, theme: 'light',
  panel: 'assistant', state: null,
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
  $('clock').textContent = 'تهران ' + fa((m.server_time || '').slice(11));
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
  $('research-text').textContent =
    `${fa(ctx.strategies_tested_total)} استراتژی تا امروز تست شده. با ${fa(ctx.sample_years)} سال داده، ` +
    `بیشترین شارپی که از شانس محض میگیری ${fa(ctx.expected_max_sharpe_by_chance)} است، ` +
    `در حالی که شارپ طلا ${fa(ctx.gold_sharpe)} بوده. ${ctx.warning}`;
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
    return `<div class="field"><label>${esc(t.label)}<span class="hint">${esc(t.hint)}</span></label>${ctl}</div>`;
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
    return true;
  } catch (e) { console.warn(e); return false; }
}

$('save-config').onclick = async () => {
  const ok = await saveConfig(readConfigPatch());
  $('config-msg').textContent = ok ? 'ذخیره شد — اجرای کاغذی بعدی اعمال میکند' : 'خطا در ذخیره';
  setTimeout(() => { $('config-msg').textContent = ''; }, 4000);
  if (ok) { renderConfig(); renderStrategies(); }
};

async function loadAssistant() {
  try {
    S.strategies = await get('/api/strategies');
    S.config = await get('/api/config');
    renderStrategies(); renderConfig();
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
    </svg>`;

  const svg = $('chart-svg'), tip = $('chart-tip'), cross = $('crosshair');
  svg.onmousemove = ev => {
    const rect = svg.getBoundingClientRect();
    const px = (ev.clientX - rect.left) / rect.width * W;
    const i = Math.max(0, Math.min(n - 1, Math.floor((px - L) / step)));
    const b = bars[i];
    cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('opacity', '1');
    tip.style.display = 'block';
    tip.innerHTML = `<b>${esc(b.date)}</b> · باز ${fmt(b.open ?? b.px)} · بالا ${fmt(b.high ?? b.px)} · پایین ${fmt(b.low ?? b.px)} · پایانی ${fmt(b.px)} · حجم ${fmt(b.volume)}`;
    const wrap = svg.parentElement.getBoundingClientRect();
    let left = ev.clientX - wrap.left + 12;
    if (left > wrap.width - 340) left = wrap.width - 350;
    tip.style.left = Math.max(4, left) + 'px';
    tip.style.top = '18px';
  };
  svg.onmouseleave = () => { tip.style.display = 'none'; cross.setAttribute('opacity', '0'); };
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

/* ---------------- boot ---------------- */
(async function boot() {
  await Promise.all([loadOverview(), loadSymbols(), loadAssistant()]);
  if (S.symbols.length) { S.selected = S.symbols[0].symbol; renderSidebar(); }
  setInterval(loadOverview, 5000);
  setInterval(loadSymbols, 30000);
  setInterval(() => { if (S.panel === 'portfolio' || S.panel === 'news') loadLegacy(); }, 10000);
})();
