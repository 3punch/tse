/* همراه سرمایه — polished analytical dashboard.
   All numbers come from /api/*. No trading controls, no hardcoded data. */

'use strict';

const $ = id => document.getElementById(id);
const LANG = localStorage.getItem('tse-lang') === 'en' ? 'en' : 'fa';
const EN = LANG === 'en';
const EN_DICT = (window.TSE_I18N && window.TSE_I18N.en) || {};
const EN_RULES = (window.TSE_I18N && window.TSE_I18N.rules) || [];
const LRI = '\u2066', PDI = '\u2069';
const DISPLAY_SYMBOL = { GOLD: 'طلا', USD: 'دلار' };
const symLabel = s => EN ? (s === 'GOLD' ? 'Gold' : s === 'USD' ? 'USD' : s) : (DISPLAY_SYMBOL[s] || s);
const iso = value => EN ? value : LRI + value + PDI;
const fmt = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : iso(Number(n).toLocaleString(EN ? 'en-US' : 'fa-IR', { maximumFractionDigits: 0 }));
const fmt2 = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : iso(Number(n).toLocaleString(EN ? 'en-US' : 'fa-IR', { maximumFractionDigits: 2 }));
const pct = n => (n === null || n === undefined || isNaN(n)) ? '—'
  : iso((n >= 0 ? '+' : '') +
      Number(n * 100).toLocaleString(EN ? 'en-US' : 'fa-IR', {
        minimumFractionDigits: 2, maximumFractionDigits: 2 }) + (EN ? '%' : '٪'));
const cls = n => (n === null || n === undefined || isNaN(n)) ? 'mut' : (n > 0 ? 'up' : n < 0 ? 'down' : 'mut');
const fa = s => {
  if (EN) return String(s ?? '');
  const value = String(s ?? '').replace(/[0-9]/g, d => '۰۱۲۳۴۵۶۷۸۹'[d]);
  return value ? iso(value) : value;
};
function translateText(value) {
  if (!EN) return value;
  const text = String(value ?? '');
  const m = text.match(/^(\s*)([\s\S]*?)(\s*)$/);
  if (!m) return text;
  const core = m[2];
  let out = EN_DICT[core];
  if (!out && /^[۰-۹]+$/.test(core)) {
    out = core.replace(/[۰-۹]/g, d => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)));
  }
  if (!out) {
    for (const [re, rep] of EN_RULES) {
      if (re.test(core)) { out = core.replace(re, rep); break; }
    }
  }
  return out ? m[1] + out + m[3] : text;
}
function translateAttrs(root) {
  if (!EN || !root || !root.querySelectorAll) return;
  root.querySelectorAll('[title],[placeholder],[aria-label]').forEach(el => {
    ['title', 'placeholder', 'aria-label'].forEach(attr => {
      const v = el.getAttribute(attr);
      if (!v) return;
      const t = translateText(v);
      if (t !== v) el.setAttribute(attr, t);
    });
  });
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[c]);
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

const S = {
  view: 'forecast', range: 120, intraday: null, symbols: [], selected: null, detail: null,
  overview: null, league: null, sens: null, explain: null,
  lab: { items: null, audit: null }, leagueLog: false, lang: LANG,
};

const EVENT_LABEL = {
  sanction: 'تحریم', war: 'جنگ', currency: 'ارز', gold: 'طلا', rate: 'نرخ بهره',
  market_move: 'حرکت بازار', capital_increase: 'افزایش سرمایه',
  dividend: 'سود تقسیمی', earnings: 'عملکرد مالی', halt: 'توقف',
  price_limit: 'محدودیت قیمتی', offering: 'عرضه', legal_flow: 'جریان حقوقی',
  other: 'دیگر', news: 'خبر',
};
const CHANNEL_LABEL = {
  mehnews: 'مه نیوز', mehrnews: 'مه نیوز', irna: 'ایرنا', isna: 'ایسنا', tasnim: 'تسنیم',
  fars: 'فارس', telegram: 'تلگرام', codal: 'کدال',
};
const DIRECTION_LABEL = { positive: 'مثبت', negative: 'منفی', neutral: 'خنثی' };
const eventLabel = key => EVENT_LABEL[key] || key || 'خبر';
const channelLabel = key => CHANNEL_LABEL[String(key || '').toLowerCase()] || key || '';
const directionLabel = key => DIRECTION_LABEL[key] || key || 'خنثی';
const LINK_SOURCE_LABEL = {
  company: 'نام شرکت', ticker: 'نماد', ticker_context: 'نماد + بازار',
  ticker_weak: 'نماد ضعیف', macro: 'کلان', model: 'مدل', ollama: 'هوش مصنوعی',
  impact: 'تحلیل اثر',
};
const linkSourceLabel = key => LINK_SOURCE_LABEL[key] || key || '';
function newsDate(value) {
  const s = String(value || '');
  const iso = s.match(/\d{4}-\d{2}-\d{2}/);
  if (iso) return iso[0];
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? s.slice(0, 10) : d.toISOString().slice(0, 10);
}
const SHORT = { gold: 'طلا', equal_weight: 'سبد مساوی', momentum_top1: 'مومنتوم', h3_top1: 'h3' };
const COLORS = { gold: '#e0a91b', equal_weight: '#8895a7', momentum_top1: '#6f92f5', h3_top1: '#42c6b0' };

const _etagCache = {};
// Browsers throw a bare TypeError ("Failed to fetch" / "NetworkError") when the
// API process is down, blocked or dropped. Translate it once here so no panel
// ever shows raw English browser text to a Persian-speaking user.
function _netError(e) {
  const msg = String((e && e.message) || e || '');
  if (e instanceof TypeError || /Failed to fetch|NetworkError|Load failed|fetch failed/i.test(msg)) {
    return Object.assign(
      new Error('ارتباط با سرور برقرار نشد؛ مطمئن شوید سرویس وب در حال اجرا است، سپس دوباره تلاش کنید.'),
      { network: true, cause: e });
  }
  return e;
}
async function get(path) {
  // Conditional GET: endpoints that send an ETag (e.g. /api/overview, polled
  // every few seconds) answer 304 when nothing changed and we reuse the
  // cached payload instead of re-downloading and re-parsing it.
  const headers = { Accept: 'application/json' };
  const cached = _etagCache[path];
  if (cached && cached.etag) headers['If-None-Match'] = cached.etag;
  let res;
  try { res = await fetch(path, { headers }); }
  catch (e) { throw _netError(e); }
  if (res.status === 304 && cached) return cached.data;
  if (!res.ok) throw new Error('دریافت اطلاعات ممکن نشد (' + res.status + ')');
  const data = await res.json();
  const etag = res.headers && res.headers.get ? res.headers.get('ETag') : null;
  if (etag) _etagCache[path] = { etag, data };
  return data;
}
// The features tab calls getJSON(); without this alias every panel swallowed
// the ReferenceError in its catch block and showed "خوانده نشد" instead of data.
const getJSON = get;

/* FastAPI rejects a bad body with detail = [{loc, msg, type}] and some routes
   answer plain text; both used to reach the screen as "[object Object]" or
   "undefined". Turn every shape into one readable sentence. */
function _errorText(data, res, fallback) {
  const raw = data && (data.detail !== undefined ? data.detail : data.error);
  if (typeof raw === 'string' && raw.trim()) return raw.trim();
  if (Array.isArray(raw)) {
    const parts = raw
      .map(x => (typeof x === 'string' ? x : (x && (x.msg || x.message)) || ''))
      .filter(Boolean);
    if (parts.length) return parts.join(' · ');
  }
  if (raw && typeof raw === 'object') {
    const own = raw.message || raw.msg;
    if (own) return String(own);
  }
  if (data && Array.isArray(data.errors)) {
    const errs = data.errors.filter(Boolean).join(' · ');
    if (errs) return errs;
  }
  if (res && res.statusText) return res.statusText;
  if (res && res.status) return 'درخواست انجام نشد (' + res.status + ')';
  return fallback || 'خطای نامشخص';
}

async function postJson(path, body) {
  let res;
  try {
    res = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch (e) { throw _netError(e); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw Object.assign(new Error(_errorText(data, res, 'درخواست انجام نشد')), { data });
  }
  return data;
}

function css(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name);
  return (value || '').trim() || fallback;
}

function svgCoords(svg, ev) {
  const r = svg.getBoundingClientRect && svg.getBoundingClientRect();
  const vb = svg.viewBox && svg.viewBox.baseVal;
  return {
    x: (ev.clientX - (r ? r.left : 0)) / ((r && r.width) || 1) * ((vb && vb.width) || 980),
    y: (ev.clientY - (r ? r.top : 0)) / ((r && r.height) || 1) * ((vb && vb.height) || 320),
  };
}

/* ---------------- navigation ---------------- */
function openView(name, preferSymbol) {
  S.view = name;
  const buttons = document.querySelectorAll('#dash-nav button');
  for (const b of buttons) b.classList.toggle('active', b.dataset.view === name);
  const views = document.querySelectorAll('.dash-view');
  for (const v of views) v.classList.toggle('active', v.id === 'section-' + name);
  if (name === 'charts') {
    if (preferSymbol) S.selected = preferSymbol;
    loadSymbolsList(); loadOverview();
  }
  if (name === 'filter') loadFilterView();
  if (name === 'forecast') loadForecastView();
  if (name === 'market') {
    loadMarketSymbols(preferSymbol); loadMarketStatus(); loadScreener(); loadHeatmap();
    loadArbitrage(); loadIndex(); loadCrossAsset();
  }
  if (name === 'news') loadGlobalNews();
  if (name === 'features') loadFeatureView();
  if (name === 'notify') loadNotifyView();
  if (name === 'notes') loadNotesView();
  if (name === 'calendar') loadCalendarView();
  if (name === 'breadth') loadBreadthView();
}

/* Restore missing Persian ZWNJ at render time. Mirrors live/text.py so words
   glued in UI copy or external news text read correctly without storing
   literal half-spaces in the static files (the UI test forbids them). */
const ZWNJ = '\u200c';
const _ZWNJ_HA_EXCEPTIONS = new Set(['تنها', 'بها', 'رها', 'گیاها', 'نیاها', 'گرانبها']);
const _ZWNJ_HII_EXCEPTIONS = new Set(['تنهایی', 'خدایی', 'جدایی', 'آشنایی', 'روشنایی', 'زیبایی', 'توانایی', 'نمایی']);
const _ZWNJ_HE_STEMS = ['خانه', 'مدرسه', 'نامه', 'بچه', 'دوره', 'معامله', 'نتیجه', 'قاعده',
  'ساده', 'حرفه', 'جلسه', 'تازه', 'بازه', 'دقیقه', 'هفته', 'لحظه', 'نکته', 'سرمایه', 'شعبه', 'دانشکده'];
const _ZWNJ_EXPLICIT = {};
_ZWNJ_HE_STEMS.forEach(s => { _ZWNJ_EXPLICIT[s.slice(0, -1) + 'های'] = s + ZWNJ + 'ای'; });
_ZWNJ_EXPLICIT['انتهای'] = 'انت ها' + ZWNJ + 'ی';
_ZWNJ_EXPLICIT['منهای'] = 'من' + ZWNJ + 'های';
const _ZWNJ_VERBS = ['شود', 'شوند', 'شد', 'شدم', 'شده', 'شه', 'کند', 'کنند', 'کنم', 'کنیم',
  'کرد', 'کردم', 'کردند', 'دهد', 'دهند', 'دهی', 'دهیم', 'داد', 'دادم', 'گیرد', 'گیرند',
  'گرفت', 'گویند', 'گوید', 'گفت', 'رود', 'روند', 'رفت', 'ماند', 'مانند', 'تواند', 'توانند',
  'توانم', 'توانیم', 'توان', 'زند', 'آید', 'آمد', 'بازد', 'خورد', 'میرد', 'میرند', 'رسد',
  'رسند', 'دانیم', 'دانم', 'دارد', 'دارند', 'نویسد', 'نوشت', 'بیند', 'خواهد', 'خواهند',
  'باشد', 'باشند', 'برد', 'بردند'];
const _ZWNJ_BE = ['عنوان', 'صورت', 'جای', 'اشتراک', 'همراه', 'دیر', 'این'];

function fixZwnjPersian(text) {
  let out = String(text || '');
  out = out.replace(/(?<![\u0600-\u06FF])[\u0600-\u06FF]{2,}هایی(?![\u0600-\u06FF])/g, m => {
    const stem = m.slice(0, -4);
    return (_ZWNJ_HII_EXCEPTIONS.has(m) || stem.length < 3) ? m : stem + ZWNJ + 'هایی';
  });
  out = out.replace(/(?<![\u0600-\u06FF])[\u0600-\u06FF]{2,}ها(?![\u0600-\u06FF])/g, m =>
    _ZWNJ_HA_EXCEPTIONS.has(m) ? m : m.slice(0, -2) + ZWNJ + 'ها');
  out = out.replace(/(?<![\u0600-\u06FF])[\u0600-\u06FF]{2,}های(?![\u0600-\u06FF])/g, m => {
    if (_ZWNJ_EXPLICIT[m]) return _ZWNJ_EXPLICIT[m];
    const stem = m.slice(0, -3);
    return stem.length < 2 ? m : stem + ZWNJ + 'های';
  });
  _ZWNJ_BE.forEach(w => { out = out.split('به' + w).join('به' + ZWNJ + w); });
  const mi = new RegExp('(?<![\\u0600-\\u06FF])(ن?می)(' + _ZWNJ_VERBS.join('|') + ')(?![\\u0600-\\u06FF])', 'g');
  out = out.replace(mi, (_, a, b) => a + ZWNJ + b);
  out = out.replace(mi, (_, a, b) => a + ZWNJ + b);
  return out;
}

function faTypography(text) {
  const s = String(text || '')
    .replace(/ي/g, 'ی').replace(/ك/g, 'ک')
    .replace(/([؟!])\.+/g, '$1')
    .replace(/\.([؟!])/g, '$1')
    .replace(/،\s*(?=\S)/g, '، ')
    .replace(/,(?=\s*[\u0600-\u06EF\u06FA-\u06FF])/g, '، ')
    .replace(/([.!؟؛:])(?=[\u0600-\u06EF\u06FA-\u06FF])/g, '$1 ')
    .replace(/([\u06F0-\u06F9\d])(?=[\u0600-\u06EF\u06FA-\u06FF])/g, '$1 ')
    .replace(/([\u0600-\u06EF\u06FA-\u06FF])(?=[\u06F0-\u06F9\d])/g, '$1 ');
  return fixZwnjPersian(s);
}

let _faObserver = null;
function normalizePersianNode(node) {
  if (!node || node.nodeType !== 3 || !node.nodeValue) return;
  const parent = node.parentElement;
  if (parent && parent.closest &&
      parent.closest('script,style,textarea,input,.lab-json,.lab-editor,.heat-tile')) return;
  if (!/[\u0600-\u06FF]/.test(node.nodeValue)) return;
  let next = faTypography(node.nodeValue);
  if (EN) next = translateText(next);
  if (next !== node.nodeValue) node.nodeValue = next;
}

function normalizePersianText(root) {
  if (!root || !document.createTreeWalker) return;
  const walker = document.createTreeWalker(root, 4, {
    acceptNode: n => (/[\u0600-\u06FF]/.test(n.nodeValue || '') ? 1 : 2),
  });
  const nodes = [];
  let n;
  while ((n = walker.nextNode())) nodes.push(n);
  nodes.forEach(normalizePersianNode);
}

function initTypography() {
  normalizePersianText(document.body);
  translateAttrs(document.body);
  if (EN) document.title = translateText(document.title);
  if (!window.MutationObserver) return;
  _faObserver = new MutationObserver(mutations => {
    _faObserver.disconnect();
    mutations.forEach(m => {
      if (m.type === 'characterData') normalizePersianNode(m.target);
      else m.addedNodes.forEach(n => {
        const root = n.nodeType === 1 ? n : n.parentElement;
        normalizePersianText(root);
        translateAttrs(root);
      });
    });
    _faObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
  });
  _faObserver.observe(document.body, { childList: true, subtree: true, characterData: true });
}

function sentenceCut(value, limit = 0) {
  let text = String(value || '').trim();
  if (!text) return '';
  if (limit && text.length > limit) return text.slice(0, limit).trimEnd() + '…';
  if (/[.!?؟]$/.test(text)) return text;
  // Keep as much text as possible. Only drop a very short dangling fragment.
  const marks = [...text.matchAll(/[.!?؟]/g)];
  if (marks.length) {
    const last = marks[marks.length - 1].index + 1;
    if (text.length - last <= 40) return text.slice(0, last).trim();
  }
  return text + '…';
}

function download(path) {
  const a = document.createElement('a');
  a.href = path; a.download = ''; document.body.appendChild(a);
  a.click(); a.remove();
}

async function loadProfile() {
  try {
    const d = await get('/api/profile');
    S.profile = d;
    if (Array.isArray(d.watchlist) && d.watchlist.length) {
      $('watchlist').value = d.watchlist.join('،');
    }
    return Boolean(d && d.ok);
  } catch (e) { return false; }
}

async function saveProfile() {
  const watchlist = $('watchlist').value.split(/[،,]/).map(s => s.trim()).filter(Boolean);
  try {
    const res = await fetch('/api/profile', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ watchlist }),
    });
    const d = await res.json();
    if (res.ok) S.profile = d;
    $('analysis-msg').textContent = res.ok ? 'فهرست نماد ها ذخیره شد' : (d.errors || []).join(' · ');
  } catch (e) { $('analysis-msg').textContent = _netError(e).message; }
}

function exportCodal() {
  download('/api/export/codal.csv?' + new URLSearchParams({
    symbols: $('watchlist').value.trim(), days: $('codal-days').value,
  }).toString());
}

/* ---------------- shared SVG charts ---------------- */
function chartFrame(host, H, body, id) {
  host.innerHTML = '<svg id="' + id + '" viewBox="0 0 980 ' + H +
    '" width="100%" height="' + H + '" role="img" style="direction:ltr">' +
    body + '</svg>';
  return $(id);
}

function multiLineChart(host, series, labels, opts = {}) {
  if (!host || !series.length || !labels.length) return;
  const H = opts.height || 300, L = 12, R = 70, T = 14, B = 28;
  const PW = 980 - R - L, PH = H - T - B;
  const GRID = css('--line', '#2a3441'), INK3 = css('--ink-3', '#778394');
  const tf = opts.log ? v => Math.log10(Math.max(v, 1e-4)) : v => v;
  const zero = opts.zero === undefined ? 1 : opts.zero;
  const vals = series.flatMap(s => s.values.filter(Number.isFinite));
  vals.push(zero);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (opts.log) lo = Math.max(lo, 1e-4);
  else lo -= (hi - lo) * 0.06;
  hi += (hi - lo) * 0.06 + 1e-9;
  const y0 = tf(lo), y1 = tf(hi), span = (y1 - y0) || 1;
  const y = v => T + PH - (tf(v) - y0) / span * PH;
  const x = i => L + (labels.length === 1 ? PW / 2 : i * PW / (labels.length - 1));

  let grid = '';
  for (let k = 0; k <= 4; k++) {
    const raw = y0 + (y1 - y0) * k / 4, yy = T + PH - k * PH / 4;
    const disp = opts.log ? Math.pow(10, raw) : raw;
    grid += '<line x1="' + L + '" y1="' + yy + '" x2="' + (980 - R) + '" y2="' + yy +
      '" stroke="' + GRID + '"/><text x="' + (980 - R + 6) + '" y="' + (yy + 4) +
      '" fill="' + INK3 + '" font-size="10" direction="ltr">' +
      esc(opts.yLabel ? opts.yLabel(disp) : fmt2(disp)) + '</text>';
  }
  const zy = clamp(y(zero), T, T + PH);
  grid += '<line x1="' + L + '" y1="' + zy + '" x2="' + (980 - R) + '" y2="' + zy +
    '" stroke="' + css('--accent', '#6f92f5') + '" stroke-dasharray="5 4" opacity=".7"/>';
  let paths = '';
  series.forEach(s => {
    paths += '<polyline points="' + s.values.map((v, i) =>
      x(i).toFixed(1) + ',' + y(v).toFixed(1)).join(' ') +
      '" fill="none" stroke="' + s.color + '" stroke-width="2" stroke-linejoin="round"/>';
  });
  const picks = [0, Math.floor(labels.length / 3), Math.floor(2 * labels.length / 3), labels.length - 1]
    .filter((v, i, a) => a.indexOf(v) === i);
  paths += picks.map(i => '<text x="' + x(i).toFixed(1) + '" y="' + (H - 6) +
    '" fill="' + INK3 + '" font-size="9.5" text-anchor="middle">' +
    esc(String(labels[i])) + '</text>').join('');

  const id = 'ml-' + (host.id || 'chart').replace(/[^a-z0-9_-]/gi, '');
  const svg = chartFrame(host, H, grid + paths, id);
  host.insertAdjacentHTML('beforeend',
    '<div class="legend">' + series.map(s =>
      '<span><i style="background:' + s.color + '"></i>' + esc(s.name) + '</span>').join('') +
      '<span class="mut">خطچین = ' + esc(opts.zeroLabel || 'خط مبنا') + '</span></div>');
  svg.onmousemove = ev => {
    const i = clamp(Math.round((svgCoords(svg, ev).x - L) / (PW / Math.max(1, labels.length - 1))),
      0, labels.length - 1);
    host.title = labels[i] + '\n' + series.map(s =>
      s.name + ': ' + (opts.yLabel ? opts.yLabel(s.values[i]) : fmt2(s.values[i]))).join('\n');
  };
}

/* ---------------- symbol chart ---------------- */
async function loadSymbolsList() {
  try {
    const d = await get('/api/symbols');
    S.symbols = d.symbols || [];
    const sel = $('chart-symbol');
    sel.innerHTML = S.symbols.map(s =>
      '<option value="' + esc(s.symbol) + '" title="' + esc(s.summary || '') + '">' +
      esc(symLabel(s.symbol)) + '</option>').join('');
    if (S.symbols.length) {
      S.selected = S.selected || S.symbols[0].symbol;
      sel.value = S.selected;
      loadSymbol(S.selected);
    }
  } catch (e) { $('symbol-chart-note').textContent = e.message; }
}

async function loadSymbol(sym) {
  if (!sym) return;
  S.intraday = null;
  $('symbol-chart-note').textContent = 'در حال بارگذاری…';
  try {
    const d = await get('/api/symbols/' + encodeURIComponent(sym));
    S.detail = d;
    try { S.indicators = await get('/api/bourse/indicators?symbol=' + encodeURIComponent(sym) + '&days=180'); }
    catch (e) { S.indicators = null; }
    const bench = Boolean(d.is_benchmark);
    if (!bench) {
      try { S.codal = await get('/api/codal/news?symbols=' + encodeURIComponent(sym) + '&days=60'); }
      catch (e) { S.codal = null; }
    } else { S.codal = { ok: false, items: [], notice: 'کدال فقط برای نماد های بورسی است.' }; }
    renderSymbolNews(d);
    const q = d.quote || {};
    const prof = d.profile || {};
    $('symbol-profile').innerHTML = prof.name
      ? '<div class="profile-head"><b>' + esc(prof.name) + '</b>' +
        (prof.sector ? '<span class="badge neu">' + esc(prof.sector) + '</span>' : '') +
        (bench ? '<span class="badge observe">خط مبنا</span>' : '') +
        '</div><p>' + esc(prof.summary || '') + '</p>'
      : '';
    const dataDate = bench && q.trade_date
      ? fa(String(q.trade_date).replace(/^(\d{4})(\d{2})(\d{2})$/, '$1/$2/$3'))
      : null;
    const kpis = [
      ['قیمت', fmt(q.last || q.close), pct(q.change_pct)],
      ...(dataDate ? [['آخرین داده', dataDate, 'پایان روز']] : []),
      ['پوشش', fa((d.candles || []).length), 'کندل'],
      ['خبر مرتبط', fa((d.news || []).length), 'گزارش'],
      ['وضعیت', d.halted ? 'توقف' : 'عادی', d.halted ? esc(d.halt_note || '') : 'قابل مشاهده'],
    ];
    $('symbol-kpis').innerHTML = kpis.map(([l, v, s]) => '<div class="kpi"><div class="l">' + l +
      '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>').join('');
    $('symbol-chart-note').textContent = fa((d.candles || []).length) + ' کندل' + (bench ? ' · خط مبنا' : '');
    if (isIntradayRange()) await loadIntraday(S.range);
    drawSymbolChart();
    renderTechnicalCharts(sym);
    updateChartSummary();
  } catch (e) {
    $('symbol-chart-note').textContent = e.message;
    const csEl = $('chart-summary');
    if (csEl) csEl.textContent = '';
  }
}

function chartTextSummary() {
  // Screen-reader / print friendly one-liner for the canvas chart above:
  // 30-session trend, latest RSI-14 band and the session change.
  const d = S.detail;
  if (!d) return '';
  const bars = (d.candles || []).filter(b => Number.isFinite(b.px ?? b.close));
  let text = '';
  if (bars.length >= 2) {
    const lastBar = bars[bars.length - 1];
    const prevBar = bars[Math.max(0, bars.length - 31)];
    const last = lastBar.px ?? lastBar.close;
    const prev = prevBar.px ?? prevBar.close;
    if (prev) {
      const chg = (last / prev - 1) * 100;
      const trend = chg > 1 ? 'روند ۳۰ جلسهٔ اخیر: صعودی' : chg < -1 ? 'روند ۳۰ جلسهٔ اخیر: نزولی' : 'روند ۳۰ جلسهٔ اخیر: خنثی';
      text = trend + ' (' + pct(chg / 100) + ')';
    }
  }
  const ind = (S.indicators && S.indicators.items) || [];
  const rsi = ind.length ? ind[ind.length - 1].rsi14 : null;
  if (Number.isFinite(rsi)) {
    text += (text ? ' · ' : '') + 'RSI۱۴: ' + fa(Math.round(rsi)) +
      (rsi >= 70 ? ' (ناحیهٔ اشباع خرید)' : rsi <= 30 ? ' (ناحیهٔ اشباع فروش)' : '');
  }
  const q = d.quote || {};
  if (Number.isFinite(q.change_pct)) {
    text += (text ? ' · ' : '') + 'تغییر جلسه: ' + pct(q.change_pct);
  }
  return text;
}

function updateChartSummary() {
  const el = $('chart-summary');
  if (!el) return;
  el.textContent = chartTextSummary();
}

async function sendImpactFeedback(btn) {
  try {
    await postJson('/api/news/impacts/feedback', {
      channel: btn.dataset.channel || '',
      message_id: btn.dataset.messageId || '',
      symbol: btn.dataset.symbol || '',
      verdict: btn.dataset.feedback || '',
    });
    const wrap = btn.closest ? btn.closest('.impact-feedback') : null;
    if (wrap) {
      wrap.querySelectorAll('[data-feedback]').forEach(b => { b.disabled = true; });
      const done = wrap.querySelector('.feedback-done');
      if (done) done.textContent = 'بازخورد شما ثبت شد';
    }
  } catch (e) {
    const wrap = btn.closest ? btn.closest('.impact-feedback') : null;
    const done = wrap ? wrap.querySelector('.feedback-done') : null;
    if (done) done.textContent = e.message;
    else btn.title = e.message;
  }
}

function impactFeedbackHtml(channel, messageId, symbol) {
  if (!channel || !messageId || !symbol) return '';
  return '<div class="impact-feedback"><span class="mut">این تحلیل اثر درست بود؟</span>' +
    '<button type="button" class="badge neu" data-feedback="correct" data-channel="' + esc(channel) +
    '" data-message-id="' + esc(messageId) + '" data-symbol="' + esc(symbol) + '">درست</button>' +
    '<button type="button" class="badge neu" data-feedback="wrong" data-channel="' + esc(channel) +
    '" data-message-id="' + esc(messageId) + '" data-symbol="' + esc(symbol) + '">نادرست</button>' +
    '<span class="feedback-done mut"></span></div>';
}

function renderSymbolNews(d, host, note) {
  host = host || $('symbol-news');
  note = note || $('symbol-news-note');
  if (!host || !note) return;
  const items = d.news || [];
  note.textContent = fa(items.length) + ' مورد · ' +
    fa(d.news_strict || 0) + ' پیوند سختگیرانه';
  host.innerHTML = items.length
    ? items.map(n => {
        const strong = (n.confidence || 0) >= 0.55;
        const kind = strong ? 'پیوند قطعی' : (n.source === 'macro' ? 'پیوند کلان' : 'پیوند ضعیف');
        const impact = (n.impact === 'positive' || n.impact === 'negative')
          ? '<span class="badge neu">' +
            (n.impact === 'positive' ? 'اثر: مثبت' : 'اثر: منفی') + '</span>'
          : '';
        const analysed = (n.impact_reason || n.impact_analysis)
          ? '<div class="impact-note"><div class="impact-head"><b>تحلیل تأثیر</b>' +
            (n.impact_direction === 'positive' || n.impact_direction === 'negative'
              ? '<span class="badge ' + (n.impact_direction === 'positive' ? 'pos' : 'neg') + '">' +
                (n.impact_direction === 'positive' ? 'مثبت' : 'منفی') +
                (n.impact_magnitude != null ? ' · ' + fa(Math.round(n.impact_magnitude * 100)) + '٪' : '') +
                '</span>' : '') +
            '</div>' +
            (n.impact_reason ? '<p>' + esc(n.impact_reason) + '</p>' : '') +
            (n.impact_analysis ? '<p class="mut">' + esc(n.impact_analysis) + '</p>' : '') +
            impactFeedbackHtml(n.channel, n.message_id, d.symbol || '') +
            '</div>'
          : '';
        return '<div class="news-item"><div class="news-meta">' +
          '<span class="badge ' + (strong ? 'observe' : 'neu') + '">' + kind + '</span>' +
          (n.source ? '<span class="badge neu">' + esc(linkSourceLabel(n.source)) + '</span>' : '') +
          impact +
          (n.phrase ? '<span class="mut">' + esc(n.phrase) + '</span>' : '') +
          '<span class="mut">' + esc(newsDate(n.posted_at)) + '</span>' +
          '<button type="button" class="badge neu impact-one" data-analyze="1" ' +
          'data-channel="' + esc(n.channel || '') + '" data-message-id="' +
          esc(n.message_id || '') + '">' +
          (analysed ? 'بازتحلیل' : 'تحلیل خبر') + '</button>' +
          '</div><div class="news-text">' + esc(sentenceCut(n.text, 360)) + '</div>' +
          analysed + '</div>';
      }).join('')
    : '<div class="empty">خبر مرتبطی برای این نماد ثبت نشده است.</div>';
  const sym = d.symbol || '';
  host.onclick = ev => {
    const fb = ev.target.closest ? ev.target.closest('[data-feedback]') : null;
    if (fb) { ev.stopPropagation(); sendImpactFeedback(fb); return; }
    const one = ev.target.closest('[data-analyze]');
    if (!one) return;
    ev.stopPropagation();
    analyzeThisHeadline(one, async () => {
      try {
        const fresh = await get('/api/symbols/' + encodeURIComponent(sym) + '?candles=5');
        renderSymbolNews(fresh, host, note);
      } catch (e) { note.textContent = e.message; }
    });
  };
}

function isIntradayRange() {
  return S.range === '1h' || S.range === '1d' || S.range === '1w';
}

let _intradaySeq = 0;

async function loadIntraday(window) {
  const seq = ++_intradaySeq;
  const sym = S.selected || ($('chart-symbol') || {}).value ||
    ((S.symbols || [])[0] && S.symbols[0].symbol);
  const note = $('chart-range-note');
  if (!sym) { S.intraday = { candles: [] }; return; }
  let res = { candles: [] };
  try {
    res = await getJSON('/api/intraday/' + encodeURIComponent(sym) +
                        '?window=' + encodeURIComponent(window));
  } catch (e) {
    res = { candles: [] };
  }
  if (seq !== _intradaySeq) return;
  S.intraday = res;
  if (note) {
    note.textContent = (S.intraday.candles || []).length
      ? (S.intraday.notice || '')
      : 'برای ' + sym + ' کندل ۵ دقیقه ای موجود نیست؛ یک نماد بورسی انتخاب کن.';
  }
}

/* SVG fallback for environments where the vendor bundle is unavailable. */
function drawSymbolChartSvg() {
  const host = $('symbol-chart');
  const short = isIntradayRange() && S.intraday;
  const d = short ? S.intraday : S.detail;
  if (!host || !d) return;
  _destroy('lwc');
  if (!(d.candles || []).length) {
    if (short) host.innerHTML = '<div class="empty">کندل ۵ دقیقه ای موجود نیست</div>';
    return;
  }
  const bars = short ? d.candles : d.candles.slice(-S.range);
  const W = 980, H = 320, L = 12, R = 62, T = 12, PH = 226, VH = 44;
  const PW = W - R - L;
  const UP = css('--up', '#0f7b3f'), DN = css('--down', '#c02a2a');
  const GRID = css('--line', '#2a3441'), INK3 = css('--ink-3', '#778394');
  const lo = Math.min(...bars.map(b => b.low || b.px));
  const hi = Math.max(...bars.map(b => b.high || b.px));
  const pad = (hi - lo) * 0.06 || hi * 0.02;
  const y0 = lo - pad, y1 = hi + pad;
  const y = v => T + PH - (v - y0) / (y1 - y0) * PH;
  const step = PW / bars.length, bw = Math.max(1.5, Math.min(9, step * 0.62));
  const x = i => L + i * step + step / 2;
  const maxVol = Math.max(...bars.map(b => b.volume || 0), 1);

  let body = '';
  for (let k = 0; k <= 4; k++) {
    const yy = T + PH - k * PH / 4;
    body += '<line x1="' + L + '" y1="' + yy + '" x2="' + (W - R) + '" y2="' + yy +
      '" stroke="' + GRID + '"/><text x="' + (W - R + 5) + '" y="' + (yy + 4) +
      '" fill="' + INK3 + '" font-size="9.5" direction="ltr">' +
      fmt2(y0 + (y1 - y0) * k / 4) + '</text>';
  }
  bars.forEach((b, i) => {
    const o = b.open ?? b.px, c = b.px ?? b.close, h = b.high ?? c, l = b.low ?? c;
    const col = c >= o ? UP : DN;
    const vh = (b.volume || 0) / maxVol * VH;
    body += '<line x1="' + x(i) + '" y1="' + y(h) + '" x2="' + x(i) + '" y2="' + y(l) +
      '" stroke="' + col + '"/><rect x="' + (x(i) - bw / 2) + '" y="' + Math.min(y(o), y(c)) +
      '" width="' + bw + '" height="' + Math.max(1, Math.abs(y(o) - y(c))) + '" fill="' + col + '"/>';
    body += '<rect x="' + (x(i) - bw / 2) + '" y="' + (T + PH + 14 + VH - vh) +
      '" width="' + bw + '" height="' + vh + '" fill="' + col + '" opacity=".3"/>';
  });
  const svg = chartFrame(host, H, body, 'symbol-chart-svg');
  svg.onmousemove = ev => {
    const i = clamp(Math.floor((svgCoords(svg, ev).x - L) / step), 0, bars.length - 1);
    const b = bars[i];
    host.title = b.date + ' · باز ' + fmt(b.open ?? b.px) + ' · بالا ' + fmt(b.high ?? b.px) +
      ' · پایین ' + fmt(b.low ?? b.px) + ' · پایانی ' + fmt(b.px);
  };
}

/* ---------------- TradingView Lightweight Charts ---------------- */
function _lwcTheme(timeVisible) {
  const ink = css('--ink-3', '#778394');
  const grid = css('--line', '#2a3441');
  return {
    autoSize: true,
    layout: {
      background: { type: 'solid', color: 'transparent' },
      textColor: ink,
      fontFamily: 'Vazirmatn, Segoe UI, Tahoma, sans-serif',
      fontSize: 11,
    },
    grid: { vertLines: { color: grid }, horzLines: { color: grid } },
    rightPriceScale: { borderColor: grid, scaleMargins: { top: 0.08, bottom: 0.24 } },
    timeScale: { borderColor: grid, timeVisible: !!timeVisible, secondsVisible: false, rightOffset: 3 },
    crosshair: {
      mode: 0,
      vertLine: { color: css('--accent', '#6f92f5'), width: 1, style: 3, labelBackgroundColor: '#2f5fd0' },
      horzLine: { color: css('--accent', '#6f92f5'), width: 1, style: 3, labelBackgroundColor: '#2f5fd0' },
    },
    localization: { locale: 'fa-IR' },
  };
}

function drawSymbolChart() {
  const host = $('symbol-chart');
  const short = isIntradayRange() && S.intraday;
  const d = short ? S.intraday : S.detail;
  if (short && host && !(d && (d.candles || []).length)) {
    _destroy('lwc');
    host.innerHTML = '<div class="empty">کندل ۵ دقیقه ای موجود نیست</div>';
    return;
  }
  if (!host || !d || !(d.candles || []).length ||
      typeof window.LightweightCharts === 'undefined') {
    drawSymbolChartSvg();
    return;
  }
  _destroy('lwc');
  host.innerHTML = '';

  let chart;
  try {
    const opts = _lwcTheme();
    opts.timeScale = Object.assign({}, opts.timeScale, { timeVisible: !!short, secondsVisible: false });
    chart = LightweightCharts.createChart(host, opts);
  } catch (e) {
    drawSymbolChartSvg();
    return;
  }
  const up = css('--up', '#0f7b3f'), down = css('--down', '#c02a2a');
  const candle = chart.addCandlestickSeries({
    upColor: up, downColor: down, borderUpColor: up, borderDownColor: down,
    wickUpColor: up, wickDownColor: down, priceLineColor: css('--accent', '#6f92f5'),
    priceLineStyle: 2, lastValueVisible: true,
  });
  const volume = chart.addHistogramSeries({
    priceFormat: { type: 'volume' }, priceScaleId: '', lastValueVisible: false,
  });
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } });

  const seen = new Set();
  const rows = d.candles.filter(b => {
    const key = b.time != null ? b.time : b.date;
    if (key == null || seen.has(key)) return false;
    seen.add(key); return true;
  });
  const slice = short ? rows : rows.slice(-S.range);
  const btime = b => (b.time != null ? b.time : b.date);
  const dateByTime = new Map(slice.map(b => [btime(b), b.date || String(btime(b))]));
  candle.setData(slice.map(b => ({
    time: btime(b), open: b.open ?? b.px, high: b.high ?? b.px,
    low: b.low ?? b.px, close: b.px ?? b.close,
  })));
  volume.setData(slice.map(b => ({
    time: btime(b), value: b.volume || 0,
    color: ((b.px ?? b.close) >= (b.open ?? b.px) ? up : down) + '55',
  })));

  const ind = (S.indicators && S.indicators.items) || [];
  // Indicators are computed from 180 days so SMA20/BB have warm-up history,
  // but they must only be plotted on the selected slice. Otherwise fitContent()
  // zooms to the union and a 1-month range silently shows 180 days.
  // For 5-minute intraday slices, /api/intraday supplies pre-warmed sma20/bb.
  const barDates = new Set(slice.map(b => b.date));
  const indVisible = ind.filter(x => barDates.has(x.date));
  const smaPts = (short
    ? slice.map(b => ({ time: btime(b), value: b.sma20 }))
    : indVisible.map(x => ({ time: x.date, value: x.sma20 }))
  ).filter(p => p.time != null && Number.isFinite(p.value));
  const bbUpPts = (short
    ? slice.map(b => ({ time: btime(b), value: b.bb_upper }))
    : indVisible.map(x => ({ time: x.date, value: x.bb_upper }))
  ).filter(p => p.time != null && Number.isFinite(p.value));
  const bbLoPts = (short
    ? slice.map(b => ({ time: btime(b), value: b.bb_lower }))
    : indVisible.map(x => ({ time: x.date, value: x.bb_lower }))
  ).filter(p => p.time != null && Number.isFinite(p.value));

  if (smaPts.length && $('overlay-sma').checked) {
    chart.addLineSeries({ color: css('--warn', '#b45309'), lineWidth: 2,
      priceLineVisible: false, lastValueVisible: false, title: 'SMA20' })
      .setData(smaPts);
  }
  if (bbUpPts.length && bbLoPts.length && $('overlay-bb').checked) {
    chart.addLineSeries({ color: 'rgba(111,146,245,.55)', lineWidth: 1,
      priceLineVisible: false, lastValueVisible: false, title: 'BB+' })
      .setData(bbUpPts);
    chart.addLineSeries({ color: 'rgba(111,146,245,.55)', lineWidth: 1,
      priceLineVisible: false, lastValueVisible: false, title: 'BB-' })
      .setData(bbLoPts);
  }

  const marks = ((S.codal && S.codal.items) || [])
    .filter(x => x.published_at && barDates.has(x.published_at))
    .map(x => ({ time: x.published_at }))
    .sort((a, b) => a.time.localeCompare(b.time))
    .slice(-20).map(x => Object.assign(x, {
      position: 'belowBar', color: css('--accent-ink', '#a9c0ff'),
      shape: 'circle', text: 'کدال',
    }));
  if (marks.length) candle.setMarkers(marks);
  chart.timeScale().fitContent();

  const tip = $('chart-tip');
  chart.subscribeCrosshairMove(param => {
    if (!param.time || !param.point || !tip) { if (tip) tip.style.display = 'none'; return; }
    const bar = param.seriesData.get(candle);
    if (!bar) { tip.style.display = 'none'; return; }
    const label = dateByTime.get(param.time) || param.time;
    tip.innerHTML = '<b>' + esc(label) + '</b><br>باز ' + fmt(bar.open) +
      ' · بالا ' + fmt(bar.high) + ' · پایین ' + fmt(bar.low) + ' · پایانی ' + fmt(bar.close);
    tip.style.display = 'block';
    tip.style.left = Math.max(4, param.point.x + 14) + 'px';
    tip.style.top = '12px';
  });
  S.lwc = chart;
}

function _destroy(key) {
  if (S[key]) { try { S[key].remove(); } catch (e) {} S[key] = null; }
}

function renderTechnicalCharts(sym) {
  const ind = (S.indicators && S.indicators.items) || [];
  const hostRsi = $('rsi-chart'), hostMacd = $('macd-chart');
  if (typeof window.LightweightCharts === 'undefined' || !ind.length) {
    if (hostRsi) hostRsi.innerHTML = '<div class="empty">داده ای نیست</div>';
    if (hostMacd) hostMacd.innerHTML = '<div class="empty">داده ای نیست</div>';
    return;
  }
  _destroy('lwcRsi'); _destroy('lwcMacd');
  const rsi = LightweightCharts.createChart(hostRsi, _lwcTheme());
  const rsiSeries = rsi.addLineSeries({ color: css('--accent', '#6f92f5'),
    lineWidth: 2, priceLineVisible: false, lastValueVisible: true });
  rsiSeries.setData(ind.map(x => ({ time: x.date, value: x.rsi14 }))
    .filter(p => p.time && Number.isFinite(p.value)));
  rsiSeries.createPriceLine({ price: 70, color: '#c02a2a', lineWidth: 1,
    lineStyle: 2, axisLabelVisible: true, title: '70' });
  rsiSeries.createPriceLine({ price: 30, color: '#0f7b3f', lineWidth: 1,
    lineStyle: 2, axisLabelVisible: true, title: '30' });
  rsi.timeScale().fitContent();
  S.lwcRsi = rsi;

  const macd = LightweightCharts.createChart(hostMacd, _lwcTheme());
  const hist = macd.addHistogramSeries({ priceLineVisible: false,
    lastValueVisible: false });
  hist.setData(ind.map(x => ({ time: x.date, value: x.macd,
    color: (x.macd >= 0 ? '#0f7b3f' : '#c02a2a') + 'aa' }))
    .filter(p => p.time && Number.isFinite(p.value)));
  macd.timeScale().fitContent();
  S.lwcMacd = macd;

  const candles = (S.detail && S.detail.candles) || [];
  let peak = 0, dd = [];
  candles.forEach(b => {
    const close = b.px ?? b.close;
    if (!close) return;
    peak = Math.max(peak, close);
    dd.push({ time: b.date, value: peak ? (close / peak - 1) * 100 : 0 });
  });
  _destroy('lwcDrawdown');
  if ($('drawdown-chart')) {
    const chart = LightweightCharts.createChart($('drawdown-chart'), _lwcTheme());
    const series = chart.addAreaSeries({ lineColor: '#c02a2a',
      topColor: 'rgba(192,42,42,.35)', bottomColor: 'rgba(192,42,42,.02)',
      priceLineVisible: false, lastValueVisible: true });
    series.setData(dd.filter(p => p.time));
    chart.timeScale().fitContent();
    S.lwcDrawdown = chart;
  }

  _destroy('lwcRelative');
  const hostRel = $('relative-chart');
  if (hostRel) {
    get('/api/bourse/index?days=180').then(idx => {
      const indexByDate = new Map((idx.items || []).map(x => [x.date, x.close]));
      const rows = candles.filter(b => indexByDate.has(b.date) && (b.px ?? b.close));
      if (!rows.length) { hostRel.innerHTML = '<div class="empty">داده ای نیست</div>'; return; }
      const baseSym = rows[0].px ?? rows[0].close;
      const baseIdx = indexByDate.get(rows[0].date);
      const chart = LightweightCharts.createChart(hostRel, _lwcTheme());
      const s1 = chart.addLineSeries({ color: css('--accent', '#6f92f5'),
        lineWidth: 2, priceLineVisible: false, title: sym });
      const s2 = chart.addLineSeries({ color: '#e0a91b',
        lineWidth: 2, priceLineVisible: false, title: 'شاخص' });
      s1.setData(rows.map(b => ({ time: b.date, value: (b.px ?? b.close) / baseSym * 100 })));
      s2.setData(rows.map(b => ({ time: b.date,
        value: indexByDate.get(b.date) / baseIdx * 100 })));
      chart.timeScale().fitContent();
      S.lwcRelative = chart;
    }).catch(() => { hostRel.innerHTML = '<div class="empty">داده ای نیست</div>'; });
  }
}

/* ---------------- benchmark & sensitivity ---------------- */
async function loadLeague() {
  $('league-msg').textContent = 'در حال محاسبه…';
  try {
    const d = await get('/api/benchmark?window=' + encodeURIComponent($('league-window').value) +
      '&preset=' + encodeURIComponent($('league-preset').value));
    S.league = d;
    $('league-msg').textContent = d.verdict ? d.verdict.message : '';
    const labels = (d.arms[0].curve || []).map(p => String(p.date).slice(2));
    multiLineChart($('league-chart'), d.arms.map(a => ({
      name: SHORT[a.id] || a.id, color: COLORS[a.id] || '#8895a7',
      values: (a.curve || []).map(p => p.w),
    })), labels, { log: S.leagueLog, zero: 1, zeroLabel: 'طلا = ۱٫۰۰', yLabel: fmt2, height: 280 });
    const ordered = d.arms.slice().sort((a, b) => b.cagr_vs_gold - a.cagr_vs_gold);
    $('league-table').innerHTML = '<table><thead><tr><th>استراتژی</th><th>نسبت به طلا</th>' +
      '<th>افت</th></tr></thead><tbody>' + ordered.map(a =>
        '<tr><td>' + esc(a.name) + '</td><td class="num ' + cls(a.cagr_vs_gold) + '">' +
        pct(a.cagr_vs_gold) + '</td><td class="num">' + pct(a.max_drawdown) + '</td></tr>').join('') +
      '</tbody></table><p class="note">نتایج پژوهشی و تأییدنشدهاند؛ برندهٔ یک پنجره مدرک نیست.</p>';
  } catch (e) { $('league-msg').textContent = e.message; }
}

async function loadSensitivity() {
  $('sens-msg').textContent = 'در حال محاسبه…';
  try {
    const d = await get('/api/sensitivity?param=' + encodeURIComponent($('sens-param').value) +
      '&window=' + encodeURIComponent($('sens-window').value));
    S.sens = d;
    $('sens-msg').textContent = d.label || '';
    const labels = d.points.map(p => fa(String(p.value)));
    const arms = d.points[0].arms.filter(a => a.id !== 'gold');
    multiLineChart($('sens-chart'), arms.map(a => ({
      name: SHORT[a.id] || a.id, color: COLORS[a.id] || '#8895a7',
      values: d.points.map(p => (p.arms.find(x => x.id === a.id) || {}).cagr_vs_gold ?? 0),
    })), labels, { zero: 0, zeroLabel: 'بدون اضافه بازده', yLabel: pct, height: 260 });
    $('sens-table').innerHTML = '<p class="note">' + esc(d.plain || '') + '</p>' +
      '<p class="note">' + esc(d.disclosure ? d.disclosure[0] : '') + '</p>';
  } catch (e) { $('sens-msg').textContent = e.message; }
}

function renderFreshness(o) {
  const m = o.meta || {}, f = m.data_freshness || {};
  $('mode-badge').textContent = m.trading_enabled ? 'معاملهٔ کاغذی فعال' : 'فقط رصد';
  $('market-badge').textContent = m.market === 'open' ? 'بازار باز' : 'بازار بسته';
  $('freshness-badge').textContent = 'داده: ' + (f.ok ? 'تازه' : 'کهنه');
  $('freshness-badge').title = f.reason || '';
  const c = m.counts || {};
  $('freshness-panel').innerHTML = '<div class="dash-kpis">' + [
    ['جلسهٔ مورد انتظار', fa(f.expected_session || '—'), ''],
    ['آخرین نقل قول', fa(f.latest_quote || '—'), ''],
    ['نماد های پوشش شده', fa((f.covered_symbols || []).length) + ' / ' + fa(f.expected_symbols || '—'), ''],
    ['خبر خام', fa(c.news_raw || 0), 'پیوند ها: ' + fa(c.news_symbols || 0)],
  ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l + '</div><div class="v">' + v +
    '</div><div class="s">' + esc(s) + '</div></div>').join('') + '</div>' +
    '<p class="note">' + esc(f.reason || '') + '</p>';
}

async function loadOverview() {
  try {
    S.overview = await get('/api/overview');
    renderFreshness(S.overview);
    $('conn').textContent = 'زنده';
  } catch (e) { $('conn').textContent = 'قطع'; }
}

/* ---------------- sandbox ---------------- */
function labPayload() {
  return {
    id: $('lab-id').value.trim(), kind: $('lab-kind').value,
    fmt: $('lab-fmt').value, name: $('lab-name').value.trim() || $('lab-id').value.trim(),
    content: $('lab-editor').value, window: $('lab-window').value, preset: 'settings',
  };
}

function setLabErrors(errors, okMsg) {
  $('lab-errors').innerHTML = errors && errors.length
    ? '<div class="lab-errors">' + errors.map(e => '<div>' + esc(e) + '</div>').join('') + '</div>'
    : (okMsg ? '<div class="lab-ok">' + esc(okMsg) + '</div>' : '');
}

async function loadExplain() {
  if (S.explain) return;
  try { S.explain = await get('/api/explain'); } catch (e) { setLabErrors([e.message]); }
}

async function loadLab() {
  try {
    const [list, audit] = await Promise.all([
      get('/api/scripts'), get('/api/scripts/audit')]);
    S.lab.items = list.items || [];
    S.lab.audit = audit.items || [];
    $('lab-notice').innerHTML = '<b>قواعد کاربر همیشه پژوهشی و تأییدنشدهاند.</b> ' +
      'اسکریپت در فرایند جداگانه و محدود اجرا می شود؛ هیچ سفارش واقعی ثبت نمی شود.';
    renderLabList(); renderLabAudit();
  } catch (e) { $('lab-notice').textContent = e.message; }
}

function renderLabList() {
  $('lab-list').innerHTML = (S.lab.items || []).length
    ? '<table><thead><tr><th>نام</th><th>نوع</th><th>وضعیت</th></tr></thead><tbody>' +
      S.lab.items.map(x => '<tr><td>' + esc(x.name || x.id) + '</td><td>' + esc(x.kind) +
        '</td><td>' + esc(x.verdict || 'پژوهش') + '</td></tr>').join('') + '</tbody></table>'
    : '<div class="empty">قاعده ای ذخیره نشده است</div>';
}

function renderLabAudit() {
  $('lab-audit').innerHTML = (S.lab.audit || []).length
    ? '<table><thead><tr><th>زمان</th><th>شناسه</th><th>نتیجه</th></tr></thead><tbody>' +
      S.lab.audit.slice(0, 30).map(x => '<tr><td>' + esc(String(x.timestamp || '').slice(0, 19)) +
        '</td><td>' + esc(x.artifact_id || '') + '</td><td>' +
        esc(x.ok ? 'موفق' : 'ناموفق') + '</td></tr>').join('') + '</tbody></table>'
    : '<div class="empty">رویدادی در سیاهه نیست</div>';
}

const RULE_EXAMPLE = {
  version: 1,
  id: 'sandbox_rule',
  name: 'Sandbox rule',
  name_fa: 'قاعدهٔ آزمایشی',
  description: 'Paper-only rule example for the sandbox.',
  thresholds: { min_excess: 0.005, max_cost: 0.0125, min_rank: 0.9 },
  regime: { all: [{ metric: 'gold_trend', op: 'gt', value: 0 }] },
  entry: { all: [
    { metric: 'rank', op: 'gte', value: 'min_rank' },
    { metric: 'excess_5d', op: 'gt', value: 'min_excess' },
    { not: { metric: 'cost_rt', op: 'gt', value: 'max_cost' } },
  ] },
  exit: { any: [{ metric: 'held_sessions', op: 'gte', value: 3 }] },
  weights: { sleeve: 0.3, mode: 'top1' },
};

const PYTHON_EXAMPLE = `# Paper-only sandbox script.
# 'data' is read-only and contains the latest measured session.
prices = data.get("prices", {})
pairs = sorted(prices.items(), key=lambda item: item[1], reverse=True)
top = [{"symbol": name, "close": price} for name, price in pairs[:3]]
result = {"session": data.get("session"), "symbols": data.get("n_symbols"), "top": top}
print("sandbox example ran on", result["session"])
`;

function loadExample(kind) {
  if (kind === 'python') {
    $('lab-kind').value = 'python'; $('lab-fmt').value = 'py';
    $('lab-id').value = 'sandbox_python'; $('lab-name').value = 'مثال پایتون';
    $('lab-editor').value = PYTHON_EXAMPLE;
    setLabErrors([], 'مثال پایتون بارگذاری شد');
    return;
  }
  $('lab-kind').value = 'dsl'; $('lab-fmt').value = 'json';
  $('lab-id').value = 'sandbox_rule'; $('lab-name').value = 'قاعدهٔ آزمایشی';
  $('lab-editor').value = JSON.stringify(RULE_EXAMPLE, null, 2);
  setLabErrors([], 'مثال JSON بارگذاری شد');
}

async function validateLab() {
  setLabErrors([]);
  try {
    const d = await postJson('/api/scripts/validate', labPayload());
    setLabErrors([], 'قاعده معتبر است · ' + (d.rule_hash || ''));
  } catch (e) { setLabErrors((e.data && e.data.errors) || [e.message]); }
}

async function saveLab() {
  setLabErrors([]);
  try {
    let d;
    try {
      d = await postJson('/api/scripts', labPayload());
    } catch (e) {
      if (!(e.data && e.data.exists)) throw e;
      if (!confirm('قاعده ای با این شناسه داری. جایگزین شود؟')) {
        setLabErrors(['ذخیره نشد؛ شناسهٔ دیگری بنویس']);
        return;
      }
      d = await postJson('/api/scripts', { ...labPayload(), overwrite: true });
    }
    S.lab.items = null; await loadLab();
    setLabErrors([], 'ذخیره شد · ' + ((d.artifact || {}).rule_hash || ''));
  } catch (e) { setLabErrors((e.data && e.data.errors) || [e.message]); }
}

function renderLabResult(d) {
  const a = (d.result && d.result.arm) || {};
  $('lab-result').innerHTML = '<div class="dash-kpis">' + [
    ['نوع', esc(d.kind || ''), 'پژوهش کاربر'],
    ['حکم', esc((d.result && d.result.verdict) || 'تأیید نشده'), ''],
    ['نسبت به طلا', pct(a.cagr_vs_gold), ''],
    ['معاملات', fa(a.trades || 0), ''],
  ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l + '</div><div class="v">' + v +
    '</div><div class="s">' + s + '</div></div>').join('') + '</div>' +
    (d.kind === 'python'
      ? '<pre class="lab-json">' + esc(JSON.stringify(d.result || {}, null, 2)) + '</pre>'
      : '');
}

async function runLab() {
  setLabErrors([]);
  $('lab-result').innerHTML = '<div class="loading">در حال اجرا…</div>';
  try {
    const d = await postJson('/api/scripts/run', labPayload());
    renderLabResult(d);
    S.lab.audit = (await get('/api/scripts/audit')).items || [];
    renderLabAudit();
    setLabErrors([], 'اجرا و ثبت در سیاهه انجام شد');
  } catch (e) { setLabErrors((e.data && e.data.errors) || [e.message]); }
}

/* ---------------- news ---------------- */
let NEWS_MODAL_KEY = '';
function openNewsModal(title, meta, body, link, key) {
  NEWS_MODAL_KEY = String(key || title || '');
  $('news-modal-title').innerHTML = esc(title || 'جزئیات خبر');
  $('news-modal-meta').innerHTML = meta || '';
  $('news-modal-body').innerHTML =
    esc(body || 'متن بیشتری ثبت نشده است.').replace(/\n/g, '<br>');
  const a = $('news-modal-link');
  if (link) { a.href = link; a.style.display = ''; }
  else { a.removeAttribute('href'); a.style.display = 'none'; }
  $('news-modal').hidden = false;
}

function closeNewsModal() { $('news-modal').hidden = true; }

async function showCodalDetail(item) {
  openNewsModal(item.title || 'اعلامیهٔ کدال',
    '<span class="badge observe">' + esc(item.symbol || '—') + '</span>' +
    '<span class="badge neu">' + esc(item.published_at_jalali || '—') + '</span>' +
    '<span class="mut">' + esc(item.letter_code || '') + '</span>',
    'در حال بارگذاری متن اعلامیه…', codalUrl(item.url));
  try {
    const d = await get('/api/codal/letter?url=' + encodeURIComponent(item.url || ''));
    $('news-modal-body').innerHTML = d.ok
      ? esc(sentenceCut(d.text)) + (d.truncated ? '\n…ادامه در لینک اصل خبر' : '')
      : '<div class="err">' + esc(d.hint || d.error || 'متن اعلامیه در دسترس نیست.') +
        '</div><p class="note">عنوان و لینک اصل خبر در بالا موجود است.</p>';
  } catch (e) { $('news-modal-body').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

let _impactPollTimer = null;

function syncImpactToggle(d) {
  const b = $('news-impact-toggle'), note = $('news-impact-auto-note');
  if (!b) return;
  const on = !!d.enabled;
  b.textContent = 'تحلیل خودکار: ' + (on ? 'روشن' : 'خاموش');
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.classList.toggle('primary', on);
  if (note) {
    const cnt = d.analysis ? fa(d.analysis.analyzed_headlines || 0) + ' خبر تحلیل شده' : '';
    const pending = d.analysis && d.analysis.pending != null
      ? ' · ' + fa(d.analysis.pending) + ' در انتظار' : '';
    if (on) {
      const mode = d.last_fallback ? ' · حالت واژگانی (مدل پاسخ نداد · دوباره تلاش می شود)' : '';
      const err = d.last_error && !d.last_fallback ? ' · خطا: ' + d.last_error : '';
      note.textContent = 'فعال' + (cnt ? ' · ' + cnt : '') + pending + mode + err;
    } else {
      note.textContent = cnt + pending;
    }
  }
  if (on && !_impactPollTimer) {
    _impactPollTimer = setInterval(() => {
      if (S.view === 'news') loadGlobalNews();
    }, 15000);
  } else if (!on && _impactPollTimer) {
    clearInterval(_impactPollTimer);
    _impactPollTimer = null;
  }
}

async function analyzeThisHeadline(btn, after) {
  const channel = btn.dataset.channel, messageId = btn.dataset.messageId;
  if (!channel || !messageId) return;
  btn.disabled = true; btn.textContent = 'در حال تحلیل…';
  try {
    const d = await postJson('/api/news/impact-analyze', {
      channel: channel, message_id: messageId, force: true,
    });
    if (!d.ok) throw new Error(d.hint || d.error || 'تحلیل ممکن نشد');
    if (after) await after();
    else await loadGlobalNews();
    const refreshed = [...document.querySelectorAll('.impact-one')].find(
      x => x.dataset.channel === channel && x.dataset.messageId === messageId);
    const target = refreshed || btn;
    const inconclusive = d.status === 'inconclusive';
    if (!(d.impacts || []).length) {
      target.textContent = inconclusive
        ? 'مدل پاسخ نداد · دوباره تلاش می شود'
        : 'تحلیل شد · بی اثر';
      target.title = inconclusive
        ? ('مدل پاسخ نداد (' + (d.fallback_reason || 'offline') + ')؛ خبر دوباره تحلیل می شود و بی اثر تلقی نشد')
        : 'این خبر بررسی شد و اثر قابل نمایشی برای نماد ها نداشت';
    } else if (refreshed && refreshed.textContent === 'تحلیل خبر') {
      // On a per-symbol feed, the headline may have impacted a different symbol.
      refreshed.textContent = inconclusive
        ? 'واژگانی · اثر برای نماد دیگر' : 'تحلیل شد · بی اثر برای این نماد';
      if (inconclusive && d.fallback_reason) refreshed.title = 'حالت واژگانی: ' + d.fallback_reason;
    } else if (inconclusive && d.fallback_reason) {
      target.title = 'مدل پاسخ نداد: ' + d.fallback_reason;
    }
  } catch (e) {
    btn.disabled = false; btn.textContent = 'خطا: ' + e.message;
  }
}

async function loadGlobalNews() {
  try {
    try {
      const au = await getJSON('/api/news/impact-auto');
      syncImpactToggle(au);
    } catch (e) { /* the toggle is optional */ }
    const s = await get('/api/state');
    const m = s.meta || {};
    $('news-notice').textContent =
      'پیوند خبر به نماد فقط برای نمایش است و وارد موتور معامله نمی شود.';
    $('news-count').textContent = fa((m.counts || {}).events || 0) + ' رویداد · ' +
      fa((m.counts || {}).news_symbols || 0) + ' پیوند خبر';
    S.newsEvents = (s.events || []).slice(0, 40);
    // Symbol pages also show headlines linked through news_symbols/news_impact.
    // Merge them into the global feed instead of leaving them invisible here.
    try {
      const linked = await getJSON('/api/news/linked?limit=80');
      const seen = new Set(S.newsEvents.map(
        x => (x.channel || '') + '|' + (x.message_id || '')));
      for (const x of (linked.items || [])) {
        const key = (x.channel || '') + '|' + (x.message_id || '');
        if (seen.has(key)) continue;
        seen.add(key);
        S.newsEvents.push(Object.assign({}, x,
          { event_type: 'news', linked: true }));
      }
      S.newsEvents.sort((a, b) => String(b.posted_at || '')
        .localeCompare(String(a.posted_at || '')));
      S.newsEvents = S.newsEvents.slice(0, 60);
    } catch (e) { /* extracted events still work without linked headlines */ }
    S.newsImpacts = {};
    try {
      const impacts = await getJSON('/api/news/impacts?limit=500');
      for (const x of (impacts.items || [])) {
        const key = (x.channel || '') + '|' + (x.message_id || '');
        (S.newsImpacts[key] = S.newsImpacts[key] || []).push(x);
      }
    } catch (e) { /* the feed still works without impact annotations */ }
    try {
      const st = await getJSON('/api/news/impact-status');
      $('news-count').textContent = $('news-count').textContent +
        ' · ' + fa(st.impacts || 0) + ' تحلیل اثر';
    } catch (e) { /* the count is informational only */ }
    const affFor = e => S.newsImpacts[(e.channel || '') + '|' + (e.message_id || '')] || [];
    const affBadges = aff => aff.map(x =>
      '<button type="button" class="badge sym-tag ' +
      (x.direction === 'positive' ? 'pos' : 'neg') + '" data-sym="' +
      esc(x.symbol) + '" title="' + esc(x.reason || '') + '">' +
      esc(symLabel(x.symbol)) + '</button>').join('');
    const affNotes = aff => aff.map(x =>
      '<div class="impact-note"><div class="impact-head"><b>' + esc(symLabel(x.symbol)) + '</b>' +
      (x.direction === 'positive' || x.direction === 'negative'
        ? '<span class="badge ' + (x.direction === 'positive' ? 'pos' : 'neg') + '">' +
          (x.direction === 'positive' ? 'مثبت' : 'منفی') +
          (x.magnitude != null ? ' · ' + fa(Math.round(x.magnitude * 100)) + '٪' : '') +
          '</span>' : '') +
      '</div>' +
      (x.reason ? '<p>' + esc(x.reason) + '</p>' : '') +
      (x.analysis ? '<p class="mut">' + esc(x.analysis) + '</p>' : '') +
      impactFeedbackHtml(x.channel, x.message_id, x.symbol) +
      '</div>').join('');
    $('global-news').innerHTML = S.newsEvents.length
      ? S.newsEvents.map((e, i) => {
          const aff = affFor(e);
          return '<div class="news-item" role="button" tabindex="0" data-idx="' + i + '">' +
            '<div class="news-meta">' +
            '<span class="badge neu">' + esc(eventLabel(e.event_type)) + '</span>' +
            (e.linked ? '<span class="badge neu">پیوند نماد</span>' : '') +
            (e.symbol ? '<span class="badge observe">' + esc(symLabel(e.symbol)) + '</span>' : '') +
            '<span class="mut">' + esc(channelLabel(e.channel)) + ' · ' +
            esc(newsDate(e.posted_at)) + '</span>' +
            '<button type="button" class="badge neu impact-one" data-analyze="1" ' +
            'data-channel="' + esc(e.channel || '') + '" data-message-id="' +
            esc(e.message_id || '') + '" title="تحلیل جداگانهٔ این خبر">' +
            (aff.length ? 'بازتحلیل' : 'تحلیل خبر') + '</button></div>' +
            (aff.length ? '<div class="news-impacts"><span class="mut">تأثیر:</span>' +
              affBadges(aff) + '</div>' : '') +
            '<div class="news-text">' + esc(sentenceCut(e.text, 420)) + '</div>' +
            affNotes(aff) + '</div>';
        }).join('')
      : '<div class="empty">رویدادی استخراج نشده است</div>';
    $('global-news').onclick = ev => {
      const fb = ev.target.closest ? ev.target.closest('[data-feedback]') : null;
      if (fb) { ev.stopPropagation(); sendImpactFeedback(fb); return; }
      const one = ev.target.closest('[data-analyze]');
      if (one) {
        ev.stopPropagation();
        analyzeThisHeadline(one);
        return;
      }
      const tag = ev.target.closest('.sym-tag');
      if (tag) {
        ev.stopPropagation();
        openView('market', tag.dataset.sym || '');
        return;
      }
      const el = ev.target.closest('[data-idx]');
      if (!el) return;
      const item = S.newsEvents[Number(el.dataset.idx)];
      if (!item) return;
      const aff = affFor(item);
      const impactText = aff.length
        ? '\n\nتحلیل تأثیر:\n' + aff.map(x =>
            '• ' + symLabel(x.symbol) + ' (' +
            (x.direction === 'positive' ? 'مثبت' : 'منفی') + ' · ' +
            Math.round((x.magnitude || 0) * 100) + '٪)\n' +
            (x.reason || '') + '\n' + (x.analysis || '')).join('\n\n')
        : '';
      openNewsModal(item.title || item.event_type || 'خبر',
        '<span class="badge neu">' + esc(eventLabel(item.event_type)) + '</span>' +
        (item.symbol ? '<span class="badge observe">' + esc(symLabel(item.symbol)) + '</span>' : '') +
        '<span class="badge ' + (item.direction === 'negative' ? 'closed' : 'observe') + '">' +
        esc(directionLabel(item.direction)) + '</span>' +
        affBadges(aff) +
        '<span class="mut">' + esc(channelLabel(item.channel)) + ' · ' +
        esc(String(item.posted_at || '').slice(0, 16)) + '</span>',
        sentenceCut(item.text) + impactText, '', item.url || item.message_id || item.title);
    };
  } catch (e) { $('global-news').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}


function codalUrl(value) {
  const raw = String(value || '');
  if (raw.startsWith('/')) return 'https://codal.ir' + raw;
  return raw.startsWith('http') ? raw : '';
}

function renderCodal(d) {
  $('codal-notice').textContent = d.notice || '';
  if (!d.ok) {
    $('codal-list').innerHTML = '';
    $('codal-empty').style.display = '';
    $('codal-empty').textContent = d.hint || d.error || 'دریافت اخبار کدال ممکن نشد.';
    $('codal-msg').textContent = '';
    return;
  }
  const items = d.items || [];
  if (!items.length) {
    $('codal-list').innerHTML = '';
    $('codal-empty').style.display = '';
    $('codal-empty').textContent = d.empty_message || '';
  } else {
    $('codal-empty').style.display = 'none';
    S.codalItems = items;
    $('codal-list').innerHTML = items.map((item, i) =>
      '<div class="news-item" role="button" tabindex="0" data-codal="' + i + '">' +
      '<div class="news-meta"><span class="badge observe">' +
      esc(item.symbol || '—') + '</span><span class="mut">' +
      esc(item.published_at_jalali || '—') + '</span></div>' +
      '<div class="news-text">' + esc(item.title) + '</div></div>').join('');
    $('codal-list').onclick = ev => {
      const el = ev.target.closest('[data-codal]');
      if (!el) return;
      const item = S.codalItems[Number(el.dataset.codal)];
      if (item) showCodalDetail(item);
    };
  }
  $('codal-msg').textContent = (d.truncated
    ? 'نمایش ' + items.length + ' از ' + d.total + ' اعلامیه'
    : items.length + ' اعلامیه') + (d.stale ? ' · دادهٔ ذخیره شده' : '');
}

async function loadCodalNews() {
  $('codal-msg').textContent = 'در حال بارگذاری…';
  try {
    renderCodal(await get('/api/codal/news?' + new URLSearchParams({
      symbols: $('watchlist').value.trim(), days: $('codal-days').value,
    }).toString()));
  } catch (e) { renderCodal({ ok: false, error: 'دریافت اخبار کدال ممکن نشد.' }); }
}

/* ---------------- market tools (display-only) ---------------- */
async function loadMarketSymbols(prefer) {
  try {
    const d = await get('/api/symbols');
    const syms = (d.symbols || []).filter(x => !x.is_benchmark).map(x => x.symbol);
    if (prefer && !syms.includes(prefer)) syms.push(prefer);
    $('market-symbol').innerHTML = syms.map(s =>
      '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
    if (prefer && syms.includes(prefer)) $('market-symbol').value = prefer;
    else if (syms.length && !$('market-symbol').value) $('market-symbol').value = syms[0];
    if (syms.length) loadMarketDetails();
  } catch (e) { $('market-symbol-note').textContent = e.message; }
}

async function loadMarketDetails() {
  const sym = $('market-symbol').value;
  if (!sym) return;
  $('market-symbol-note').textContent = 'در حال بارگذاری…';
  try {
    // News is independent of the slower bourse tools: render it as soon as it
    // arrives so a slow order-book call cannot leave the card on "loading".
    get('/api/symbols/' + encodeURIComponent(sym) + '?candles=5')
      .then(detail => renderSymbolNews(detail, $('market-news'), $('market-news-note')))
      .catch(e => { if ($('market-news-note')) $('market-news-note').textContent = e.message; });
    loadSnapshot(sym);
    const [flow, book, holders] = await Promise.all([
      get('/api/bourse/flow?symbol=' + encodeURIComponent(sym) + '&days=5'),
      get('/api/bourse/book?symbol=' + encodeURIComponent(sym)),
      get('/api/bourse/shareholders?symbol=' + encodeURIComponent(sym) + '&limit=5'),
    ]);
    $('market-symbol-note').textContent = sym;
    renderMarketFlow(flow);
    renderMarketBook(book);
    renderMarketHolders(holders);
    loadIndicators(sym);
    loadSupervisor(sym);
  } catch (e) { $('market-symbol-note').textContent = e.message; }
}

function renderMarketFlow(d) {
  if (!d.ok || !(d.items || []).length) {
    $('market-flow').innerHTML = '<div class="empty">' + esc(d.hint || d.error || 'داده ای نیست') + '</div>';
    return;
  }
  const chartHost = $('market-flow-chart');
  if (chartHost && typeof window.LightweightCharts !== 'undefined') {
    if (S.lwcFlow) { try { S.lwcFlow.remove(); } catch (e) {} S.lwcFlow = null; }
    const chart = LightweightCharts.createChart(chartHost, Object.assign(
      _lwcTheme(), { autoSize: true, rightPriceScale: { borderVisible: false } }));
    const series = chart.addHistogramSeries({
      priceFormat: { type: 'volume' }, lastValueVisible: false,
    });
    const rows = _chartRows(d.items);
    series.setData(rows.map(r => ({
      time: r.date, value: r.real_net_volume || 0,
      color: ((r.real_net_volume || 0) >= 0 ? css('--up', '#0f7b3f') : css('--down', '#c02a2a')) + 'aa',
    })));
    chart.timeScale().fitContent();
    S.lwcFlow = chart;
  }
  $('market-flow').innerHTML = '<table><thead><tr><th>تاریخ</th><th>خالص حجم حقیقی</th>' +
    '<th>خالص ارزش</th></tr></thead><tbody>' + d.items.map(r =>
      '<tr><td>' + esc(r.date || '—') + '</td><td class="num ' + cls(r.real_net_volume) + '">' +
      fmt(r.real_net_volume) + '</td><td class="num">' +
      (r.real_net_value === null ? '—' : fmt(r.real_net_value)) +
      (r.real_net_value_estimated ? ' <span class="mut">(تخمینی)</span>' : '') +
      '</td></tr>').join('') + '</tbody></table>';
}

function renderMarketBook(d) {
  if (!d.ok) {
    $('market-book').innerHTML = '<div class="empty">' + esc(d.hint || d.error || 'داده ای نیست') + '</div>';
    return;
  }
  const cell = (side, rows) => '<div class="glass"><div class="card-body">' +
    '<b>' + side + '</b>' + (rows || []).map(r =>
      '<div class="field"><label>' + fmt(r.price) + '</label><span>' +
      fmt(r.volume) + ' سهم · ' + fmt(r.orders) + ' سفارش</span></div>').join('') +
    '</div></div>';
  $('market-book').innerHTML = (d.queue
    ? '<div class="badge observe">' + esc(d.queue) + ' · ' + fmt(d.queue_volume) + ' سهم</div>'
    : '') + cell('خرید', d.bids) + cell('فروش', d.asks) +
    '<p class="note">' + esc(d.note || '') + '</p>';

  const depth = $('market-depth');
  if (depth) {
    const bids = d.bids || [], asks = d.asks || [];
    const max = Math.max(...bids.map(x => x.volume), ...asks.map(x => x.volume), 1);
    const rows = side => side.map(x => '<div class="depth-track"><div class="depth-fill ' +
      (side === bids ? 'bid' : 'ask') + '" style="width:' +
      Math.max(3, x.volume / max * 100).toFixed(1) + '%"></div></div>' +
      '<div class="depth-side">' + fmt(x.price) + ' · ' + fmt(x.volume) + '</div>').join('');
    depth.innerHTML = '<div class="depth-bar"><div><b>خرید</b>' + rows(bids) +
      '</div><div><b>فروش</b>' + rows(asks) + '</div></div>';
  }
}

function renderMarketHolders(d) {
  if (!d.ok || !(d.items || []).length) {
    $('market-holders').innerHTML = '<div class="empty">' + esc(d.hint || d.error || 'داده ای نیست') + '</div>';
    return;
  }
  $('market-holders').innerHTML = '<table><thead><tr><th>سهامدار</th><th>درصد</th>' +
    '<th>تغییر</th></tr></thead><tbody>' + d.items.map(h =>
      '<tr><td>' + esc(h.name) + '</td><td class="num">' + fmt2(h.percent) +
      '</td><td class="num ' + cls(h.change) + '">' + fmt(h.change) +
      '</td></tr>').join('') + '</tbody></table>';
}

function _chartRows(rows) {
  const seen = new Set();
  return (rows || []).filter(r => r && r.date).sort((a, b) =>
    String(a.date).localeCompare(String(b.date))).filter(r => {
      if (seen.has(r.date)) return false;
      seen.add(r.date); return true;
    });
}

function _lwcLine(host, rows, lines, key) {
  if (!host) return;
  if (S[key]) { try { S[key].remove(); } catch (e) {} S[key] = null; }
  const data = _chartRows(rows);
  if (!data.length) {
    host.innerHTML = '<div class="empty">داده ای برای نمودار موجود نیست</div>';
    return;
  }
  if (typeof window.LightweightCharts === 'undefined') {
    multiLineChart(host, lines.map(line => ({
      name: line.name, color: line.color,
      values: data.map(r => r[line.field]),
    })), data.map(r => String(r.date).slice(5)), { height: 150 });
    return;
  }
  const chart = LightweightCharts.createChart(host, _lwcTheme());
  lines.forEach(line => {
    const series = chart.addLineSeries({ color: line.color, lineWidth: 2,
      title: line.name, priceLineVisible: false });
    series.setData(data.map(r => ({ time: r.date, value: r[line.field] }))
      .filter(p => p.time && Number.isFinite(p.value)));
  });
  chart.timeScale().fitContent();
  S[key] = chart;
}

async function loadIndicators(sym) {
  try {
    const d = await get('/api/bourse/indicators?symbol=' + encodeURIComponent(sym) + '&days=90');
    $('indicators-note').textContent = d.ok ? fa((d.items || []).length) + ' روز' : (d.hint || d.error || '');
    $('indicators-summary').innerHTML = d.ok ? [
      ['قیمت', fmt2(d.summary.close), ''],
      ['میانگین ۲۰ روزه', fmt2(d.summary.sma20), ''],
      ['RSI ۱۴', fmt2(d.summary.rsi14), ''],
      ['MACD', fmt2(d.summary.macd), ''],
    ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l +
      '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>').join('')
      : '<div class="err">' + esc(d.hint || d.error || '') + '</div>';
    _lwcLine($('indicators-chart'), d.items || [], [
      { name: 'قیمت', field: 'close', color: css('--accent', '#6f92f5') },
      { name: 'میانگین ۲۰', field: 'sma20', color: css('--warn', '#b45309') },
    ], 'lwcIndicators');
  } catch (e) { $('indicators-note').textContent = e.message; }
}

async function loadIndex() {
  try {
    const d = await get('/api/bourse/index?days=120');
    $('index-note').textContent = d.ok && d.name ? d.name : (d.hint || d.error || '');
    _lwcLine($('index-chart'), d.items || [], [
      { name: 'شاخص', field: 'close', color: css('--accent-ink', '#a9c0ff') },
    ], 'lwcIndex');
  } catch (e) { $('index-note').textContent = e.message; }
}

async function loadSupervisor(sym) {
  try {
    const d = await get('/api/bourse/supervisor?symbol=' + encodeURIComponent(sym) + '&limit=4');
    const messages = (d.messages || []).map(m =>
      '<div class="news-item"><div class="news-meta"><span class="badge neu">' +
      esc(m.date || '—') + '</span></div><div class="news-text">' +
      esc(m.title || '') + '</div></div>').join('');
    const states = (d.states || []).map(s =>
      '<div class="field"><label>' + esc(s.date || '—') + '</label><span>' +
      esc(s.state || s.code || '—') + '</span></div>').join('');
    $('supervisor-list').innerHTML = (messages || states)
      ? messages + states
      : '<div class="empty">اطلاعیهٔ اخیر و تغییر وضعیتی ثبت نشده است</div>';
  } catch (e) { $('supervisor-list').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

async function loadMarketStatus() {
  try {
    const d = await get('/api/bourse/status');
    $('market-status').innerHTML = [
      ['نماد های معامله شده', fmt(d.traded_symbols), ''],
      ['رشد / افت', fmt(d.gainers) + ' / ' + fmt(d.losers), ''],
      ['صف خرید', fmt(d.at_upper_limit), ''],
      ['صف فروش', fmt(d.at_lower_limit), ''],
    ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l +
      '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>').join('');

    const total = Math.max(1, d.traded_symbols || 0);
    const flat = Math.max(0, (d.traded_symbols || 0) - (d.gainers || 0) - (d.losers || 0));
    const breadth = $('breadth-chart');
    if (breadth) {
      breadth.innerHTML = '<div class="breadth">' +
        '<span class="up" style="width:' + ((d.gainers || 0) / total * 100) + '%">' +
        fa(d.gainers || 0) + '</span>' +
        '<span class="flat" style="width:' + (flat / total * 100) + '%">' +
        fa(flat) + '</span>' +
        '<span class="down" style="width:' + ((d.losers || 0) / total * 100) + '%">' +
        fa(d.losers || 0) + '</span></div>' +
        '<p class="note">سبز: رشد · خاکستری: بدون تغییر · قرمز: افت</p>';
    }
  } catch (e) { $('market-status').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

const ARB_FLAGS = {
  SHORT_SELLING_LIMITED: 'فروش استقراضی محدود',
  PRICE_LIMIT_RISK: 'ریسک دامنه',
  STALE_DATA: 'داده کهنه',
  LOW_LIQUIDITY: 'کمبود نقدشوندگی',
  DATA_UNAVAILABLE: 'داده ناقص',
};
const ARB_DIR = {
  SELL_UNDERLYING: 'فروش پایه',
  BUY_UNDERLYING: 'خرید پایه',
  NONE: '—',
};

function arbFlags(flags) {
  return '<div class="arb-flags">' + (flags || []).map(f =>
    '<span class="arb-flag' + (f === 'STALE_DATA' || f === 'LOW_LIQUIDITY' ? ' warn' : '') +
    '">' + featEsc(ARB_FLAGS[f] || f) + '</span>').join('') + '</div>';
}

async function loadArbitrage() {
  const panel = $('arb-panel');
  if (!panel) return;
  $('arb-status').textContent = 'در حال بررسی…';
  $('arb-summary').textContent = '';
  $('arb-asof').textContent = '';
  panel.innerHTML = '<p class="note">در حال بارگذاری…</p>';
  try {
    const d = await getJSON('/api/arbitrage/scan');
    const st = d.data_status || {};
    $('arb-asof').textContent = st.as_of ? 'تا ' + st.as_of : '';
    if (!d.ready) {
      const missing = (st.missing || []).map(x =>
        x === 'etf_nav' ? 'ETF / NAV' : x === 'ime_gold' ? 'گواهی طلا / IME' : x);
      $('arb-status').textContent = 'داده کافی نیست';
      panel.innerHTML = '<div class="empty">برای فعال شدن تشخیص، دادهٔ ' +
        featEsc(missing.join(' و ') || 'بازار') +
        ' لازم است. تا آن زمان هیچ فرصتی تأیید نمی شود.</div>' +
        (d.reason ? '<p class="note">' + featEsc(d.reason) + '</p>' : '');
      return;
    }
    const rows = d.items || [];
    const opps = rows.filter(x => x.opportunity);
    $('arb-status').textContent = st.stale ? 'داده کهنه' :
      (opps.length ? opps.length + ' فرصت' : 'بدون فرصت');
    $('arb-summary').textContent = rows.length + ' مورد بررسی شد · ' +
      opps.length + ' مورد از فیلتر ها عبور کرد' +
      (st.stale ? ' · داده قدیمی تر از ۵ دقیقه است' : '');
    if (!rows.length) {
      panel.innerHTML = '<div class="empty">داده ای برای اسکن نیست.</div>';
      return;
    }
    panel.innerHTML = '<div class="arb-table"><table><thead><tr>' +
      '<th>استراتژی</th><th>نماد</th><th>قیمت بازار</th><th>ارزش منصفانه</th>' +
      '<th>شکاف</th><th>سود خالص</th><th>جهت</th><th>پرچم ها</th>' +
      '</tr></thead><tbody>' + rows.map(x =>
        '<tr><td>' + featEsc(x.strategy === 'GOLD' ? 'طلا' : 'ETF / NAV') +
        '</td><td>' + featEsc(x.instrument) +
        '</td><td class="num">' + featNum(x.market_price, 0) +
        '</td><td class="num">' + featNum(x.fair_value, 0) +
        '</td><td class="num ' + (x.gap_percent > 0 ? 'up' : x.gap_percent < 0 ? 'down' : '') +
        '">' + featPct(x.gap_percent / 100, 2) +
        '</td><td class="num">' + featPct(x.net_profit_percent / 100, 2) +
        '</td><td>' + featEsc(ARB_DIR[x.direction] || x.direction) +
        '</td><td>' + arbFlags(x.risk_flags) + '</td></tr>').join('') +
      '</tbody></table></div>' +
      '<p class="note">' + featEsc(d.notice || '') + '</p>';
  } catch (e) {
    $('arb-status').textContent = 'خطا';
    panel.innerHTML = '<div class="err">' + featEsc(e.message) + '</div>';
  }
}

async function loadSnapshot(sym) {
  const panel = $('snapshot-panel');
  const note = $('snapshot-note');
  if (!panel || !sym) return;
  if (note) note.textContent = 'در حال محاسبه…';
  try {
    const d = await getJSON('/api/market/snapshot/' + encodeURIComponent(sym));
    if (note) note.textContent = (d.sector ? d.sector + ' · ' : '') + 'تا ' + (d.as_of || '—');
    const axes = d.axes || [];
    // Simple SVG pentagon radar + transparent numeric axis bars
    const cx = 110, cy = 105, rMax = 76;
    const pts = axes.map((a, i) => {
      const ang = (-Math.PI / 2) + (2 * Math.PI * i / Math.max(1, axes.length));
      const val = a.score == null ? 0 : Math.max(5, Math.min(100, a.score));
      const rr = rMax * (val / 100);
      return [cx + rr * Math.cos(ang), cy + rr * Math.sin(ang),
              cx + (rMax + 16) * Math.cos(ang), cy + (rMax + 14) * Math.sin(ang), a];
    });
    const grid = [0.33, 0.66, 1.0].map(f => {
      const ring = axes.map((_, i) => {
        const ang = (-Math.PI / 2) + (2 * Math.PI * i / Math.max(1, axes.length));
        return (cx + rMax * f * Math.cos(ang)).toFixed(1) + ',' + (cy + rMax * f * Math.sin(ang)).toFixed(1);
      }).join(' ');
      return '<polygon points="' + ring + '" fill="none" stroke="rgba(148,163,184,.22)" stroke-width="1"/>';
    }).join('');
    const poly = pts.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');
    const svg = '<svg viewBox="0 0 220 210" style="width:210px;max-width:100%;height:auto;display:block;margin:0 auto">' +
      grid + '<polygon points="' + poly + '" fill="rgba(111,146,245,.25)" stroke="#6f92f5" stroke-width="2"/>' +
      pts.map(p => '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="3" fill="#42c6b0"/>').join('') +
      '</svg>';
    const bars = axes.map(a =>
      '<div style="margin-bottom:8px">' +
        '<div style="display:flex;justify-content:space-between;font-size:12px"><b>' + esc(a.label) + '</b>' +
        '<span>' + (a.score == null ? 'نامشخص' : fmt2(a.score) + ' / ۱۰۰') + '</span></div>' +
        '<div style="height:6px;background:rgba(148,163,184,.18);border-radius:4px;overflow:hidden;margin:3px 0">' +
          '<div style="height:100%;width:' + (a.score == null ? 0 : a.score) + '%;background:#6f92f5"></div></div>' +
        '<div class="note">' + esc(a.detail || '') + '</div>' +
      '</div>'
    ).join('');
    panel.innerHTML = '<div class="dash-grid" style="align-items:center">' +
      '<div>' + svg + '</div><div>' + bars + '</div></div>' +
      '<p class="note">' + esc(d.notice || '') + '</p>';
  } catch (e) {
    if (note) note.textContent = 'داده نیست';
    panel.innerHTML = '<p class="note">' + esc(e.message) + '</p>';
  }
}

async function loadCrossAsset() {
  const chart = $('cross-asset-chart');
  const stats = $('cross-asset-stats');
  if (!chart) return;
  const sess = ($('cross-asset-sessions') || {}).value || '120';
  if ($('cross-asset-note')) $('cross-asset-note').textContent = 'در حال محاسبه…';
  try {
    const d = await getJSON('/api/market/cross-asset?sessions=' + encodeURIComponent(sess));
    const series = d.series || [];
    if ($('cross-asset-coin')) {
      const cp = d.coin_premium;
      $('cross-asset-coin').textContent = cp
        ? 'حباب سکه (' + cp.date + '): ' + fmt2(cp.premium_pct) + '٪'
        : '';
    }
    if (!series.length || !(d.dates || []).length) {
      chart.innerHTML = '<div class="empty">' + esc(d.notice || 'داده ای نیست') + '</div>';
      if (stats) stats.innerHTML = '';
      return;
    }
    if ($('cross-asset-note')) $('cross-asset-note').textContent = (d.from || '') + ' تا ' + (d.to || '');
    const allVals = series.flatMap(s => (s.values || []).filter(v => v != null));
    let lo = Math.min.apply(null, allVals), hi = Math.max.apply(null, allVals);
    if (lo === hi) { lo -= 5; hi += 5; }
    const W = 680, H = 210, pad = 22, n = d.dates.length;
    const xAt = i => pad + (i / Math.max(1, n - 1)) * (W - 2 * pad);
    const yAt = v => H - pad - ((v - lo) / (hi - lo)) * (H - 2 * pad);
    const paths = series.map(s => {
      let path = '';
      (s.values || []).forEach((v, i) => {
        if (v == null) return;
        path += (path ? ' L' : 'M') + xAt(i).toFixed(1) + ',' + yAt(v).toFixed(1);
      });
      return '<path d="' + path + '" fill="none" stroke="' + esc(s.color || '#6f92f5') + '" stroke-width="2"/>';
    }).join('');
    const baseLine = yAt(100).toFixed(1);
    chart.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto">' +
      '<line x1="' + pad + '" y1="' + baseLine + '" x2="' + (W - pad) + '" y2="' + baseLine + '" stroke="rgba(148,163,184,.3)" stroke-dasharray="4 4"/>' +
      paths + '</svg>';
    if (stats) {
      stats.innerHTML = '<table><thead><tr><th>دارایی</th><th>بازده بازه</th><th>بیشترین افت</th><th>مقدار نرمال</th></tr></thead><tbody>' +
        series.map(s =>
          '<tr><td><span style="display:inline-block;width:10px;height:10px;border-radius:50%;margin-left:6px;background:' +
          esc(s.color || '#6f92f5') + '"></span>' + esc(s.label) +
          '</td><td class="num ' + (s.return_pct > 0 ? 'up' : s.return_pct < 0 ? 'down' : '') + '">' +
          (s.return_pct >= 0 ? '+' : '') + fmt2(s.return_pct) + '٪' +
          '</td><td class="num">' + (s.max_drawdown_pct == null ? '—' : fmt2(s.max_drawdown_pct) + '٪') +
          '</td><td class="num">' + fmt2(s.last_norm) + '</td></tr>'
        ).join('') + '</tbody></table><p class="note">' + esc(d.notice || '') + '</p>';
    }
  } catch (e) {
    if ($('cross-asset-note')) $('cross-asset-note').textContent = 'خطا';
    chart.innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
}

const FUND_REASON = {
  no_forecast: 'اطلاعیه پیش بینی یافت نشد',
  no_eps: 'عدد EPS در متن اطلاعیه یافت نشد',
  loss_making: 'زیان ده',
  no_price: 'قیمت روز در دسترس نیست',
  unavailable: 'داده در دسترس نیست',
};

async function loadFundamentals() {
  const panel = $('fund-table');
  if (!panel) return;
  $('fund-note').textContent = 'در حال خواندن کدال…';
  $('fund-asof').textContent = '';
  panel.innerHTML = '<p class="note">در حال بارگذاری…</p>';
  try {
    const d = await getJSON('/api/fundamentals');
    const rows = d.items || [];
    const withEps = rows.filter(x => x.eps != null).length;
    $('fund-note').textContent = rows.length
      ? withEps + ' از ' + rows.length + ' نماد EPS دارند'
      : 'داده ای نیست';
    $('fund-asof').textContent = (d.as_of ? 'تا ' + d.as_of : '') +
      (d.stale ? ' · داده کهنه' : '') + (d.degraded ? ' · خطا در دریافت' : '');
    if (!rows.length) {
      panel.innerHTML = '<div class="empty">' + esc(d.empty_message || 'داده ای نیست.') + '</div>';
      return;
    }
    panel.innerHTML = '<table><thead><tr>' +
      '<th>نماد</th><th>صنعت</th><th>EPS (ریال)</th><th>P/E پیش بینی</th><th>نسبت به صنعت</th>' +
      '<th>رتبه ۱ ساله P/E</th><th>آخرین قیمت</th><th>جلسه</th><th>اطلاعیه</th><th>وضعیت</th>' +
      '</tr></thead><tbody>' + rows.map(x => {
        const letter = x.letter || {};
        const url = String(letter.url || '');
        const href = url.startsWith('http') ? url : 'https://www.codal.ir' + url;
        const link = url
          ? '<a href="' + esc(href) + '" target="_blank" rel="noopener">' +
            esc(letter.title || 'اطلاعیه') + '</a>'
          : '—';
        const status = x.reason ? (FUND_REASON[x.reason] || x.reason)
          : (x.stale ? 'داده کهنه' : 'ثبت شده');
        const peerTxt = x.sector_median_pe != null
          ? 'میانه ' + fmt2(x.sector_median_pe) +
            (x.vs_sector_pe_pct != null ? ' (' + (x.vs_sector_pe_pct >= 0 ? '+' : '') + fmt2(x.vs_sector_pe_pct) + '٪)' : '')
          : '—';
        const histTxt = x.pe_hist_rank_pct != null
          ? fmt2(x.pe_hist_rank_pct) + '٪ (' + fmt2(x.pe_hist_min) + ' تا ' + fmt2(x.pe_hist_max) + ')'
          : '—';
        return '<tr><td>' + esc(x.symbol) +
          '</td><td>' + esc(x.sector || '—') +
          '</td><td class="num" title="' + esc(x.eps_line || '') + '">' +
          (x.eps == null ? '—' : fmt2(x.eps)) +
          '</td><td class="num">' + (x.pe == null ? '—' : fmt2(x.pe)) +
          '</td><td class="num">' + esc(peerTxt) +
          '</td><td class="num">' + esc(histTxt) +
          '</td><td class="num">' + (x.close == null ? '—' : fmt(x.close)) +
          '</td><td>' + esc(x.session || '—') +
          '</td><td>' + link +
          '</td><td>' + esc(status) + '</td></tr>';
      }).join('') + '</tbody></table>' +
      ((d.skipped && d.skipped.length)
        ? '<p class="note">به علت محدودیت زمان، این نماد ها بررسی نشدند: ' +
          esc(d.skipped.join('، ')) + '</p>' : '') +
      (d.notice ? '<p class="note">' + esc(d.notice) + '</p>' : '');
  } catch (e) {
    $('fund-note').textContent = 'خطا';
    panel.innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
}

async function loadScreener() {
  $('screener-msg').textContent = 'در حال محاسبه…';
  try {
    const d = await get('/api/bourse/screener?preset=' +
      encodeURIComponent($('screener-preset').value) +
      '&limit=' + encodeURIComponent($('screener-limit').value));
    $('screener-msg').textContent = '';
    $('screener-list').innerHTML = (d.items || []).length
      ? '<table><thead><tr><th>نماد</th><th>آخرین</th><th>تغییر</th><th>ارزش معاملات</th></tr></thead><tbody>' +
        d.items.map(r => '<tr><td>' + esc(r.symbol) + '</td><td class="num">' + fmt(r.last) +
          '</td><td class="num ' + cls(r.change_pct) + '">' + pct(r.change_pct / 100) +
          '</td><td class="num">' + fmt(r.value) + '</td></tr>').join('') + '</tbody></table>' +
        '<p class="note">' + esc(d.notice || '') + '</p>'
      : '<div class="empty">نماد مطابق این فیلتر یافت نشد</div>';

  } catch (e) { $('screener-msg').textContent = e.message; }
}

async function loadHeatmap() {
  const host = $('heatmap');
  if (!host) return;
  host.innerHTML = '<div class="empty">در حال محاسبه…</div>';
  try {
    let d;
    try { d = await get('/api/bourse/heatmap'); }
    catch (e) {
      // The heatmap route is added without restarting the running container;
      // until the next image build, derive the same weights from screener.
      const s = await get('/api/bourse/screener?preset=value&limit=35');
      const rows = s.items || [];
      const useEffect = rows.some(r => Math.abs(r.effect_on_index || 0) > 0);
      const basis = useEffect ? 'effect_on_index' : 'value';
      const total = rows.reduce((a, r) => a + Math.abs(r[basis] || 0), 0);
      d = { items: rows.map(r => ({ ...r, weight_basis: basis,
        weight_pct: total ? Math.abs(r[basis] || 0) / total * 100 : 0 })) };
    }
    const items = d.items || [];
    if (!items.length) { host.innerHTML = '<div class="empty">داده ای نیست</div>'; return; }
    // Square tiles: a 2x2 tile has ~4x the weight of a 1x1 tile, 3x3 ~9x.
    const avg = items.reduce((a, x) => a + (x.weight_pct || 0), 0) / items.length || 1;
    host.innerHTML = items.map(x => {
      const chg = x.change_pct || 0;
      const strength = Math.min(0.9, 0.28 + Math.abs(chg) / 7);
      const bg = chg > 0 ? 'rgba(66,198,176,' + strength + ')'
               : chg < 0 ? 'rgba(192,42,42,' + strength + ')'
               : 'rgba(150,155,165,.35)';
      const span = Math.max(1, Math.min(3,
        Math.round(Math.sqrt((x.weight_pct || 0) / avg))));
      return '<div class="heat-tile heat-' + span + '" title="' + esc(x.name || x.symbol) +
        '" style="--heat-bg:' + bg + ';grid-column:span ' + span +
        ';grid-row:span ' + span + '">' +
        '<b>' + esc(symLabel(x.symbol)) + '</b>' +
        '<span class="pct">' + pct(chg / 100) + '</span>' +
        '<small>سهم: ' + fmt2(x.weight_pct) + '٪</small></div>';
    }).join('');
  } catch (e) { host.innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

async function loadWatchFlow() {
  $('watch-flow-msg').textContent = 'در حال محاسبه…';
  try {
    const d = await get('/api/bourse/watch-flow?symbols=' +
      encodeURIComponent($('watchlist').value.trim()));
    $('watch-flow-msg').textContent = '';
    $('watch-flow-list').innerHTML = (d.items || []).length
      ? '<table><thead><tr><th>نماد</th><th>خالص حجم حقیقی (تخمینی)</th></tr></thead><tbody>' +
        d.items.map(r => '<tr><td>' + esc(r.symbol) + '</td><td class="num ' +
          cls(r.real_net_volume) + '">' + fmt(r.real_net_volume) + '</td></tr>').join('') +
        '</tbody></table>'
      : '<div class="empty">داده ای یافت نشد</div>';
  } catch (e) { $('watch-flow-msg').textContent = e.message; }
}

/* ---------------- EasyTrader-style watchlist ---------------- */
async function fillSymbolSelect(id) {
  const sel = $(id);
  if (!sel) return;
  if (!S.symbols.length) {
    try { S.symbols = (await get('/api/symbols')).symbols || []; } catch (e) {}
  }
  sel.innerHTML = S.symbols.filter(x => !x.is_benchmark).map(x =>
    '<option value="' + esc(x.symbol) + '">' + esc(symLabel(x.symbol)) + '</option>').join('');
}

async function putProfilePayload(payload) {
  const res = await fetch('/api/profile', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const d = await res.json();
  if (!res.ok) throw new Error((d.errors || []).join(' · ') || 'ذخیره نشد');
  S.profile = d;
  return d;
}

async function profileCopy() {
  // Read it fresh: another tab or phone may have changed it. Callers send back
  // only the section they changed, so the others cannot be overwritten.
  S.profile = await get('/api/profile');
  return { portfolio: S.profile.portfolio || [], alerts: S.profile.alerts || [] };
}

async function loadWatch() {
  fillSymbolSelect('hold-symbol'); fillSymbolSelect('alert-symbol');
  loadPortfolio(); loadAlerts(); loadWatchQuotes();
}

async function loadPortfolio() {
  try {
    const d = await get('/api/portfolio');
    $('portfolio-note').textContent = d.as_of ? 'تاریخ نقلقول: ' + fa(d.as_of) : '';
    $('portfolio-kpis').innerHTML = [
      ['ارزش فعلی', fmt(d.total_value), 'ریال'],
      ['بهای تمام شده', fmt(d.total_cost), ''],
      ['سود / زیان', fmt(d.pnl), ''],
      ['درصد بازده', pct(d.pnl_pct || 0), ''],
    ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l +
      '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>').join('');

    const palette = ['#6f92f5', '#42c6b0', '#e0a91b', '#a78bfa', '#f472b6'];
    let cursor = 0;
    const stops = (d.items || []).map((x, i) => {
      const from = cursor, to = cursor + (x.weight_pct || 0);
      cursor = to;
      return palette[i % palette.length] + ' ' + from.toFixed(2) + '% ' + to.toFixed(2) + '%';
    });
    $('allocation').innerHTML = stops.length
      ? '<div class="donut" style="background:conic-gradient(' + stops.join(',') + ')"></div>' +
        '<div class="legend">' + d.items.map((x, i) =>
          '<span><i style="background:' + palette[i % palette.length] +
          '"></i>' + esc(x.symbol) + ' · ' + fmt2(x.weight_pct) + '٪</span>').join('') + '</div>'
      : '';

    $('portfolio-list').innerHTML = (d.items || []).length
      ? '<table><thead><tr><th>نماد</th><th>تعداد</th><th>میانگین</th><th>آخرین</th>' +
        '<th>ارزش</th><th>بازده</th><th></th></tr></thead><tbody>' +
        d.items.map(x => '<tr><td>' + esc(x.symbol) + '</td><td class="num">' +
          fmt(x.shares) + '</td><td class="num">' + fmt(x.avg_cost) + '</td><td class="num">' +
          fmt(x.last) + '</td><td class="num">' + fmt(x.value) + '</td><td class="num ' +
          cls(x.pnl_pct) + '">' + pct(x.pnl_pct || 0) + '</td><td><button class="btn btn-sm" ' +
          'data-del-hold="' + esc(x.symbol) + '">حذف</button></td></tr>').join('') + '</tbody></table>'
      : '<div class="empty">موقعیت کاغذی ثبت نشده است</div>';
    $('portfolio-list').onclick = async ev => {
      const b = ev.target.closest('[data-del-hold]');
      if (!b) return;
      const p = await profileCopy();
      p.portfolio = p.portfolio.filter(x => x.symbol !== b.dataset.delHold);
      await putProfilePayload({ portfolio: p.portfolio }); loadPortfolio();
    };
  } catch (e) { $('portfolio-list').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

async function loadAlerts() {
  try {
    const d = await get('/api/alerts/check');
    $('alerts-note').textContent = d.triggered_count ? fa(d.triggered_count) + ' هشدار فعال' : '';
    $('alerts-list').innerHTML = (d.items || []).length
      ? (d.items.map(x => '<div class="news-item"><div class="news-meta">' +
          '<span class="badge observe">' + esc(x.symbol) + '</span><span class="badge neu">' +
          (x.kind === 'above' ? 'بالاتر از' : 'پایینتر از') + ' ' + fmt(x.value) + '</span>' +
          (x.triggered ? '<span class="alert-on">فعال است · آخرین ' + fmt(x.last) + '</span>'
                       : '<span class="mut">آخرین ' + fmt(x.last) + '</span>') +
          '<button class="btn btn-sm" data-del-alert="' + esc(x.symbol) + '|' + esc(x.kind) +
          '|' + x.value + '">حذف</button></div>' +
          (x.note ? '<div class="news-text">' + esc(x.note) + '</div>' : '') + '</div>').join(''))
      : '<div class="empty">هشداری ثبت نشده است</div>';
    $('alerts-list').onclick = async ev => {
      const b = ev.target.closest('[data-del-alert]');
      if (!b) return;
      const [symbol, kind, value] = b.dataset.delAlert.split('|');
      const p = await profileCopy();
      p.alerts = p.alerts.filter(x => !(x.symbol === symbol && x.kind === kind &&
        String(x.value) === value));
      await putProfilePayload({ alerts: p.alerts }); loadAlerts();
    };
  } catch (e) { $('alerts-list').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

async function loadWatchQuotes() {
  try {
    const d = await get('/api/symbols');
    const wanted = (S.profile && S.profile.watchlist) || [];
    const rows = (d.symbols || []).filter(x => !wanted.length || wanted.includes(x.symbol));
    $('watch-quotes').innerHTML = rows.length
      ? '<table><thead><tr><th>نماد</th><th>آخرین</th><th>تغییر</th></tr></thead><tbody>' +
        rows.map(x => '<tr><td>' + esc(x.symbol) + '</td><td class="num">' +
          fmt(x.quote && (x.quote.last || x.quote.close)) + '</td><td class="num ' +
          cls(x.quote && x.quote.change_pct) + '">' + pct(x.quote && x.quote.change_pct) +
          '</td></tr>').join('') + '</tbody></table>'
      : '<div class="empty">نمادی برای نمایش نیست</div>';
  } catch (e) { $('watch-quotes').innerHTML = '<div class="err">' + esc(e.message) + '</div>'; }
}

async function addHolding() {
  try {
    const p = await profileCopy();
    p.portfolio = p.portfolio.filter(x => x.symbol !== $('hold-symbol').value);
    p.portfolio.push({ symbol: $('hold-symbol').value,
      shares: Number($('hold-shares').value), avg_cost: Number($('hold-avg').value),
      date: $('hold-date').value || '' });
    await putProfilePayload({ portfolio: p.portfolio });
    $('hold-shares').value = ''; $('hold-avg').value = '';
    loadPortfolio();
  } catch (e) { $('portfolio-note').textContent = e.message; }
}

async function addAlert() {
  try {
    const p = await profileCopy();
    p.alerts.push({ symbol: $('alert-symbol').value, kind: $('alert-kind').value,
      value: Number($('alert-value').value), note: '' });
    await putProfilePayload({ alerts: p.alerts });
    $('alert-value').value = '';
    loadAlerts();
  } catch (e) { $('alerts-note').textContent = e.message; }
}

/* ---------------- system status panel ---------------- */
function sysRow(label, ok, detail) {
  const mark = ok === true ? '✓' : ok === false ? '✗' : '…';
  const cls = ok === true ? 'up' : ok === false ? 'down' : 'mut';
  return '<div class="sys-row"><span class="' + cls + '">' + mark + '</span><b>' +
    esc(label) + '</b><span class="mut">' + esc(detail || '') + '</span></div>';
}

async function loadSystemStatus() {
  const body = $('system-status-body');
  if (!body) return;
  try {
    const s = await get('/api/system/status');
    const dbSt = s.database || {}, fr = s.data_freshness || {};
    const ol = s.ollama || {}, bk = s.backups || {}, cand = s.universe_candidates || {};
    body.innerHTML =
      sysRow('پایگاه داده', dbSt.ok,
        'نماد ' + fa(dbSt.instruments ?? '—') + ' · پوشش روزانه ' + fa(dbSt.bars_daily ?? '—') + ' ردیف') +
      sysRow('تازگی داده', fr.ok,
        fr.ok ? ('جلسهٔ موردانتظار: ' + (fr.expected_session || '—')) : (fr.reason || 'دادهٔ امروز در دسترس نیست')) +
      sysRow('استخراج خبر (Ollama)', ol.ok,
        ol.ok ? 'متصل است' : 'در دسترس نیست؛ لایهٔ قواعد فارسی فعال است') +
      sysRow('بکاپ runtime', bk.latest_at ? true : null,
        bk.latest_at ? ('آخرین بکاپ: ' + String(bk.latest_at).slice(0, 16)) : 'هنوز بکاپی گرفته نشده است (دستور: make backup)') +
      sysRow('صف بررسی نماد', null,
        cand.count == null ? 'اطلاعاتی در دسترس نیست' : fa(cand.count) + ' نماد در صف گسترش یونیورس');
    const note = $('system-status-note');
    if (note) note.textContent = s.generated_at || '';
  } catch (e) {
    body.innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
}

function toggleSystemStatus() {
  const panel = $('system-panel');
  if (!panel) return;
  panel.hidden = !panel.hidden;
  if (!panel.hidden) loadSystemStatus();
}

/* ---------------- boot ---------------- */
async function initAuth() {
  try {
    const d = await get('/api/auth/status');
    if (d.enabled) {
      $('logout-btn').style.display = '';
      if (!d.authenticated) { location.href = '/login'; return false; }
    }
    // The switch is shared by every user, so only the server's admin gets it.
    // The state text beside it stays visible to everyone.
    if (d.is_admin === false) $('news-impact-toggle').style.display = 'none';
  } catch (e) { /* auth may be disabled */ }
  return true;
}

function logout() {
  fetch('/api/auth/logout', { method: 'POST' }).finally(() => { location.href = '/login'; });
}

const THEME_COLORS = {
  dark: '#0b1017', light: '#f5f6f8', paper: '#f6f0e4', ocean: '#06131f',
};
function applyTheme(name) {
  const theme = THEME_COLORS[name] ? name : 'dark';
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem('tse-theme', theme);
  const meta = document.querySelector ? document.querySelector('meta[name="theme-color"]') : null;
  if (meta) meta.setAttribute('content', THEME_COLORS[theme]);
}
function initPrefs() {
  const saved = localStorage.getItem('tse-theme') || 'dark';
  applyTheme(saved);
  const themeSel = $('theme-select'), langSel = $('lang-select');
  if (themeSel) {
    themeSel.value = saved;
    themeSel.addEventListener('change', e => applyTheme(e.target.value));
  }
  if (langSel) {
    langSel.value = LANG;
    langSel.addEventListener('change', e => {
      localStorage.setItem('tse-lang', e.target.value === 'en' ? 'en' : 'fa');
      location.reload();
    });
  }
}

function init() {
  initPrefs();
  initTypography();
  document.querySelectorAll('#dash-nav button').forEach(b => {
    b.addEventListener('click', () => openView(b.dataset.view));
  });
  if ($('save-watchlist')) $('save-watchlist').addEventListener('click', saveProfile);
  $('export-codal').addEventListener('click', exportCodal);
  $('print-btn').addEventListener('click', printAll);
  const sysBtn = $('system-status-btn');
  if (sysBtn) sysBtn.addEventListener('click', toggleSystemStatus);
  $('logout-btn').addEventListener('click', logout);
  $('news-impact-toggle')?.addEventListener('click', async () => {
    const b = $('news-impact-toggle');
    const want = b.getAttribute('aria-pressed') !== 'true';
    b.disabled = true;
    try {
      syncImpactToggle(await postJson('/api/news/impact-auto', { enabled: want }));
    } catch (e) { b.textContent = 'خطا: ' + e.message; }
    finally { b.disabled = false; }
  });
  $('cal-month-prev')?.addEventListener('click', () => calShiftMonth(-1));
  $('cal-month-next')?.addEventListener('click', () => calShiftMonth(1));
  $('cal-session-count')?.addEventListener('change', calLoadSessions);
  $('cal-up-days')?.addEventListener('change', calLoadUpcoming);
  $('cal-up-limit')?.addEventListener('change', calLoadUpcoming);
  $('news-modal-close').addEventListener('click', closeNewsModal);
  $('news-modal').addEventListener('click', e => {
    if (e.target && e.target.id === 'news-modal') closeNewsModal();
  });
  if (document.addEventListener) {
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') closeNewsModal();
    });
  }
  initAuth();
  $('codal-load').addEventListener('click', loadCodalNews);
  $('chart-symbol').addEventListener('change', async e => {
    S.selected = e.target.value;
    await loadSymbol(S.selected);
  });
  let _rangeSeq = 0;
  document.querySelectorAll('#chart-ranges button').forEach(b => {
    b.addEventListener('click', async () => {
      const seq = ++_rangeSeq;
      const raw = b.dataset.range;
      S.range = /^\d+$/.test(raw) ? Number(raw) : raw;
      document.querySelectorAll('#chart-ranges button').forEach(x => x.classList.toggle('active', x === b));
      if (isIntradayRange()) {
        await loadIntraday(S.range);
        if (seq !== _rangeSeq) return;
      } else {
        const n = $('chart-range-note'); if (n) n.textContent = '';
      }
      drawSymbolChart();
    });
  });
  $('overlay-sma').addEventListener('change', drawSymbolChart);
  $('overlay-bb').addEventListener('change', drawSymbolChart);
  $('market-load').addEventListener('click', loadMarketDetails);
  if ($('arb-refresh')) $('arb-refresh').addEventListener('click', loadArbitrage);
  if ($('fund-refresh')) $('fund-refresh').addEventListener('click', loadFundamentals);
  if ($('cross-asset-load')) $('cross-asset-load').addEventListener('click', loadCrossAsset);
  if ($('cross-asset-sessions')) $('cross-asset-sessions').addEventListener('change', loadCrossAsset);
  $('market-symbol').addEventListener('change', loadMarketDetails);
  $('screener-run').addEventListener('click', loadScreener);
  $('watch-flow-run').addEventListener('click', loadWatchFlow);
  $('lab-example-json').addEventListener('click', () => loadExample('json'));
  $('lab-example-python').addEventListener('click', () => loadExample('python'));
  $('lab-validate').addEventListener('click', validateLab);
  $('lab-save').addEventListener('click', saveLab);
  $('lab-run').addEventListener('click', runLab);
  $('lab-kind').addEventListener('change', () => {
    $('lab-fmt').value = $('lab-kind').value === 'python' ? 'py' : 'json';
  });
  loadProfile();
  loadOverview();
  // پیشبینی من is the landing page: fill its symbol picker and draw the context
  // on first paint, not only after a tab click. The forecast module is bundled
  // after this one and owns `FC`, so the call waits one tick; calling it here
  // directly throws "Cannot access 'FC' before initialization".
  if (S.view === 'forecast') {
    setTimeout(() => { if (S.view === 'forecast') loadForecastView(); }, 0);
  } else if (S.view === 'charts') {
    loadSymbolsList();
  }
}

init();

/* ======================================================================
   Features view — timeframe chart, history screener, user-defined alerts.
   All numbers come from /api/bars, /api/features, /api/screener and
   /api/alerts. Nothing here computes an indicator in the browser: two
   implementations of RSI is how two pages end up disagreeing.
   ====================================================================== */

const FEAT = { symbol: null, symbols: [], rules: [], kinds: {}, lastBars: null };

function featEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function featPct(v, d) {
  if (v == null || Number.isNaN(v)) return '—';
  return (v * 100).toFixed(d == null ? 1 : d) + '٪';
}

function featNum(v, d) {
  if (v == null || Number.isNaN(v)) return '—';
  return Number(v).toLocaleString('fa-IR', { maximumFractionDigits: d == null ? 2 : d });
}

async function featLoadSymbols() {
  if (FEAT.symbols.length) return FEAT.symbols;
  try {
    const d = await getJSON('/api/config');
    FEAT.symbols = (d.universes && d.universes.live) || [];
  } catch (e) { FEAT.symbols = []; }
  const fill = (el, onPick) => {
    if (!el) return;
    el.innerHTML = FEAT.symbols.map(s => '<option value="' + featEsc(s) + '">' + featEsc(s) + '</option>').join('');
    if (onPick) el.onchange = onPick;
  };
  fill($('feat-symbol'), () => { FEAT.symbol = $('feat-symbol').value; loadFeatureView(); });
  fill($('alert-symbol'));
  return FEAT.symbols;
}

function featPath(values, w, h, pad) {
  const vals = values.filter(v => v != null && !Number.isNaN(v));
  if (!vals.length) return { d: '', min: 0, max: 0 };
  let lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
  if (hi === lo) { hi = lo + 1; }
  const x = i => pad + (i / Math.max(1, values.length - 1)) * (w - 2 * pad);
  const y = v => h - pad - ((v - lo) / (hi - lo)) * (h - 2 * pad);
  let d = '', started = false;
  values.forEach((v, i) => {
    if (v == null || Number.isNaN(v)) { started = false; return; }
    d += (started ? ' L' : ' M') + x(i).toFixed(1) + ' ' + y(v).toFixed(1);
    started = true;
  });
  return { d: d, min: lo, max: hi };
}

function featDrawChart(payload, series) {
  const svg = $('feat-chart');
  if (!svg) return;
  const W = 980, H = 320, PAD = 28;
  const s = payload.series || {};
  const layers = [];
  const legend = [];

  const add = (values, cls, label) => {
    const p = featPath(values, W, H, PAD);
    if (!p.d) return;
    layers.push('<path class="' + cls + '" d="' + p.d + '" fill="none"/>');
    if (label) legend.push('<span class="' + cls + '">' + featEsc(label) + '</span>');
  };

  if (series === 'price') {
    add(s.Close, 'ln-price', 'قیمت پایانی');
    add(s.sma20, 'ln-sma20', 'میانگین ۲۰');
    add(s.sma50, 'ln-sma50', 'میانگین ۵۰');
  } else if (series === 'rsi') {
    add(s.rsi14, 'ln-rsi', 'RSI(۱۴)');
    layers.push('<line class="ln-guide" x1="' + PAD + '" y1="' + (H - PAD - (0.7 * (H - 2 * PAD))).toFixed(0) +
      '" x2="' + (W - PAD) + '" y2="' + (H - PAD - (0.7 * (H - 2 * PAD))).toFixed(0) + '"/>');
  } else if (series === 'adx') {
    add(s.adx14, 'ln-adx', 'ADX(۱۴)');
  } else if (series === 'atr') {
    add(s.atr_pct, 'ln-atr', 'ATR درصدی');
  } else if (series === 'vol') {
    add(s.vol20, 'ln-vol', 'نوسان ۲۰ روزه');
  } else if (series === 'flat') {
    add(s.flat_share20, 'ln-flat', 'سهم کندل بی معامله');
  }
  svg.innerHTML = layers.join('');
  $('feat-legend').innerHTML = legend.join(' ');
}

function featRenderSummary(d) {
  const box = $('feat-summary');
  if (!box) return;
  if (!d || !d.summary || !d.summary.ok) {
    box.innerHTML = '<p class="note">وضعیت این نماد در دسترس نیست.</p>';
    return;
  }
  const s = d.summary;
  const liq = s.liquidity || {};
  const trendFa = { strong: 'روند قوی', weak: 'روند ضعیف', none: 'بدون روند', unknown: 'نامشخص' }[s.trend_strength] || '—';
  const rsiFa = { overbought: 'اشباع خرید', oversold: 'اشباع فروش', middle: 'میانه', unknown: 'نامشخص' }[s.rsi_position] || '—';
  box.innerHTML =
    '<table class="kv"><tbody>' +
    '<tr><th>قیمت پایانی</th><td class="num">' + featNum(s.close, 0) + '</td></tr>' +
    '<tr><th>روند</th><td>' + featEsc(trendFa) + ' · ADX ' + featNum(s.adx14, 1) + '</td></tr>' +
    '<tr><th>RSI</th><td>' + featEsc(rsiFa) + ' · ' + featNum(s.rsi14, 1) + '</td></tr>' +
    '<tr><th>جایگاه در بازهٔ ۲۰ روزه</th><td class="num">' + featPct(s.range_pos20, 0) + '</td></tr>' +
    '<tr><th>افت از سقف</th><td class="num">' + featPct(s.drawdown, 1) + '</td></tr>' +
    '<tr><th>نوسان سالانه</th><td class="num">' + featPct(s.vol20, 1) + '</td></tr>' +
    '<tr><th>کندل بی معامله (۲۰ روز)</th><td class="num">' + featPct(liq.flat_share20, 0) + '</td></tr>' +
    '<tr><th>جلسات</th><td class="num">' + featNum(s.sessions, 0) + '</td></tr>' +
    '</tbody></table>' +
    '<p class="note">' + featEsc(s.notice || '') + '</p>' +
    (d.coverage ? '<p class="note">پوشش فیچر: RSI ' + featPct(d.coverage.rsi14, 0) + ' · ADX ' + featPct(d.coverage.adx14, 0) + '</p>' : '');
  $('feat-asof').textContent = s.as_of ? 'تا ' + s.as_of : '';
}

async function loadFeatureChart() {
  const sym = $('feat-symbol').value;
  const tf = $('feat-timeframe').value;
  const series = $('feat-series').value;
  if (!sym) return;
  try {
    const d = await getJSON('/api/features/' + encodeURIComponent(sym) + '/history?timeframe=' +
      tf + '&limit=250&columns=Close,sma20,sma50,rsi14,adx14,atr_pct,vol20,flat_share20');
    FEAT.lastBars = d;
    featDrawChart(d, series);
    const w = ($('feat-window-note'));
    if (w) w.textContent = d.dates && d.dates.length ? d.dates[0] + ' → ' + d.dates[d.dates.length - 1] : '';
    const st = $('feat-stats');
    if (st && d.series && d.series.Close) {
      const c = d.series.Close.filter(v => v != null);
      if (c.length) st.textContent = 'کمینه ' + featNum(Math.min.apply(null, c), 0) +
        ' · بیشینه ' + featNum(Math.max.apply(null, c), 0) + ' · ' + c.length + ' نقطه';
    }
  } catch (e) {
    const svg = $('feat-chart'); if (svg) svg.innerHTML = '';
    const st = $('feat-stats'); if (st) st.textContent = 'نمودار در دسترس نیست: ' + (e.message || 'خطا');
  }
}

async function loadFeatureSummary() {
  const sym = $('feat-symbol').value;
  const tf = $('feat-timeframe').value;
  if (!sym) return;
  try {
    const d = await getJSON('/api/features/' + encodeURIComponent(sym) + '?timeframe=' + tf);
    featRenderSummary(d);
  } catch (e) {
    $('feat-summary').innerHTML = '<p class="note">وضعیت نماد خوانده نشد.</p>';
  }
}

async function loadScreenPresets() {
  try {
    const d = await getJSON('/api/screener/presets');
    const p = $('screen-preset'), s = $('screen-sort');
    if (p) p.innerHTML = '<option value="">همهٔ نماد ها</option>' +
      (d.items || []).map(i => '<option value="' + featEsc(i.name) + '">' + featEsc(i.label) + '</option>').join('');
    if (s) {
      s.innerHTML = (d.sorts || []).map(x => '<option value="' + featEsc(x) + '">' + featEsc(x) + '</option>').join('');
      if (!s.value) s.value = 'ret_20';
    }
  } catch (e) { /* the table still works without presets */ }
}

async function loadFeatureScreener() {
  const preset = $('screen-preset') ? $('screen-preset').value : '';
  const sort = ($('screen-sort') && $('screen-sort').value) || 'ret_20';
  const limit = $('screen-limit') ? $('screen-limit').value : 25;
  let url = '/api/screener?sort=' + encodeURIComponent(sort) + '&limit=' + limit;
  if (preset) url += '&preset=' + encodeURIComponent(preset);
  try {
    const d = await getJSON(url);
    const q = $('screen-question');
    if (q) q.textContent = d.question || '';
    const rows = d.items || [];
    const box = $('screen-table');
    if (!rows.length) {
      box.innerHTML = '<p class="note">هیچ نمادی این پرسش را برآورده نمی کند' +
        (d.counts && d.counts.excluded_for_missing_data ? ' (' + d.counts.excluded_for_missing_data + ' نماد به دلیل نبود داده کنار گذاشته شد)' : '') + '.</p>';
    } else {
      box.innerHTML = '<table><thead><tr><th>نماد</th><th>قیمت</th><th>تغییر</th>' +
        '<th>۲۰ روزه</th><th>RSI</th><th>ADX</th><th>افت</th><th>بی معامله</th></tr></thead><tbody>' +
        rows.map(r => '<tr><td>' + featEsc(r.symbol) + '</td><td class="num">' + featNum(r.close, 0) +
          '</td><td class="num">' + featPct(r.ret, 2) + '</td><td class="num">' + featPct(r.ret_20, 1) +
          '</td><td class="num">' + featNum(r.rsi14, 0) + '</td><td class="num">' + featNum(r.adx14, 0) +
          '</td><td class="num">' + featPct(r.drawdown, 1) + '</td><td class="num">' + featPct(r.flat_share20, 0) +
          '</td></tr>').join('') + '</tbody></table>' +
        '<p class="note">' + featEsc(d.notice || '') + '</p>' +
        (d.caveat ? '<p class="note">' + featEsc(d.caveat) + '</p>' : '');
    }
  } catch (e) {
    $('screen-table').innerHTML = '<p class="note">فیلتر خوانده نشد.</p>';
  }
}

async function loadMarketSummary() {
  const box = $('market-summary');
  if (!box) return;
  try {
    const d = await getJSON('/api/market/summary');
    if (!d.ok) { box.innerHTML = '<p class="note">خلاصه در دسترس نیست.</p>'; return; }
    const s = d.summary;
    const rsi = s.rsi_buckets || {};
    box.innerHTML =
      '<table class="kv"><tbody>' +
      '<tr><th>نماد های پوشش داده شده</th><td class="num">' + featNum(s.symbols, 0) + '</td></tr>' +
      '<tr><th>افزایش / کاهش</th><td class="num">' + featNum(s.advances, 0) + ' / ' + featNum(s.declines, 0) + '</td></tr>' +
      '<tr><th>میانهٔ تغییر</th><td class="num">' + featPct(s.median_ret, 2) + '</td></tr>' +
      '<tr><th>RSI زیر ۳۰</th><td class="num">' + featNum(rsi['<30'], 0) + '</td></tr>' +
      '<tr><th>RSI بالای ۷۰</th><td class="num">' + featNum(rsi['>=70'], 0) + '</td></tr>' +
      '<tr><th>کم نقدشونده</th><td class="num">' + featNum(s.illiquid_count, 0) + '</td></tr>' +
      '</tbody></table>' +
      '<p class="note">' + featEsc(s.notice || '') + '</p>' +
      '<p class="note">' + featEsc(d.disclaimer || '') + '</p>';
    $('summary-asof').textContent = s.as_of ? 'تا ' + s.as_of : '';
  } catch (e) {
    box.innerHTML = '<p class="note">خلاصه خوانده نشد.</p>';
  }
}

async function loadAlertKinds() {
  try {
    const d = await getJSON('/api/alerts/rules');
    FEAT.kinds = d.kinds || {};
    FEAT.rules = d.rules || [];
    const sel = $('alert-kind');
    if (sel) {
      sel.innerHTML = Object.keys(FEAT.kinds).map(k =>
        '<option value="' + featEsc(k) + '">' + featEsc(FEAT.kinds[k].label || k) + '</option>').join('');
      sel.onchange = featAlertKindChanged;
      featAlertKindChanged();
    }
    featRenderRules();
  } catch (e) {
    $('alert-rules').innerHTML = '<p class="note">قاعده ها خوانده نشد.</p>';
  }
}

function featAlertKindChanged() {
  const k = $('alert-kind').value;
  const meta = FEAT.kinds[k] || {};
  const wrap = $('alert-value-wrap');
  // a flag rule has no numeric threshold; hiding the input avoids a silent zero
  if (wrap) wrap.style.display = meta.unit === 'flag' ? 'none' : '';
  const note = $('alert-count');
  if (note && meta.description) note.textContent = meta.description;
}

function featRenderRules() {
  const box = $('alert-rules');
  if (!box) return;
  if (!FEAT.rules.length) {
    box.innerHTML = '<p class="note">قاعده ای ثبت نشده. یک شرط بگذار تا فقط وقتی نقض شد خبردار شوی.</p>';
    return;
  }
  box.innerHTML = '<table><thead><tr><th>نماد</th><th>قاعده</th><th>مقدار</th><th></th></tr></thead><tbody>' +
    FEAT.rules.map((r, i) => '<tr><td>' + featEsc(r.symbol) + '</td><td>' +
      featEsc((FEAT.kinds[r.kind] && FEAT.kinds[r.kind].label) || r.kind) + '</td><td class="num">' +
      (r.value == null ? '—' : featNum(r.value, 2)) + '</td>' +
      '<td><button class="btn btn-sm" data-del-rule="' + i + '">حذف</button></td></tr>').join('') +
    '</tbody></table>';
  box.querySelectorAll('[data-del-rule]').forEach(b => {
    b.onclick = async () => {
      const i = Number(b.dataset.delRule);
      FEAT.rules.splice(i, 1);
      await featSaveRules();
    };
  });
}

async function featSaveRules() {
  try {
    const res = await fetch('/api/alerts/rules', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rules: FEAT.rules })
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'خطا');
    await loadAlertKinds();
  } catch (e) {
    $('alert-results').innerHTML = '<p class="note">ذخیره نشد: ' + featEsc(_netError(e).message) + '</p>';
  }
}

async function featAddRule() {
  const sym = $('alert-symbol').value;
  const kind = $('alert-kind').value;
  const meta = FEAT.kinds[kind] || {};
  const raw = $('alert-value').value;
  const rule = { symbol: sym, kind: kind, note: $('alert-note').value || '' };
  if (meta.unit !== 'flag') {
    const v = parseFloat(raw);
    if (!Number.isFinite(v) || v <= 0) {
      $('alert-results').innerHTML = '<p class="note">مقدار باید عددی مثبت باشد.</p>';
      return;
    }
    rule.value = v;
  }
  FEAT.rules.push(rule);
  await featSaveRules();
  $('alert-note').value = '';
}

async function featEvaluate() {
  try {
    const d = await getJSON('/api/alerts/evaluate?persist=true');
    const box = $('alert-results');
    if (!d.items || !d.items.length) {
      box.innerHTML = '<p class="note">هیچ شرطی برقرار نیست. این به معنی امن بودن بازار نیست؛ فقط یعنی شرط های تو نقض نشده اند.</p>';
      return;
    }
    box.innerHTML = '<ul class="alert-list">' + d.items.map(a =>
      '<li class="sev-' + featEsc(a.severity) + '"><b>' + featEsc(a.title) + '</b><br>' +
      featEsc(a.detail) + '</li>').join('') + '</ul>';
  } catch (e) {
    $('alert-results').innerHTML = '<p class="note">بررسی انجام نشد.</p>';
  }
}

function notifyShowSub(name) {
  NOTIFY_SUB = name === 'lab' ? 'lab' : 'alerts';
  document.querySelectorAll('[data-notify-sub]').forEach(b => {
    const on = b.dataset.notifySub === NOTIFY_SUB;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  const alerts = $('notify-sub-alerts');
  const lab = $('notify-sub-lab');
  if (alerts) { alerts.hidden = NOTIFY_SUB !== 'alerts'; alerts.classList.toggle('active', NOTIFY_SUB === 'alerts'); }
  if (lab) { lab.hidden = NOTIFY_SUB !== 'lab'; lab.classList.toggle('active', NOTIFY_SUB === 'lab'); }
  if (NOTIFY_SUB === 'lab') loadLab();
}

async function loadNotifyView() {
  await fillSymbolSelect('alert-symbol');
  notifyShowSub(NOTIFY_SUB);
  await Promise.all([loadAlertKinds(), studioLoad(), baleLoad(), tgLoad()]);
}

async function loadFeatureView() {
  await featLoadSymbols();
  if ($('feat-symbol') && !$('feat-symbol').value && FEAT.symbols.length) {
    $('feat-symbol').value = FEAT.symbols[0];
  }
  // The sort/preset selects are filled by /api/screener/presets. Running the
  // screener concurrently used to send sort='' and every row showed a failure.
  await loadScreenPresets();
  await Promise.all([
    loadFeatureChart(), loadFeatureSummary(),
    loadFeatureScreener(), loadMarketSummary()
  ]);
}

/* wire the controls once */
(function featWire() {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
  on('feat-timeframe', 'change', () => { loadFeatureChart(); loadFeatureSummary(); });
  on('feat-series', 'change', () => loadFeatureChart());
  on('screen-preset', 'change', loadFeatureScreener);
  on('screen-sort', 'change', loadFeatureScreener);
  on('screen-limit', 'change', loadFeatureScreener);
  on('alert-add', 'click', featAddRule);
  on('alert-eval', 'click', featEvaluate);
})();

/* ======================================================================
   Persian voice player (server neural TTS with browser speechSynthesis fallback)
   ====================================================================== */
(function ttsWire() {
  const LS_VOICE = 'tse_tts_voice';
  const LS_ALERTS = 'tse_voice_alerts';
  const st = { queue: [], playing: false, audio: null, url: null, gen: 0, currentText: '' };
  const _subs = [];

  window.tseSubscribe = function (fn) { if (typeof fn === 'function') _subs.push(fn); };
  function emit() {
    _subs.forEach(fn => { try { fn(st.playing); } catch (e) { /* listener isolation */ } });
  }
  function currentVoice() {
    const v = localStorage.getItem(LS_VOICE);
    return v === 'farid' ? 'farid' : 'dilara';
  }
  function syncVoiceSelects() {
    const v = currentVoice();
    document.querySelectorAll('.tts-voice-select').forEach(el => { el.value = v; });
  }
  function cleanupAudio() {
    if (st.audio) {
      st.audio.onended = null;
      st.audio.onerror = null;
      try { st.audio.pause(); } catch (e) { /* ignore */ }
      st.audio = null;
    }
    if (st.url) {
      try { URL.revokeObjectURL(st.url); } catch (e) { /* ignore */ }
      st.url = null;
    }
  }
  function finishStep(gen) {
    if (gen !== st.gen) return;
    cleanupAudio();
    if (st.queue.length) _next(gen);
    else { st.playing = false; st.currentText = ''; emit(); }
  }

  function _browserSpeak(text, done) {
    if (!('speechSynthesis' in window)) { done(); return; }
    let finished = false;
    const timer = setTimeout(() => { if (!finished) { finished = true; done(); } },
      Math.min(60000, Math.max(4000, text.length * 220)));
    const once = () => { if (!finished) { finished = true; clearTimeout(timer); done(); } };
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = 'fa-IR';
      u.rate = 0.95;
      const vs = window.speechSynthesis.getVoices() || [];
      const fa = vs.find(v => v.lang && v.lang.toLowerCase().indexOf('fa') === 0);
      if (fa) u.voice = fa;
      u.onend = once;
      u.onerror = once;
      window.speechSynthesis.speak(u);
    } catch (e) { once(); }
  }

  async function _next(gen) {
    const item = st.queue.shift();
    if (!item) { st.playing = false; st.currentText = ''; emit(); return; }
    st.currentText = item.text;
    st.playing = true;
    emit();
    const done = () => finishStep(gen);
    try {
      const r = await fetch('/api/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ text: item.text, voice: currentVoice() }),
      });
      if (gen !== st.gen) return;
      if (r.ok) {
        const blob = await r.blob();
        if (gen !== st.gen) return;
        st.url = URL.createObjectURL(blob);
        const a = new Audio(st.url);
        st.audio = a;
        a.onended = done;
        a.onerror = () => { cleanupAudio(); if (gen === st.gen) _browserSpeak(item.text, done); };
        await a.play().catch(() => { cleanupAudio(); if (gen === st.gen) _browserSpeak(item.text, done); });
        return;
      }
    } catch (e) { /* network/server unavailable: use browser voice below */ }
    if (gen === st.gen) _browserSpeak(item.text, done);
  }

  window.tseSpeak = function (text, opts) {
    const t = String(text || '').trim();
    if (!t) return;
    const alertMode = !!(opts && opts.alert);
    if (!alertMode) window.tseStop();
    // Avoid speaking the exact same alert twice while it is queued or playing.
    if (st.currentText === t || st.queue.some(q => q.text === t)) return;
    if (st.queue.length >= 5) st.queue.shift();
    st.queue.push({ text: t });
    if (!st.playing) { st.playing = true; _next(st.gen); }
  };

  window.tseStop = function () {
    st.gen += 1;
    st.queue = [];
    st.playing = false;
    st.currentText = '';
    cleanupAudio();
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (e) { /* ignore */ }
    }
    emit();
  };
  window.tseIsSpeaking = function () { return st.playing; };
  window.tseVoiceAlertsEnabled = function () { return localStorage.getItem(LS_ALERTS) === '1'; };

  function syncAlertsBtn() {
    const b = document.getElementById('voice-alerts-toggle');
    if (!b) return;
    const on = window.tseVoiceAlertsEnabled();
    b.textContent = on ? 'هشدار صوتی: روشن' : 'هشدار صوتی: خاموش';
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  syncVoiceSelects();
  syncAlertsBtn();
  document.querySelectorAll('.tts-voice-select').forEach(el => {
    el.addEventListener('change', () => {
      localStorage.setItem(LS_VOICE, el.value === 'farid' ? 'farid' : 'dilara');
      syncVoiceSelects();
    });
  });
  const vb = document.getElementById('voice-alerts-toggle');
  if (vb) vb.addEventListener('click', () => {
    const next = !window.tseVoiceAlertsEnabled();
    localStorage.setItem(LS_ALERTS, next ? '1' : '0');
    syncAlertsBtn();
    if (!next) window.tseStop();
  });
  const tb = document.getElementById('voice-alerts-test');
  if (tb) tb.addEventListener('click', () => {
    window.tseSpeak('تست هشدار صوتی. قیمت فولاد به محدودهٔ هدف شما رسید و هشدار برای شما ثبت شد.');
  });

  const bb = document.getElementById('briefing-speak-btn');
  if (bb) {
    window.tseSubscribe(speaking => {
      bb.textContent = speaking ? 'توقف پخش' : 'پخش خلاصه صوتی';
    });
    bb.addEventListener('click', async () => {
      if (window.tseIsSpeaking()) { window.tseStop(); return; }
      const oldLabel = bb.textContent;
      bb.disabled = true;
      bb.textContent = 'در حال آماده سازی…';
      try {
        const r = await fetch('/api/tts/briefing-text', { credentials: 'same-origin' });
        if (!r.ok) throw new Error('خلاصهٔ صوتی فعلاً در دسترس نیست.');
        const d = await r.json();
        const tr = document.getElementById('briefing-transcript');
        if (tr) { tr.textContent = d.text || ''; tr.hidden = !d.text; }
        if (d.text) window.tseSpeak(d.text);
      } catch (e) {
        const tr = document.getElementById('briefing-transcript');
        if (tr) { tr.textContent = _netError(e).message || 'خطا در آماده سازی صدا'; tr.hidden = false; }
      } finally {
        bb.disabled = false;
        if (!window.tseIsSpeaking()) bb.textContent = oldLabel;
      }
    });
  }
})();

/* ======================================================================
   Smart alert studio — Persian text -> validated rule -> panel notice.
   LLM never executes code; it only returns JSON that is validated server-side.
   ====================================================================== */
const STUDIO = { rules: [], preview: null, notifications: [] };
let NOTIFY_SUB = 'alerts';
let _knownNotifIds = null;

function studioMsg(text) {
  const el = $('studio-msg');
  if (el) el.textContent = text || '';
}

function studioRenderRules() {
  const box = $('studio-rules');
  if (!box) return;
  const count = $('studio-count');
  if (count) count.textContent = STUDIO.rules.length
    ? noteFa(STUDIO.rules.length) + ' قاعده' : '';
  if (!STUDIO.rules.length) {
    box.innerHTML = '<p class="note">قاعده ای ثبت نشده. یک هشدار بنویس تا فقط وقتی شرطش برقرار شد در پنل خبردار شوی.</p>';
    return;
  }
  box.innerHTML = STUDIO.rules.map(r =>
    '<div class="studio-rule">' +
      '<b>' + esc(r.name || 'هشدار هوشمند') + '</b>' +
      '<span class="badge ' + (r.enabled ? 'observe' : 'closed') + '" style="margin-inline-start:6px">' +
        (r.enabled ? 'فعال' : 'خاموش') + '</span>' +
      '<div class="summary">' + esc(r.summary || r.text || '') + '</div>' +
      '<div class="meta">' + (r.last_fired_at ? 'آخرین اطلاع: ' + esc(String(r.last_fired_at).slice(0, 16)) : 'هنوز اطلاعی نداده') + '</div>' +
      '<div class="actions">' +
        '<button class="btn btn-sm" data-studio-test="' + esc(r.id) + '">تست همین حالا</button>' +
        '<button class="btn btn-sm" data-studio-toggle="' + esc(r.id) + '">' + (r.enabled ? 'خاموش کن' : 'روشن کن') + '</button>' +
        '<button class="btn btn-sm" data-studio-del="' + esc(r.id) + '">حذف</button>' +
      '</div>' +
    '</div>').join('');
}

async function studioLoad() {
  try {
    const d = await getJSON('/api/alert-studio/rules');
    STUDIO.rules = d.rules || [];
    studioRenderRules();
    const msg = $('studio-msg');
    if (msg && d.notice && !msg.textContent) msg.textContent = d.notice;
  } catch (e) {
    const box = $('studio-rules');
    if (box) box.innerHTML = '<p class="note">قاعده های هوشمند خوانده نشدند.</p>';
  }
}

function studioRenderPreview() {
  const box = $('studio-preview');
  if (!box) return;
  const p = STUDIO.preview;
  if (!p) { box.innerHTML = ''; return; }
  if (p.status === 'needs_clarification') {
    box.innerHTML = '<div class="studio-preview"><div class="ask">' +
      esc(p.question || 'شرط را دقیق تر بنویس.') + '</div></div>';
    return;
  }
  const r = p.rule || {};
  box.innerHTML = '<div class="studio-preview">' +
    '<b>' + esc(r.name || 'هشدار هوشمند') + '</b>' +
    '<p class="note">' + esc(p.summary || '') + '</p>' +
    '<div class="row-actions">' +
      '<button class="btn primary" id="studio-save" type="button">ذخیره و فعال سازی</button>' +
    '</div></div>';
  const save = box.querySelector('#studio-save');
  if (save) save.onclick = studioSave;
}

async function studioCompile() {
  const text = ($('studio-text') || {}).value || '';
  const box = $('studio-preview');
  if (!text.trim()) { studioMsg('متن هشدار را بنویس.'); return; }
  studioMsg('در حال تبدیل به قاعده…');
  try {
    const res = await fetch('/api/alert-studio/compile', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'تبدیل انجام نشد');
    STUDIO.preview = d;
    studioRenderPreview();
    studioMsg(d.status === 'ok' ? 'قاعده ساخته شد؛ تأیید کن و ذخیره کن.' : 'برای دقیق شدن شرط، سؤال بالا را جواب بده.');
  } catch (e) {
    STUDIO.preview = null;
    if (box) box.innerHTML = '';
    studioMsg(_netError(e).message || 'تبدیل انجام نشد.');
  }
}

async function studioSave() {
  const p = STUDIO.preview;
  if (!p || p.status !== 'ok' || !p.rule) return;
  studioMsg('در حال ذخیره…');
  try {
    const res = await fetch('/api/alert-studio/rules', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(p.rule),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'ذخیره نشد');
    STUDIO.preview = null;
    if ($('studio-preview')) $('studio-preview').innerHTML = '';
    if ($('studio-text')) $('studio-text').value = '';
    studioMsg('ذخیره شد. از این به بعد در پنل خبردار می شوی.');
    await studioLoad();
    await studioPoll();
  } catch (e) { studioMsg(_netError(e).message || 'ذخیره نشد.'); }
}

async function studioTest(id) {
  studioMsg('در حال تست…');
  try {
    const d = await postJson('/api/alert-studio/rules/' + encodeURIComponent(id) + '/test', {});
    studioMsg(d.would_fire ? 'الان شرط برقرار است؛ اگر ارزیابی بعدی اجرا شود اطلاع می دهد.' : 'الان شرط برقرار نیست.');
  } catch (e) { studioMsg(_netError(e).message || 'تست انجام نشد.'); }
}

async function studioToggle(id, enabled) {
  try {
    const res = await fetch('/api/alert-studio/rules/' + encodeURIComponent(id), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || 'خطا');
    await studioLoad();
  } catch (e) { studioMsg(_netError(e).message || 'تغییر انجام نشد.'); }
}

async function studioDelete(id) {
  try {
    const res = await fetch('/api/alert-studio/rules/' + encodeURIComponent(id), { method: 'DELETE' });
    if (!res.ok) throw new Error((await res.json()).detail || 'خطا');
    await studioLoad();
  } catch (e) { studioMsg(_netError(e).message || 'حذف انجام نشد.'); }
}

function notifRender() {
  const box = $('notif-list');
  const badge = $('notif-count');
  const unread = STUDIO.notifications.filter(n => !n.read).length;
  if (badge) {
    badge.hidden = unread === 0;
    badge.textContent = noteFa(unread);
  }
  if (!box) return;
  if (!STUDIO.notifications.length) {
    box.innerHTML = '<p class="note">اعلانی نیست. وقتی شرط یکی از قاعده ها برقرار شود اینجا می آید.</p>';
    return;
  }
  box.innerHTML = STUDIO.notifications.map(n =>
    '<div class="notif-item' + (n.read ? '' : ' unread') + '" data-notif-read="' + esc(n.id) + '">' +
      '<b>' + esc(n.title || 'هشدار') + '</b>' +
      '<div>' + esc(n.body || '') + '</div>' +
      '<div class="meta">' + esc(String(n.created_at || '').slice(0, 16)) + '</div>' +
    '</div>').join('');
}

async function notifLoad() {
  try {
    const d = await getJSON('/api/alert-studio/notifications?limit=100');
    STUDIO.notifications = d.items || [];
    if (_knownNotifIds === null) {
      // Never read the existing backlog aloud when the page first opens.
      _knownNotifIds = new Set(STUDIO.notifications.map(n => n.id).filter(Boolean));
    } else {
      const fresh = STUDIO.notifications.filter(n => n.id && !_knownNotifIds.has(n.id) && !n.read);
      STUDIO.notifications.forEach(n => { if (n.id) _knownNotifIds.add(n.id); });
      if (fresh.length && window.tseVoiceAlertsEnabled && window.tseVoiceAlertsEnabled()
          && window.tseSpeak) {
        if (fresh.length <= 2) {
          [...fresh].reverse().forEach(n => {
            window.tseSpeak(String(n.title || 'هشدار') + '. ' + String(n.body || ''), { alert: true });
          });
        } else {
          window.tseSpeak('چند هشدار جدید (' + fresh.length + ' مورد) در پنل ثبت شد.', { alert: true });
        }
      }
    }
    notifRender();
  } catch (e) { /* badge is optional; do not break the page */ }
}

async function notifReadAll() {
  try {
    await postJson('/api/alert-studio/notifications/read', { all: true });
    await notifLoad();
  } catch (e) { /* ignore */ }
}

async function notifMarkOne(id) {
  try {
    await postJson('/api/alert-studio/notifications/read', { ids: [id] });
    await notifLoad();
  } catch (e) { /* ignore */ }
}

async function studioPoll() {
  try {
    const d = await postJson('/api/alert-studio/evaluate', {});
    if (d && d.count) studioMsg(noteFa(d.count) + ' اعلان تازه در پنل ثبت شد.');
    await notifLoad();
  } catch (e) { /* polling must never break the dashboard */ }
}

(function studioWire() {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
  on('studio-compile', 'click', studioCompile);
  on('studio-clear', 'click', () => {
    STUDIO.preview = null;
    if ($('studio-text')) $('studio-text').value = '';
    if ($('studio-preview')) $('studio-preview').innerHTML = '';
    studioMsg('');
  });
  on('notif-bell', 'click', () => {
    const p = $('notif-panel');
    if (!p) return;
    p.hidden = !p.hidden;
    if (!p.hidden) notifLoad();
  });
  on('notif-read-all', 'click', notifReadAll);
  const subs = $('notify-subtabs');
  if (subs) subs.addEventListener('click', e => {
    const b = e.target.closest('[data-notify-sub]');
    if (b) notifyShowSub(b.dataset.notifySub);
  });
  const examples = $('studio-examples');
  if (examples) examples.addEventListener('click', e => {
    const b = e.target.closest('[data-studio-example]');
    if (!b) return;
    if ($('studio-text')) $('studio-text').value = b.dataset.studioExample || '';
    studioCompile();
  });
  const rules = $('studio-rules');
  if (rules) rules.addEventListener('click', e => {
    const t = e.target.closest('[data-studio-test]');
    if (t) { studioTest(t.dataset.studioTest); return; }
    const g = e.target.closest('[data-studio-toggle]');
    if (g) {
      const r = STUDIO.rules.find(x => x.id === g.dataset.studioToggle);
      if (r) studioToggle(r.id, !r.enabled);
      return;
    }
    const d = e.target.closest('[data-studio-del]');
    if (d) studioDelete(d.dataset.studioDel);
  });
  const list = $('notif-list');
  if (list) list.addEventListener('click', e => {
    const item = e.target.closest('[data-notif-read]');
    if (item) notifMarkOne(item.dataset.notifRead);
  });
  _wireMessenger('bale');
  _wireMessenger('tg');
  notifLoad();
  setTimeout(studioPoll, 3500);
  setInterval(studioPoll, 45000);
})();

/* ======================================================================
   Bale & Telegram Messenger bot connections & alert preferences
   ====================================================================== */
const _MSG_CFG = {
  bale: {
    label: 'بله', tokenEnv: 'BALE_BOT_TOKEN', userField: 'bale_username',
    ep: {
      status: '/api/bale/status', link: '/api/bale/link', prefs: '/api/bale/prefs',
      test: '/api/bale/test', disconnect: '/api/bale/disconnect',
    },
  },
  tg: {
    label: 'تلگرام', tokenEnv: 'TELEGRAM_BOT_TOKEN', userField: 'telegram_username',
    ep: {
      status: '/api/telegram/status', link: '/api/telegram/link', prefs: '/api/telegram/prefs',
      test: '/api/telegram/test', disconnect: '/api/telegram/disconnect',
    },
  },
};
const _msgTimers = {};

function _msgStopPoll(prefix) {
  if (_msgTimers[prefix]) { clearInterval(_msgTimers[prefix]); _msgTimers[prefix] = null; }
}

function _msgRender(prefix, d) {
  const cfg = _MSG_CFG[prefix];
  const badge = $(prefix + '-badge');
  const msg = $(prefix + '-msg');
  const linkBtn = $(prefix + '-link-btn');
  const testBtn = $(prefix + '-test-btn');
  const discBtn = $(prefix + '-disconnect-btn');
  const box = $(prefix + '-link-box');
  if (!badge) return;

  const p = d.prefs || {};
  if ($(prefix + '-pref-studio')) $(prefix + '-pref-studio').checked = p.studio_alerts !== false;
  if ($(prefix + '-pref-simple')) $(prefix + '-pref-simple').checked = p.simple_alerts !== false;
  if ($(prefix + '-pref-news')) $(prefix + '-pref-news').checked = p.watchlist_news !== false;

  if (d.connected) {
    _msgStopPoll(prefix);
    const uname = d[cfg.userField] || d.username || '';
    const who = uname ? '@' + uname : (d.first_name || ('حساب ' + cfg.label));
    badge.className = 'badge pos';
    badge.textContent = 'متصل (' + who + ')';
    if (linkBtn) linkBtn.textContent = 'تغییر یا اتصال مجدد';
    if (testBtn) testBtn.hidden = false;
    if (discBtn) discBtn.hidden = false;
    if (box) { box.hidden = true; box.innerHTML = ''; }
    if (msg && !msg.textContent) {
      msg.textContent = d.last_error
        ? ('خطای اخیر ' + cfg.label + ': ' + d.last_error)
        : ('پیام ها به صورت خودکار به ' + cfg.label + ' ارسال می شوند.');
    }
    return;
  }

  if (testBtn) testBtn.hidden = true;
  if (discBtn) discBtn.hidden = true;
  if (linkBtn) linkBtn.textContent = 'اتصال به ' + cfg.label;

  if (!d.configured) {
    badge.className = 'badge neu';
    badge.textContent = 'نیاز به توکن سرور';
    if (msg && !msg.textContent) {
      msg.textContent = 'توکن ' + cfg.tokenEnv + ' هنوز روی سرور تنظیم نشده است؛ لینک موقت را می توانید بسازید اما ارسال پس از ثبت توکن فعال می شود.';
    }
  } else {
    badge.className = 'badge observe';
    badge.textContent = 'متصل نیست';
    if (msg && !msg.textContent) {
      msg.textContent = d.last_error ? ('خطا: ' + d.last_error) : '';
    }
  }

  if (box && d.pending_code) {
    box.hidden = false;
    const mins = Math.max(1, Math.ceil((d.expires_in_s || 600) / 60));
    box.innerHTML =
      '<div class="studio-preview">' +
        '<b>لینک یک بارمصرف اتصال آماده است</b>' +
        '<p class="note">روی دکمهٔ زیر بزن و در ربات ' + cfg.label + ' دکمهٔ Start را بزن (اعتبار: ' + noteFa(mins) + ' دقیقه):</p>' +
        '<div class="row-actions" style="flex-wrap:wrap">' +
          (d.deep_link
            ? '<a class="btn primary" href="' + esc(d.deep_link) + '" target="_blank" rel="noopener noreferrer">باز کردن در ' + cfg.label + '</a>'
            : '') +
          '<code dir="ltr" style="padding:6px 10px;border-radius:8px;background:rgba(255,255,255,.06)">' +
            esc(d.manual_command || ('/start ' + d.pending_code)) + '</code>' +
        '</div>' +
      '</div>';
    if (d.configured && !_msgTimers[prefix]) {
      _msgTimers[prefix] = setInterval(() => {
        if (S.view === 'notify') _msgLoad(prefix);
        else _msgStopPoll(prefix);
      }, 4000);
    }
  } else if (box) {
    box.hidden = true;
    box.innerHTML = '';
    _msgStopPoll(prefix);
  }
}

async function _msgLoad(prefix) {
  const cfg = _MSG_CFG[prefix];
  try {
    _msgRender(prefix, await getJSON(cfg.ep.status));
  } catch (e) {
    if ($(prefix + '-msg')) $(prefix + '-msg').textContent = e.message || ('وضعیت ' + cfg.label + ' خوانده نشد.');
  }
}

async function _msgCreateLink(prefix) {
  const cfg = _MSG_CFG[prefix], msg = $(prefix + '-msg');
  if (msg) msg.textContent = 'در حال ساخت لینک اختصاصی…';
  try {
    await postJson(cfg.ep.link, {});
    if (msg) msg.textContent = '';
    await _msgLoad(prefix);
  } catch (e) {
    if (msg) msg.textContent = e.message || 'ساخت لینک ممکن نشد.';
  }
}

async function _msgSavePrefs(prefix) {
  const cfg = _MSG_CFG[prefix], msg = $(prefix + '-msg');
  try {
    const d = await postJson(cfg.ep.prefs, {
      studio_alerts: !!($(prefix + '-pref-studio') && $(prefix + '-pref-studio').checked),
      simple_alerts: !!($(prefix + '-pref-simple') && $(prefix + '-pref-simple').checked),
      watchlist_news: !!($(prefix + '-pref-news') && $(prefix + '-pref-news').checked),
    });
    if (msg) msg.textContent = 'تنظیمات ارسال ' + cfg.label + ' ذخیره شد.';
    _msgRender(prefix, d);
  } catch (e) {
    if (msg) msg.textContent = e.message || 'ذخیره نشد.';
  }
}

async function _msgSendTest(prefix) {
  const cfg = _MSG_CFG[prefix], msg = $(prefix + '-msg');
  if (msg) msg.textContent = 'در حال ارسال پیام آزمایشی…';
  try {
    await postJson(cfg.ep.test, {});
    if (msg) msg.textContent = 'پیام آزمایشی به ' + cfg.label + ' ارسال شد.';
  } catch (e) {
    if (msg) msg.textContent = 'خطا: ' + (e.message || 'ارسال نشد');
  }
}

async function _msgDisconnect(prefix) {
  const cfg = _MSG_CFG[prefix], msg = $(prefix + '-msg');
  try {
    const d = await postJson(cfg.ep.disconnect, {});
    if (msg) msg.textContent = 'اتصال ' + cfg.label + ' قطع شد.';
    _msgRender(prefix, d);
  } catch (e) {
    if (msg) msg.textContent = e.message || 'قطع اتصال انجام نشد.';
  }
}

function _wireMessenger(prefix) {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
  on(prefix + '-link-btn', 'click', () => _msgCreateLink(prefix));
  on(prefix + '-test-btn', 'click', () => _msgSendTest(prefix));
  on(prefix + '-disconnect-btn', 'click', () => _msgDisconnect(prefix));
  ['studio', 'simple', 'news'].forEach(k =>
    on(prefix + '-pref-' + k, 'change', () => _msgSavePrefs(prefix)));
}

function baleLoad() { return _msgLoad('bale'); }
function tgLoad() { return _msgLoad('tg'); }

/* ======================================================================
   Labs & Advanced Decision Tools:
   2. Knowledge Graph  3. Codal Detective
   4. Excitement Radar & Bookmap  5. Bull vs Bear Debate
   7/8. Macro Simulator & Regime  10. Safe Data Copilot (with Web Speech voice support)
   ====================================================================== */
(function () {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };

  function _num(v, digits) {
    if (v == null || Number.isNaN(Number(v))) return '—';
    return Number(v).toLocaleString('fa-IR', { maximumFractionDigits: digits == null ? 2 : digits });
  }

  /* ---- Populate symbol selects ---- */
  async function _initLabSelects() {
    await Promise.all([
      fillSymbolSelect('bookmap-symbol'),
      fillSymbolSelect('debate-symbol'),
    ]);
  }

  /* ---- 4 & 9. Radar & Bookmap ---- */
  async function _runRadar() {
    const tbl = $('radar-table');
    if (!tbl) return;
    tbl.innerHTML = '<p class="note">در حال اسکن رادار هیجان…</p>';
    try {
      const d = await getJSON('/api/radar/excitement');
      if ($('radar-note') && d.data_limitation) $('radar-note').textContent = d.data_limitation;
      const rows = (d.items || []).slice(0, 12);
      tbl.innerHTML = '<table><thead><tr><th>نماد</th><th>شاخص هیجان</th><th>سطح</th><th>Z حجم</th><th>پیام هیجانی</th><th>توضیح</th></tr></thead><tbody>' +
        rows.map(r =>
          '<tr><td><b>' + featEsc(r.symbol) + '</b></td><td>' + noteFa(r.excitement_risk) + '/۱۰۰</td><td>' +
          esc(r.level) + '</td><td>' + _num(r.volume_z, 2) + '</td><td>' + noteFa(r.hype_messages) +
          '</td><td>' + esc((r.reasons || []).join(' · ')) + '</td></tr>'
        ).join('') + '</tbody></table>';
    } catch (e) {
      tbl.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  async function _loadBookmap() {
    const sym = ($('bookmap-symbol') && $('bookmap-symbol').value) || 'فولاد';
    const box = $('bookmap-box');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال بارگذاری نقشه حرارتی عمق…</p>';
    try {
      const d = await getJSON('/api/radar/bookmap/' + encodeURIComponent(sym));
      if (!d.snapshots) {
        box.innerHTML = '<p class="note">' + esc(d.note) + '</p>';
        return;
      }
      const W = 860, H = 220, pad = 34;
      const levels = d.price_levels || [];
      const minP = levels[0] || 0, maxP = levels[levels.length - 1] || 1;
      const pSpan = Math.max(1, maxP - minP);
      const tMax = Math.max(1, (d.times || []).length - 1);
      const rects = (d.cells || []).map(c => {
        const x = pad + (c.t / tMax) * (W - 2 * pad);
        const y = H - pad - ((c.price - minP) / pSpan) * (H - 2 * pad);
        const col = c.side === 'bid' ? 'rgba(34,197,94,' + Math.max(0.2, c.intensity) + ')' : 'rgba(239,68,68,' + Math.max(0.2, c.intensity) + ')';
        return '<rect x="' + (x - 4).toFixed(1) + '" y="' + (y - 4).toFixed(1) + '" width="8" height="8" fill="' + col + '"></rect>';
      }).join('');
      const pullsHtml = (d.wall_pulls || []).length
        ? '<p class="note">هشدار حذف دیوار: ' + d.wall_pulls.map(w => esc(w.label) + ' در ' + _num(w.price, 0)).join(' · ') + '</p>'
        : '';
      box.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="chart">' + rects + '</svg>' + pullsHtml;
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  /* ---- 7 & 8. Macro & Regime ---- */
  async function _loadRegime() {
    const box = $('regime-box');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال تشخیص فاز بازار و شاخص ریسک سیاسی…</p>';
    try {
      const [reg, pol] = await Promise.all([getJSON('/api/macro/regime'), getJSON('/api/macro/political-risk')]);
      const cur = reg.current || {};
      box.innerHTML = '<div class="dash-kpis">' +
        '<div class="kpi"><span class="kpi-l">فاز فعلی بازار</span><b class="kpi-v">' + esc(cur.label || '—') +
        '</b><span class="note">پهنا: ' + _num(cur.breadth_pct, 1) + '%</span></div>' +
        '<div class="kpi"><span class="kpi-l">شاخص تنش سیاسی</span><b class="kpi-v">' + _num(pol.current_index, 1) +
        ' / ۱۰۰</b><span class="note">' + esc(pol.level || '') + '</span></div>' +
        '</div>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  async function _runMacroSim() {
    const box = $('macro-sim-box');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال اجرای شبیه سازی مونت کارلو…</p>';
    try {
      const d = await postJson('/api/macro/simulate', {
        usd_pct: Number(($('macro-usd') && $('macro-usd').value) || 0),
        gold_pct: Number(($('macro-gold') && $('macro-gold').value) || 0),
        index_pct: Number(($('macro-index') && $('macro-index').value) || 0),
        political_shock: Number(($('macro-pol') && $('macro-pol').value) || 0),
      });
      const rows = (d.symbols || []).slice(0, 12);
      box.innerHTML = '<table><thead><tr><th>نماد</th><th>صنعت</th><th>بتای دلار</th><th>P10 (بدبینانه)</th><th>P50 (میانه)</th><th>P90 (خوش بینانه)</th></tr></thead><tbody>' +
        rows.map(r =>
          '<tr><td><b>' + featEsc(r.symbol) + '</b></td><td>' + esc(r.sector) + '</td><td>' + _num(r.beta_usd, 2) +
          '</td><td>' + _num(r.p10, 1) + '%</td><td><b>' + _num(r.p50, 1) + '%</b></td><td>' + _num(r.p90, 1) + '%</td></tr>'
        ).join('') + '</tbody></table><p class="note">' + esc(d.note || '') + '</p>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  /* ---- 2. Knowledge Graph ---- */
  async function _runGraph() {
    const box = $('graph-result');
    const svg = $('graph-svg');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال محاسبه پخش اثر در گراف…</p>';
    try {
      const d = await postJson('/api/graph/propagate', {
        source_node: ($('graph-seed') && $('graph-seed').value) || null,
        text: ($('graph-text') && $('graph-text').value) || '',
      });
      const imps = d.impacts || [];
      if (svg) {
        const W = 820, H = 260, cx = W / 2, cy = H / 2;
        const ring = imps.slice(1, 11);
        let elems = '<circle cx="' + cx + '" cy="' + cy + '" r="28" fill="#38bdf8"></circle>' +
          '<text x="' + cx + '" y="' + (cy + 4) + '" text-anchor="middle" fill="#0b1017" font-size="12" font-weight="bold">' + esc(d.seed) + '</text>';
        ring.forEach((n, idx) => {
          const ang = (idx / Math.max(1, ring.length)) * Math.PI * 2;
          const rad = 75 + (n.hop || 1) * 24;
          const x = cx + Math.cos(ang) * rad * 1.65;
          const y = cy + Math.sin(ang) * rad * 0.72;
          const col = n.direction === 'positive' ? '#22c55e' : '#ef4444';
          elems += '<line x1="' + cx + '" y1="' + cy + '" x2="' + x.toFixed(1) + '" y2="' + y.toFixed(1) + '" stroke="' + col + '" stroke-opacity="0.5"></line>' +
            '<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="20" fill="' + col + '" fill-opacity="0.85"></circle>' +
            '<text x="' + x.toFixed(1) + '" y="' + (y + 4).toFixed(1) + '" text-anchor="middle" fill="#fff" font-size="11">' + esc(n.node) + '</text>';
        });
        svg.innerHTML = elems;
      }
      box.innerHTML = '<table><thead><tr><th>گره / نماد</th><th>مرتبه</th><th>جهت</th><th>شدت</th><th>مسیر اثر</th></tr></thead><tbody>' +
        imps.slice(0, 12).map(x =>
          '<tr><td><b>' + esc(x.node) + '</b></td><td>' + esc(x.order_label) + '</td><td>' +
          (x.direction === 'positive' ? 'مثبت' : 'منفی') + '</td><td>' + _num(x.magnitude, 2) + '</td><td>' +
          esc((x.path || []).join(' → ')) + '</td></tr>'
        ).join('') + '</tbody></table>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  /* ---- 3. Codal Detective & 5a. Debate ---- */
  async function _scanDetective() {
    const box = $('detective-list');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال بررسی کش کدال…</p>';
    try {
      const d = await getJSON('/api/codal/detective');
      const items = (d.items || []).slice(0, 8);
      box.innerHTML = items.length
        ? '<table><thead><tr><th>نماد</th><th>امتیاز ناهنجاری</th><th>سطح</th><th>مورد شاخص</th></tr></thead><tbody>' +
          items.map(it =>
            '<tr><td><b>' + esc(it.symbol) + '</b></td><td>' + noteFa(it.anomaly_score) + '</td><td>' +
            esc(it.severity) + '</td><td>' + esc(it.flags && it.flags[0] ? it.flags[0].label : 'عادی') + '</td></tr>'
          ).join('') + '</tbody></table>'
        : '<p class="note">ناهنجاری فعالی در کش کدال ثبت نشده است.</p>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  async function _analyzeDetectiveText() {
    const box = $('detective-text-result');
    const txt = ($('detective-text') && $('detective-text').value) || '';
    if (!box) return;
    try {
      const d = await postJson('/api/codal/detective/analyze', { text: txt });
      box.innerHTML = '<div class="studio-preview"><b>امتیاز ناهنجاری: ' + noteFa(d.anomaly_score) + '/۱۰۰ (' + esc(d.severity) + ')</b><ul>' +
        (d.flags || []).map(f => '<li>' + esc(f.label) + '</li>').join('') + '</ul></div>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'متن بررسی نشد') + '</p>';
    }
  }

  async function _runDebate() {
    const sym = ($('debate-symbol') && $('debate-symbol').value) || 'فولاد';
    const box = $('debate-box');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال جمع آوری شواهد دو طرف…</p>';
    try {
      const d = await getJSON('/api/debate/' + encodeURIComponent(sym));
      const bull = (d.bull_agent && d.bull_agent.points) || [];
      const bear = (d.bear_agent && d.bear_agent.points) || [];
      box.innerHTML =
        '<div class="dash-grid">' +
          '<div class="studio-preview"><b>' + esc(d.bull_agent.title) + '</b><ul>' +
            bull.map(p => '<li>' + esc(p.claim) + ' <span class="note">(' + esc(p.source) + ')</span></li>').join('') +
          '</ul></div>' +
          '<div class="studio-preview"><b>' + esc(d.bear_agent.title) + '</b><ul>' +
            bear.map(p => '<li>' + esc(p.claim) + ' <span class="note">(' + esc(p.source) + ')</span></li>').join('') +
          '</ul></div>' +
        '</div><p class="note" style="margin-top:8px">' + esc(d.moderator_note) + '</p>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  /* ---- 10. Safe Data Copilot (text + browser speech) ---- */
  let _lastCopilotAnswer = '';
  async function _askCopilot(qOverride) {
    const input = $('copilot-input');
    const q = qOverride || (input && input.value) || '';
    if (qOverride && input) input.value = qOverride;
    const box = $('copilot-answer');
    if (!box || !q.trim()) return;
    box.innerHTML = '<p class="note">در حال جستجو در داده پروژه…</p>';
    try {
      const d = await postJson('/api/copilot/ask', { question: q });
      let tbl = '';
      if (d.rows && d.rows.length) {
        tbl = '<table style="margin-top:8px"><thead><tr>' +
          (d.columns || []).map(c => '<th>' + esc(c) + '</th>').join('') +
          '</tr></thead><tbody>' +
          d.rows.map(r => '<tr>' + r.map(v => '<td>' + esc(String(v == null ? '—' : v)) + '</td>').join('') + '</tr>').join('') +
          '</tbody></table>';
      }
      box.innerHTML = '<div class="studio-preview"><p>' + esc(d.answer) + '</p>' + tbl +
        '<p class="note">منبع: ' + esc((d.sources || []).join(' · ')) + '</p></div>';
      _lastCopilotAnswer = String(d.answer || '');
      const sb = $('copilot-speak-btn');
      if (sb) sb.disabled = !_lastCopilotAnswer.trim();
      const auto = $('copilot-autospeak');
      if (auto && auto.checked && _lastCopilotAnswer.trim() && window.tseSpeak) {
        window.tseSpeak(_lastCopilotAnswer);
      }
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا') + '</p>';
    }
  }

  function _initVoice() {
    const btn = $('copilot-mic-btn');
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!btn || !SR) return;
    btn.hidden = false;
    btn.addEventListener('click', () => {
      const rec = new SR();
      rec.lang = 'fa-IR';
      rec.interimResults = false;
      btn.textContent = 'در حال شنیدن…';
      rec.onresult = ev => {
        const txt = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : '';
        if (txt && $('copilot-input')) { $('copilot-input').value = txt; _askCopilot(txt); }
      };
      rec.onend = () => { btn.textContent = 'گفتار'; };
      rec.onerror = () => { btn.textContent = 'گفتار'; };
      rec.start();
    });
  }

  /* ---- Wire listeners ---- */

  on('radar-run-btn', 'click', _runRadar);
  on('bookmap-load-btn', 'click', _loadBookmap);
  on('regime-refresh-btn', 'click', _loadRegime);
  on('macro-sim-btn', 'click', _runMacroSim);

  on('graph-run-btn', 'click', _runGraph);
  on('detective-scan-btn', 'click', _scanDetective);
  on('detective-analyze-btn', 'click', _analyzeDetectiveText);
  on('debate-run-btn', 'click', _runDebate);

  on('copilot-ask-btn', 'click', () => _askCopilot());
  on('copilot-speak-btn', 'click', () => {
    if (!window.tseSpeak) return;
    if (window.tseIsSpeaking && window.tseIsSpeaking()) window.tseStop();
    else if (_lastCopilotAnswer) window.tseSpeak(_lastCopilotAnswer);
  });
  if (window.tseSubscribe) window.tseSubscribe(speaking => {
    const b = $('copilot-speak-btn');
    if (b) b.textContent = speaking ? 'توقف صدا' : 'پخش پاسخ';
  });
  document.querySelectorAll('[data-copilot-q]').forEach(b =>
    b.addEventListener('click', () => _askCopilot(b.getAttribute('data-copilot-q'))));

  _initVoice();
  setTimeout(_initLabSelects, 500);
})();
/* ---------------- print everything ---------------- */
const PRINT_VIEWS = ['charts', 'features', 'market', 'filter', 'forecast', 'notify',
                     'notes', 'news', 'calendar', 'breadth'];
let _printRestore = null;
let _printCanvasImgs = [];
let _printBlobUrls = [];

function printDelay(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

async function makePrintCanvasImages() {
  // Capture each canvas while its tab is still visible, then place the image
  // in a flat print-only section. LightweightCharts' internal table layout
  // clips overlays in PDF even when the image is valid.
  let host = document.getElementById('print-charts');
  if (!host) {
    host = document.createElement('section');
    host.id = 'print-charts';
    host.innerHTML = '<h1>نمودار ها</h1>';
    document.body.appendChild(host);
  }
  const jobs = [...document.querySelectorAll('canvas')]
    .filter(cv => cv.dataset.printCaptured !== '1' && cv.width >= 300 && cv.height >= 100)
    .map(cv => new Promise(resolve => {
      try {
        cv.toBlob(blob => {
          if (!blob) return resolve();
          const url = URL.createObjectURL(blob);
          const fig = document.createElement('figure');
          fig.className = 'print-chart-fig';
          const img = document.createElement('img');
          img.src = url;
          img.alt = 'نمودار';
          fig.appendChild(img);
          host.appendChild(fig);
          _printCanvasImgs.push(fig);
          _printBlobUrls.push(url);
          cv.dataset.printCaptured = '1';
          resolve();
        }, 'image/png');
      } catch (e) { resolve(); }
    }));
  await Promise.all(jobs);
}

function restoreAfterPrint() {
  const state = _printRestore;
  if (!state) return;
  _printRestore = null;
  document.body.classList.remove('printing-all');
  _printCanvasImgs.forEach(fig => fig.remove());
  _printCanvasImgs = [];
  document.getElementById('print-charts')?.remove();
  _printBlobUrls.forEach(url => URL.revokeObjectURL(url));
  _printBlobUrls = [];
  document.querySelectorAll('canvas[data-print-captured]').forEach(cv => {
    delete cv.dataset.printCaptured;
  });
  state.details.forEach(x => { x.node.open = x.open; });
  const btn = $('print-btn');
  if (btn) btn.textContent = 'چاپ / PDF';
  openView(state.view);
}

async function printAll() {
  if (_printRestore) return;
  const btn = $('print-btn');
  const original = S.view || 'charts';
  const details = [...document.querySelectorAll('details')].map(node => ({
    node, open: node.open }));
  _printRestore = { view: original, details };
  if (btn) btn.textContent = 'آمادهسازی چاپ…';
  try {
    // Every tab is lazy-loaded. Visit them so the PDF contains data, not empty
    // placeholders from sections the user never opened in this session.
    for (const view of PRINT_VIEWS) {
      openView(view);
      await printDelay(220);
      await makePrintCanvasImages();
    }
    details.forEach(x => { x.node.open = true; });
    await makePrintCanvasImages();
    document.body.classList.add('printing-all');
    await printDelay(250);
    window.addEventListener('afterprint', restoreAfterPrint, { once: true });
    window.print();
    // Some WebViews never emit afterprint when print() is stubbed or cancelled.
    setTimeout(restoreAfterPrint, 5000);
  } catch (e) {
    restoreAfterPrint();
    throw e;
  }
}

/* ---------------- user notes ---------------- */
const NOTES = { scopes: {}, items: [], editing: null, targets: {} };

function noteEsc(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function noteFa(v) {
  return String(v == null ? '—' : v).replace(/\d/g, x => '۰۱۲۳۴۵۶۷۸۹'[x]);
}

function noteQuery() {
  const p = new URLSearchParams();
  const q = ($('note-search') || {}).value || '';
  const scope = ($('note-filter-scope') || {}).value || '';
  const tag = ($('note-filter-tag') || {}).value || '';
  const target = ($('note-filter-target') || {}).value || '';
  if (q.trim()) p.set('q', q.trim());
  if (scope) p.set('scope', scope);
  if (tag) p.set('tag', tag);
  if (target.trim()) p.set('target', target.trim());
  return p.toString();
}

async function notesLoadTargets(scope) {
  const dl = $('note-targets');
  if (!dl) return;
  if (NOTES.targets[scope]) {
    dl.innerHTML = NOTES.targets[scope].map(t =>
      '<option value="' + noteEsc(t.value) + '" label="' + noteEsc(t.label) + '"></option>').join('');
    return;
  }
  let list = [];
  try {
    if (scope === 'symbol') {
      const d = await getJSON('/api/config');
      const syms = (d.universes && d.universes.stored) ||
                   (d.universes && d.universes.live) || [];
      list = syms.map(s => ({ value: s, label: s }));
    } else if (scope === 'news') {
      const d = await getJSON('/api/state');
      list = ((d.events || []).slice(-120)).map(e => ({
        value: e.message_id || e.title || '',
        label: sentenceCut(e.text || e.title || '', 70)
      })).filter(x => x.value);
    }
  } catch (e) { list = []; }
  NOTES.targets[scope] = list;
  dl.innerHTML = list.map(t =>
    '<option value="' + noteEsc(t.value) + '" label="' + noteEsc(t.label) + '"></option>').join('');
}

function notesRenderSummary(s) {
  const box = $('notes-summary');
  if (!box) return;
  const by = (s && s.by_scope) || {};
  const rows = [
    ['کل یادداشت ها', s ? noteFa(s.total) : '—'],
    ['سنجاق شده', s ? noteFa(s.pinned) : '—'],
    ['نماد', noteFa(by.symbol || 0)],
    ['خبر', noteFa(by.news || 0)],
    ['تصمیم', noteFa(by.decision || 0)],
    ['عمومی', noteFa(by.general || 0)],
  ];
  box.innerHTML = '<table class="kv"><tbody>' + rows.map(r =>
    '<tr><th>' + noteEsc(r[0]) + '</th><td>' + noteEsc(r[1]) + '</td></tr>').join('') +
    '</tbody></table>' + ((s && s.top_tags || []).length
      ? '<p class="note">برچسب ها: ' + s.top_tags.map(t =>
          noteEsc(t[0]) + ' (' + noteFa(t[1]) + ')').join(' · ') + '</p>' : '');
  const chip = $('notes-chip');
  if (chip) chip.textContent = s ? noteFa(s.total) + ' یادداشت' : '—';
  const counts = $('notes-counts');
  if (counts && s) counts.textContent = noteFa(s.pinned) + ' سنجاق شده';
  const nt = $('notes-notice-text');
  if (nt && s && s.notice) nt.textContent = s.notice;
  const fscope = $('note-filter-scope');
  if (fscope && NOTES.scopes && !fscope.options.length) {
    fscope.innerHTML = '<option value="">همه</option>' + Object.entries(NOTES.scopes)
      .map(([k, v]) => '<option value="' + noteEsc(k) + '">' + noteEsc(v) + '</option>').join('');
  }
  const ftag = $('note-filter-tag');
  if (ftag) {
    const tags = ((s && s.top_tags) || []).map(t => t[0]);
    ftag.innerHTML = '<option value="">همه</option>' + tags.map(t =>
      '<option value="' + noteEsc(t) + '">' + noteEsc(t) + '</option>').join('');
  }
}

function notesRenderItems(items) {
  const box = $('notes-list');
  if (!box) return;
  const list = items || [];
  const cnt = $('notes-list-count');
  if (cnt) cnt.textContent = noteFa(list.length) + ' مورد';
  if (!list.length) {
    box.innerHTML = '<p class="note">یادداشتی با این فیلتر ها نیست. اولین مشاهدهات را بنویس.</p>';
    return;
  }
  box.innerHTML = '<div class="note-list">' + list.map(n =>
    '<article class="note-card' + (n.pinned ? ' pinned' : '') + '">' +
    '<h3>' + noteEsc(n.title) + (n.pinned ? ' 📌' : '') + '</h3>' +
    '<div class="meta">' + noteEsc((NOTES.scopes[n.scope] || n.scope)) +
      (n.target_label || n.target ? ' · ' + noteEsc(n.target_label || n.target) : '') +
      ' · ' + noteEsc(String(n.updated_at || '').slice(0, 16)) + '</div>' +
    '<div class="text">' + noteEsc(n.body) + '</div>' +
    ((n.tags || []).length ? '<div class="tags">' + n.tags.map(t =>
      '<span class="tag">' + noteEsc(t) + '</span>').join('') + '</div>' : '') +
    '<div class="note-actions">' +
      '<button class="btn btn-sm" data-note-edit="' + noteEsc(n.id) + '">ویرایش</button>' +
      '<button class="btn btn-sm" data-note-pin="' + noteEsc(n.id) + '">' +
        (n.pinned ? 'برداشتن سنجاق' : 'سنجاق') + '</button>' +
      '<button class="btn btn-sm" data-note-del="' + noteEsc(n.id) + '">حذف</button>' +
    '</div></article>').join('') + '</div>';
}

async function notesLoad() {
  try {
    const d = await getJSON('/api/notes?' + noteQuery());
    NOTES.items = d.items || [];
    NOTES.scopes = d.scopes || {};
    notesRenderSummary(d.summary);
    notesRenderItems(NOTES.items);
    const deg = $('notes-degraded');
    if (deg) deg.textContent = d.degraded ? 'فایل یادداشت خوانده نشد.' : '';
  } catch (e) {
    const box = $('notes-list');
    if (box) box.innerHTML = '<p class="note">یادداشت ها خوانده نشدند.</p>';
  }
}

async function loadNotesView() {
  await notesLoad();
  const sc = $('note-scope');
  if (sc) await notesLoadTargets(sc.value || 'general');
}

function noteClearForm() {
  NOTES.editing = null;
  ['note-target', 'note-target-label', 'note-title', 'note-body', 'note-tags']
    .forEach(id => { const el = $(id); if (el) el.value = ''; });
  const pin = $('note-pinned'); if (pin) pin.checked = false;
  const msg = $('note-form-msg'); if (msg) msg.textContent = '';
  const btn = $('note-save'); if (btn) btn.textContent = 'ذخیره';
}

async function notesSave() {
  const msg = $('note-form-msg');
  const payload = {
    scope: ($('note-scope') || {}).value || 'general',
    target: ($('note-target') || {}).value || '',
    target_label: ($('note-target-label') || {}).value || '',
    title: ($('note-title') || {}).value || '',
    body: ($('note-body') || {}).value || '',
    tags: ($('note-tags') || {}).value || '',
    pinned: !!($('note-pinned') || {}).checked,
  };
  if (NOTES.editing) payload.id = NOTES.editing;
  try {
    const editing = NOTES.editing;
    const res = await fetch(editing ? '/api/notes/' + encodeURIComponent(editing) : '/api/notes', {
      method: editing ? 'PATCH' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'خطا در ذخیره');
    /* the form reset clears the message too, so write it afterwards */
    noteClearForm();
    if (msg) msg.textContent = editing ? 'یادداشت به روز شد.' : 'یادداشت ذخیره شد.';
    await notesLoad();
  } catch (e) {
    if (msg) msg.textContent = e.message;
  }
}

async function notesEdit(id) {
  const n = NOTES.items.find(x => x.id === id);
  if (!n) return;
  NOTES.editing = id;
  if ($('note-scope')) $('note-scope').value = n.scope;
  if ($('note-target')) $('note-target').value = n.target || '';
  if ($('note-target-label')) $('note-target-label').value = n.target_label || '';
  if ($('note-title')) $('note-title').value = n.title || '';
  if ($('note-body')) $('note-body').value = n.body || '';
  if ($('note-tags')) $('note-tags').value = (n.tags || []).join(', ');
  if ($('note-pinned')) $('note-pinned').checked = !!n.pinned;
  if ($('note-save')) $('note-save').textContent = 'بهروزرسانی';
  await notesLoadTargets(n.scope || 'general');
  const msg = $('note-form-msg'); if (msg) msg.textContent = 'در حال ویرایش: ' + n.title;
}

async function notesTogglePin(id) {
  const n = NOTES.items.find(x => x.id === id);
  if (!n) return;
  try {
    const res = await fetch('/api/notes/' + encodeURIComponent(id), {
      method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pinned: !n.pinned }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || 'خطا');
    await notesLoad();
  } catch (e) {
    const msg = $('note-form-msg'); if (msg) msg.textContent = e.message;
  }
}

async function notesDelete(id) {
  try {
    const res = await fetch('/api/notes/' + encodeURIComponent(id), { method: 'DELETE' });
    if (!res.ok) throw new Error((await res.json()).detail || 'خطا');
    if (NOTES.editing === id) noteClearForm();
    await notesLoad();
  } catch (e) {
    const msg = $('note-form-msg'); if (msg) msg.textContent = e.message;
  }
}

function notesExport() { location.href = '/api/notes/export'; }

function notesOpenFor(scope, target, label) {
  openView('notes');
  if ($('note-scope')) $('note-scope').value = scope || 'general';
  if ($('note-target')) $('note-target').value = target || '';
  if ($('note-target-label')) $('note-target-label').value = label || target || '';
  notesLoadTargets(scope || 'general');
  const msg = $('note-form-msg');
  if (msg) msg.textContent = 'هدف یادداشت تنظیم شد.';
  const body = $('note-body'); if (body) body.focus();
}

function notesWire() {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
  on('note-save', 'click', notesSave);
  on('note-clear', 'click', noteClearForm);
  on('note-export', 'click', notesExport);
  on('note-scope', 'change', e => notesLoadTargets(e.target.value));
  on('note-search', 'input', notesLoad);
  on('note-filter-scope', 'change', notesLoad);
  on('note-filter-tag', 'change', notesLoad);
  on('note-filter-target', 'input', notesLoad);
  on('note-symbol', 'click', () => {
    const sym = ($('chart-symbol') || {}).value || '';
    notesOpenFor('symbol', sym, sym);
  });
  on('note-market-symbol', 'click', () => {
    const sym = ($('market-symbol') || {}).value || '';
    notesOpenFor('symbol', sym, sym);
  });
  on('news-modal-note', 'click', () => {
    const key = NEWS_MODAL_KEY || ($('news-modal-title') || {}).textContent || '';
    closeNewsModal();
    notesOpenFor('news', key, ($('news-modal-title') || {}).textContent || key);
  });
  const list = $('notes-list');
  if (list) list.addEventListener('click', e => {
    const b = e.target;
    if (!b || !b.dataset) return;
    if (b.dataset.noteEdit) notesEdit(b.dataset.noteEdit);
    if (b.dataset.notePin) notesTogglePin(b.dataset.notePin);
    if (b.dataset.noteDel) notesDelete(b.dataset.noteDel);
  });
}
notesWire();

/* ---------------- market calendar ---------------- */
const CAL = { year: null, month: null, loaded: false };

function calEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* A day cell is coloured by *why* it is what it is, not by a single flag, so a
   predicted session and a confirmed one never look the same. */
function calCellClass(cell) {
  if (cell.empty) return 'cal-day empty';
  if (cell.is_session) return cell.certain ? 'cal-day session' : 'cal-day future';
  if (cell.reason === 'weekend') return 'cal-day weekend';
  if (cell.reason === 'holiday') return 'cal-day holiday';
  if (cell.reason === 'no_data') return 'cal-day gap';
  if (cell.reason === 'observed_closed') return 'cal-day holiday';
  return 'cal-day';
}

function calCellTitle(cell) {
  if (cell.empty) return '';
  const bits = [cell.date_fa, cell.weekday_fa, cell.reason_fa];
  if (cell.holiday) bits.push(cell.holiday);
  if (cell.note) bits.push(cell.note);
  return bits.join(' · ');
}

function calRenderToday(d) {
  const box = $('cal-today');
  const chip = $('cal-chip');
  if (!box) return;
  const labels = { open: 'بازار باز', pre_open: 'پیش از شروع', closed: 'بازار بسته' };
  const tone = { open: 'open', pre_open: 'neu', closed: 'closed' };
  if (chip) {
    chip.textContent = labels[d.state] || d.state;
    chip.className = 'view-chip ' + (tone[d.state] || 'neu');
  }
  const rows = [
    ['امروز', calDisplayDate(d.today_fa) + ' · ' + calText(d.weekday_fa)],
    ['وضعیت', (labels[d.state] || d.state) + (d.is_session && !d.certain ? ' (پیش بینی)' : '')],
    ['دلیل', calText(d.reason_fa) + (d.holiday ? ' — ' + calText(d.holiday) : '')],
    ['ساعت جلسه', calText(d.session_window)],
  ];
  if (d.next_session) {
    rows.push(['جلسهٔ بعدی',
      calDisplayDate(d.next_session.date_fa) + ' · ' + calText(d.next_session.weekday_fa) +
      ' (' + d.next_session.in_days + ' روز)']);
  }
  let html = '<div class="cal-facts">' + rows.map(([k, v]) =>
    '<div class="cal-fact"><span class="k">' + calEsc(k) + '</span>' +
    '<span class="v">' + calEsc(v) + '</span></div>').join('') + '</div>';
  if (d.is_session && !d.certain) {
    html += '<p class="note">این روز از تقویم پیش بینی شده؛ دادهٔ بازار هنوز آن را تأیید نکرده.</p>';
  }
  if (d.note) html += '<p class="note">' + calEsc(d.note) + '</p>';
  box.innerHTML = html;
  const cov = $('cal-coverage');
  if (cov && d.coverage) {
    cov.textContent = d.coverage.first
      ? 'دادهٔ ثبت شده: ' + calEsc(d.coverage.last)
      : 'دادهٔ ثبت شده در دسترس نیست';
  }
}

function calRenderMonth(d) {
  const box = $('cal-month');
  if (!box) return;
  CAL.year = d.jalali.year;
  CAL.month = d.jalali.month;
  const head = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج']
    .map(x => '<div class="cal-dow">' + x + '</div>').join('');
  const cells = d.weeks.map(w => w.map(cell => {
    if (cell.empty) return '<div class="cal-day empty"></div>';
    return '<div class="' + calCellClass(cell) + '" title="' + calEsc(calCellTitle(cell)) + '">' +
      '<span class="n">' + calEsc(String(cell.day).replace(/\d/g, x => '۰۱۲۳۴۵۶۷۸۹'[x])) + '</span>' +
      (cell.holiday ? '<span class="dot"></span>' : '') +
      '</div>';
  }).join('')).join('');
  const title = calMonthTitle(d);
  const sessions = LANG === 'en'
    ? calFa(d.counts.sessions) + ' sessions'
    : calFa(d.counts.sessions) + ' روز معاملاتی';
  box.innerHTML = '<div class="cal-grid">' + head + cells + '</div>' +
    '<p class="note">' + calEsc(title) + ' — ' + calEsc(sessions) + '</p>';
  const nav = $('cal-month-nav');
  if (nav) nav.textContent = title;
}

const calFa = v => LANG === 'en' ? String(v)
  : String(v).replace(/\d/g, x => '۰۱۲۳۴۵۶۷۸۹'[x]);
const calText = v => LANG === 'en'
  ? String(v ?? '').replace(/[۰-۹]/g, d => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
  : String(v ?? '');
const JALALI_MONTHS_EN = ['Farvardin','Ordibehesht','Khordad','Tir','Mordad',
  'Shahrivar','Mehr','Aban','Azar','Dey','Bahman','Esfand'];
const FA_MONTHS = ['فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور',
  'مهر','آبان','آذر','دی','بهمن','اسفند'];
const calDisplayDate = v => {
  let out = calText(v);
  if (LANG === 'en') FA_MONTHS.forEach((m, i) => {
    out = out.split(m).join(JALALI_MONTHS_EN[i]);
  });
  return out;
};
const calMonthTitle = d => LANG === 'en'
  ? JALALI_MONTHS_EN[(d.jalali.month || 1) - 1] + ' ' + calFa(d.jalali.year)
  : calText(d.title_fa);
function calDaysAway(iso) {
  const a = new Date(String(iso || '').slice(0, 10) + 'T00:00:00');
  const b = new Date(); b.setHours(0, 0, 0, 0);
  return Number.isNaN(a.getTime()) ? null : Math.round((a - b) / 86400000);
}

/* A horizon in sessions is what the calendar plans, but the thing a
   user plans around is calendar days: "my 10-session window ends on 5 Dey".
   This answers that directly instead of making them count squares. */
function calRenderPlan(plan, horizon) {
  const box = $('cal-plan');
  if (!box) return;
  if (!plan || !plan.ok) {
    box.innerHTML = '<p class="note">' + calEsc((plan && plan.notice) || 'برنامه ریزی در دسترس نیست.') + '</p>';
    return;
  }
  const rows = [
    [plan.starts_today ? 'شروع (امروز)' : 'شروع', calDisplayDate(plan.start_fa) + ' · ' + calText(plan.start_weekday_fa)],
    ['پایان پس از ' + calFa(horizon) + ' جلسه', calDisplayDate(plan.end_fa) + ' · ' + calText(plan.end_weekday_fa)],
    ['مدت واقعی', calFa(plan.calendar_days) + ' روز تقویمی'],
  ];
  let html = '<div class="cal-facts">' + rows.map(([k, v]) =>
    '<div class="cal-fact"><span class="k">' + calEsc(k) + '</span>' +
    '<span class="v">' + calEsc(v) + '</span></div>').join('') + '</div>';
  if (plan.holidays && plan.holidays.length) {
    html += '<p class="note">تعطیلات داخل این بازه: ' +
      plan.holidays.map(h => calEsc(calText(h.date_fa)) + ' (' + calEsc(h.name) + ')').join(' · ') +
      '</p>';
  } else {
    html += '<p class="note">هیچ تعطیل رسمی ای داخل این بازه نیست.</p>';
  }
  box.innerHTML = html;
}

function calRenderUpcoming(d) {
  const box = $('cal-upcoming');
  if (!box) return;
  const items = (d && d.items) || [];
  if (!items.length) {
    box.innerHTML = '<p class="note">تعطیل رسمی نزدیکی نیست.</p>';
    return;
  }
  box.innerHTML = '<table class="cal-table"><thead><tr>' +
    '<th>تاریخ</th><th>مناسبت</th><th>فاصله</th></tr></thead><tbody>' +
    items.map(h => {
      const kind = h.kind === 'lunar' ? 'قمری' : 'خورشیدی';
      const away = h.in_days == null ? '—'
        : (LANG === 'en' ? calFa(h.in_days) + (h.in_days === 1 ? ' day' : ' days')
                         : 'در ' + calFa(h.in_days) + ' روز');
      return '<tr><td>' + calEsc(calDisplayDate(h.date_fa)) + '<br><span class="note">' +
        calEsc(calText(h.weekday_fa)) + '</span></td><td>' + calEsc(h.name) +
        '<br><span class="note">' + kind + '</span></td><td>' +
        calEsc(away) + '</td></tr>';
    }).join('') + '</tbody></table>';
}

async function calLoadMonth(year, month) {
  const box = $('cal-month');
  const params = (year && month) ? '?year=' + year + '&month=' + month : '';
  try {
    const d = await getJSON('/api/calendar/month' + params);
    calRenderMonth(d);
  } catch (e) {
    if (box) box.innerHTML = '<p class="note">تقویم ماه خوانده نشد.</p>';
  }
}

function calShiftMonth(delta) {
  if (!CAL.year || !CAL.month) return;
  let y = CAL.year, m = CAL.month + delta;
  if (m < 1) { m = 12; y -= 1; }
  if (m > 12) { m = 1; y += 1; }
  if (y < 1390 || y > 1420) return;
  calLoadMonth(y, m);
}

function calRenderSessions(d) {
  const box = $('cal-sessions');
  if (!box) return;
  const items = (d && d.sessions) || [];
  if (!items.length) {
    box.innerHTML = '<p class="note">جلسهٔ آینده پیدا نشد.</p>';
    return;
  }
  box.innerHTML = '<table class="cal-table"><thead><tr>' +
    '<th>تاریخ</th><th>روز هفته</th><th>فاصله</th></tr></thead><tbody>' +
    items.map(s => {
      const n = calDaysAway(s.date);
      const away = n === null ? '—'
        : (LANG === 'en' ? calFa(n) + (n === 1 ? ' day' : ' days') : 'در ' + calFa(n) + ' روز');
      return '<tr><td>' + calEsc(calDisplayDate(s.date_fa)) + '</td><td>' +
        calEsc(calText(s.weekday_fa)) + '</td><td>' + calEsc(away) + '</td></tr>';
    }).join('') + '</tbody></table>';
}

async function calLoadSessions() {
  const sel = $('cal-session-count');
  const count = parseInt((sel && sel.value) || '10', 10);
  try {
    calRenderSessions(await getJSON('/api/calendar/sessions?count=' + count));
  } catch (e) {
    const box = $('cal-sessions');
    if (box) box.innerHTML = '<p class="note">جلسات آینده خوانده نشد.</p>';
  }
}

async function calLoadUpcoming() {
  const days = parseInt(($('cal-up-days') || {}).value || '120', 10);
  const limit = parseInt(($('cal-up-limit') || {}).value || '6', 10);
  try {
    calRenderUpcoming(await getJSON(
      '/api/calendar/upcoming?days=' + days + '&limit=' + limit));
  } catch (e) {
    const box = $('cal-upcoming');
    if (box) box.innerHTML = '<p class="note">تعطیلات پیش رو خوانده نشد.</p>';
  }
}

/* The horizon planner. Kept separate from the month grid because it is the one
   calendar feature that answers a question about *your* position. */
async function calLoadPlan() {
  const sel = $('cal-horizon');
  const horizon = parseInt((sel && sel.value) || '10', 10);
  try {
    const plan = await getJSON('/api/calendar/plan?horizon=' + horizon);
    calRenderPlan(plan, horizon);
  } catch (e) {
    const box = $('cal-plan');
    if (box) box.innerHTML = '<p class="note">برنامه ریزی خوانده نشد.</p>';
  }
}

async function loadCalendarView() {
  try {
    const today = await getJSON('/api/calendar/today');
    calRenderToday(today);
  } catch (e) {
    const box = $('cal-today');
    if (box) box.innerHTML = '<p class="note">وضعیت امروز خوانده نشد.</p>';
  }
  await calLoadMonth();
  await calLoadUpcoming();
  await calLoadSessions();
  await calLoadPlan();
  CAL.loaded = true;
}

/* ---------------- market breadth ----------------
   Two questions, deliberately kept apart:
     * breadth  -- how many names moved up versus down today (a cross-section)
     * composite -- an equal-weight index of the same names (a time series)
   Neither is the official index. The API says so in `notice`, and the header
   chip repeats it, because "market is up 2%" without its constituency is the
   kind of number that flatters itself.                                 */
const bFa = v => (typeof calFa === 'function' ? calFa(v) : String(v));
const bNum = v => (v === null || v === undefined) ? '—' : bFa(v);

function bPct(v, digits) {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  const s = Math.abs(n).toFixed(digits === undefined ? 2 : digits) + '٪';
  return (n > 0 ? '+' : n < 0 ? '−' : '') + bFa(s);
}

function bStatCard(label, value, sub, cls) {
  return '<div class="stat-card ' + (cls || '') + '">' +
    '<span class="stat-label">' + esc(label) + '</span>' +
    '<span class="stat-value">' + value + '</span>' +
    (sub ? '<span class="stat-sub">' + esc(sub) + '</span>' : '') +
    '</div>';
}

function bRenderLatest(d) {
  const box = $('breadth-stats');
  if (!box) return;
  const t = d.today || {};
  const chip = $('breadth-chip');
  if (chip) {
    chip.textContent = t.partial
      ? (LANG === 'en' ? 'thin session' : 'داده ناقص')
      : (LANG === 'en' ? 'full cross-section' : 'مقطع کامل');
  }
  const note = $('breadth-notice');
  if (note) {
    note.textContent = LANG === 'en'
      ? 'Breadth is computed over the ' + t.n_used + ' of ' + t.n_total +
        ' symbols that have a usable bar; it is not the official index.'
      : 'پهنا روی ' + bFa(t.n_used) + ' نماد از ' + bFa(t.n_total) +
        ' نماد محاسبه شده که داده دارند؛ شاخص کل نیست.';
  }
  const total = (t.advancing || 0) + (t.declining || 0) + (t.unchanged || 0);
  box.innerHTML =
    bStatCard(LANG === 'en' ? 'Advancing' : 'مثبت',
              bNum(t.advancing), LANG === 'en' ? 'of ' + total : 'از ' + bFa(total), 'stat-up') +
    bStatCard(LANG === 'en' ? 'Declining' : 'منفی',
              bNum(t.declining), LANG === 'en' ? 'of ' + total : 'از ' + bFa(total), 'stat-down') +
    bStatCard(LANG === 'en' ? 'Advance ratio' : 'نسبت صعود',
              t.advance_ratio === null || t.advance_ratio === undefined ? '—'
                : bFa((t.advance_ratio * 100).toFixed(0)) + '٪',
              LANG === 'en' ? 'of names that moved' : 'از نماد هایی که حرکت کردند') +
    bStatCard(LANG === 'en' ? 'Median move' : 'میانهٔ حرکت',
              bPct(t.median_move_pct), LANG === 'en' ? 'not the mean' : 'نه میانگین') +
    bStatCard(LANG === 'en' ? 'At the band' : 'در سقف/کف',
              bFa(t.limit_up || 0) + ' / ' + bFa(t.limit_down || 0),
              LANG === 'en' ? 'up / down' : 'سقف / کف');
}

function bRenderBars(items) {
  const box = $('breadth-bars');
  if (!box) return;
  if (!items || !items.length) {
    box.innerHTML = '<p class="note">داده ای برای نمایش نیست.</p>';
    return;
  }
  const max = 1;
  box.innerHTML = items.map(r => {
    const ratio = r.advance_ratio;
    const h = ratio === null ? 4 : Math.max(4, Math.round(ratio * 100));
    const cls = 'breadth-bar' + (r.partial ? ' is-thin' : '');
    const tip = r.date + ' · ' + (ratio === null ? '—'
      : bFa((ratio * 100).toFixed(0)) + '٪') +
      ' · ' + bFa(r.advancing) + '/' + bFa(r.declining);
    return '<div class="' + cls + '" style="height:' + h + '%" title="' +
      esc(tip) + '"></div>';
  }).join('');
  void max;
}

function bRenderComposite(d) {
  const box = $('composite-chart');
  if (!box) return;
  const pts = (d.points || []).filter(p => p.level !== null);
  if (pts.length < 2) {
    box.innerHTML = '<p class="note">دادهٔ کافی برای رسم نیست.</p>';
    return;
  }
  const w = 480, h = 150, pad = 4;
  const levels = pts.map(p => p.level);
  const lo = Math.min.apply(null, levels);
  const hi = Math.max.apply(null, levels);
  const span = (hi - lo) || 1;
  const x = i => pad + (i / (pts.length - 1)) * (w - pad * 2);
  const y = v => h - pad - ((v - lo) / span) * (h - pad * 2);
  const line = pts.map((p, i) => (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' +
    y(p.level).toFixed(1)).join(' ');
  const area = line + ' L' + x(pts.length - 1).toFixed(1) + ' ' + (h - pad) +
    ' L' + x(0).toFixed(1) + ' ' + (h - pad) + ' Z';
  const up = d.period_return_pct === null || d.period_return_pct >= 0;
  const stroke = up ? 'var(--up, #17a673)' : 'var(--down, #d64545)';
  box.innerHTML =
    '<svg class="composite-line" viewBox="0 0 ' + w + ' ' + h +
    '" preserveAspectRatio="none" role="img" aria-label="' +
    esc(LANG === 'en' ? 'equal-weight index of our coverage' : 'شاخص هم وزن پوشش ما') +
    '">' +
    '<path d="' + area + '" fill="' + stroke + '" opacity=".12"></path>' +
    '<path d="' + line + '" fill="none" stroke="' + stroke +
    '" stroke-width="1.8"></path>' +
    '</svg>' +
    '<div class="composite-legend"><span>' + esc(pts[0].date) + '</span>' +
    '<span>' + bPct(d.period_return_pct) + '</span>' +
    '<span>' + esc(pts[pts.length - 1].date) + '</span></div>' +
    '<p class="note">' + esc(LANG === 'en'
      ? 'Equal-weight, chain-linked from ' + d.base_value +
        '. Not the official index.'
      : 'هم وزن، زنجیره ای از ' + bFa(d.base_value) +
        '. شاخص کل نیست.') + '</p>';
}

async function loadBreadthView() {
  const stats = $('breadth-stats');
  try {
    const latest = await getJSON('/api/market/breadth/latest');
    if (latest.ok === false) throw new Error(latest.error || 'no data');
    bRenderLatest(latest);
  } catch (e) {
    if (stats) stats.innerHTML = '<p class="note">پهنای بازار خوانده نشد.</p>';
  }
  try {
    const series = await getJSON('/api/market/breadth?sessions=60');
    bRenderBars(series.items || []);
  } catch (e) {
    const box = $('breadth-bars');
    if (box) box.innerHTML = '<p class="note">سری پهنای بازار خوانده نشد.</p>';
  }
  try {
    bRenderComposite(await getJSON('/api/market/composite?sessions=250'));
  } catch (e) {
    const box = $('composite-chart');
    if (box) box.innerHTML = '<p class="note">شاخص هم وزن خوانده نشد.</p>';
  }
}
/* ======================================================================
   Stock filter view — explicit conditions over stored quotes and bars.
   Paper only. No composite score, no ranking, no buy or sell advice.
   ====================================================================== */

const FILTER = { sectors: [], loaded: false, sortTouched: false };

function _filterPct(v) {
  const n = Number(v);
  return Number.isFinite(n) ? (n > 0 ? '+' : '') + n.toFixed(2) + '٪' : '—';
}

function _filterNum(v) {
  const n = Number(v);
  return Number.isFinite(n) ? fmt(n) : '—';
}

function filterParams() {
  const p = new URLSearchParams();
  const sector = $('filter-sector') ? $('filter-sector').value : '';
  if (sector) p.set('sector', sector);
  p.set('window', ($('filter-window') && $('filter-window').value) || '1d');
  p.set('direction', ($('filter-direction') && $('filter-direction').value) || 'above');
  const growth = $('filter-growth') ? String($('filter-growth').value).trim() : '';
  if (growth) p.set('growth_pct', growth);
  const pmin = $('filter-price-min') ? String($('filter-price-min').value).trim() : '';
  const pmax = $('filter-price-max') ? String($('filter-price-max').value).trim() : '';
  if (pmin) p.set('price_min', pmin);
  if (pmax) p.set('price_max', pmax);
  if ($('filter-only-watchlist') && $('filter-only-watchlist').checked) {
    p.set('watchlist', ($('watchlist') && $('watchlist').value.trim()) || '');
  }
  if ($('filter-hide-halted') && $('filter-hide-halted').checked) p.set('exclude_halted', 'true');
  p.set('sort', ($('filter-sort') && $('filter-sort').value) || 'change_pct');
  p.set('descending', $('filter-desc') && $('filter-desc').checked ? 'true' : 'false');
  return p;
}

function filterRender(d) {
  const items = d.items || [];
  const counts = d.counts || {};
  $('filter-notice-text').textContent = d.notice || '';
  $('filter-count').textContent = counts.matched != null
    ? counts.matched + ' از ' + counts.universe + ' نماد' : '';
  const notes = [];
  if (counts.excluded_no_growth) notes.push(counts.excluded_no_growth + ' بدون رشد ثبت شده');
  if (counts.excluded_halted) notes.push(counts.excluded_halted + ' متوقف');
  if (counts.no_quote) notes.push(counts.no_quote + ' بدون نقل قول');
  $('filter-msg').textContent = notes.length ? 'کنار گذاشته شده: ' + notes.join(' · ') : '';

  if (!items.length) {
    $('filter-result').innerHTML = '<div class="empty">هیچ نمادی با این شرط ها یافت نشد. حد رشد یا محدودهٔ قیمت را شل تر کنید.</div>';
    return;
  }
  const head = '<div class="filter-head"><span>نماد</span><span>صنعت</span><span>قیمت</span>' +
    '<span>رشد امروز</span><span>رشد ۵ جلسه</span><span>رشد ۲۰ جلسه</span>' +
    '<span>ارزش معاملات</span></div>';
  const body = items.map(x => {
    const badges = [];
    if (x.halted) badges.push('متوقف');
    if (x.data_stale) badges.push('داده کهنه');
    return '<div class="filter-row" data-symbol="' + esc(x.symbol) + '" role="button" tabindex="0">' +
      '<span class="filter-sym">' + esc(x.symbol) + '</span>' +
      '<span class="filter-sec" title="' + esc(x.sector || '') + '">' + esc(x.sector || '—') + '</span>' +
      '<span>' + _filterNum(x.price) + '</span>' +
      '<span class="' + cls(x.change_pct == null ? null : x.change_pct / 100) + '">' + _filterPct(x.change_pct) + '</span>' +
      '<span class="' + cls(x.ret_5 == null ? null : x.ret_5 / 100) + '">' + _filterPct(x.ret_5) + '</span>' +
      '<span class="' + cls(x.ret_20 == null ? null : x.ret_20 / 100) + '">' + _filterPct(x.ret_20) + '</span>' +
      '<span>' + _filterNum(x.value == null ? null : x.value / 1e9) + ' میلیارد</span>' +
      '</div>';
  }).join('');
  const tags = badgesOf(items);
  $('filter-result').innerHTML = head + body + tags;
}

function badgesOf(items) {
  const flagged = items.filter(x => x.halted || x.data_stale).length;
  if (!flagged) return '';
  return '<div class="filter-tags">' + flagged + ' نماد با نشان هشدار نمایش داده شده است؛ ' +
    'برای حذف نماد های متوقف از «گزینه های بیشتر» استفاده کنید.</div>';
}

async function filterLoad() {
  const msg = $('filter-msg');
  if (msg) msg.textContent = 'در حال فیلتر کردن…';
  try {
    const d = await get('/api/filter?' + filterParams().toString());
    if (!FILTER.loaded && Array.isArray(d.sectors)) {
      const sel = $('filter-sector');
      if (sel) {
        sel.innerHTML = '<option value="">همه صنعت ها</option>' + d.sectors.map(s =>
          '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
      }
      FILTER.loaded = true;
    }
    filterRender(d);
  } catch (e) {
    if ($('filter-result')) $('filter-result').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    if (msg) msg.textContent = '';
  }
}

function loadFilterView() {
  return filterLoad();
}

if ($('filter-run')) $('filter-run').addEventListener('click', filterLoad);
if ($('filter-clear')) $('filter-clear').addEventListener('click', () => {
  ['filter-sector', 'filter-growth', 'filter-price-min', 'filter-price-max'].forEach(id => {
    if ($(id)) $(id).value = '';
  });
  if ($('filter-window')) $('filter-window').value = '1d';
  if ($('filter-direction')) $('filter-direction').value = 'above';
  if ($('filter-only-watchlist')) $('filter-only-watchlist').checked = false;
  if ($('filter-hide-halted')) $('filter-hide-halted').checked = false;
  FILTER.sortTouched = false;
  if ($('filter-sort')) $('filter-sort').value = 'change_pct';
  if ($('filter-desc')) $('filter-desc').checked = true;
  filterLoad();
});
if ($('filter-more')) $('filter-more').addEventListener('click', () => {
  const box = $('filter-extra');
  if (!box) return;
  const show = box.hidden;
  box.hidden = !show;
  $('filter-more').textContent = show ? 'گزینه های کمتر' : 'گزینه های بیشتر';
});
if ($('filter-window')) $('filter-window').addEventListener('change', () => {
  if (FILTER.sortTouched || !$('filter-sort')) return;
  $('filter-sort').value = ({ '1d': 'change_pct', '5d': 'ret_5', '20d': 'ret_20' })[$('filter-window').value] || 'change_pct';
});
if ($('filter-sort')) $('filter-sort').addEventListener('change', () => { FILTER.sortTouched = true; });
if ($('filter-export')) $('filter-export').addEventListener('click', () => {
  download('/api/export/filter.csv?' + filterParams().toString());
});
if ($('filter-result')) $('filter-result').addEventListener('click', e => {
  const row = e.target && e.target.closest ? e.target.closest('.filter-row') : null;
  if (row && row.dataset.symbol) openView('charts', row.dataset.symbol);
});
/* ======================================================================
   My Forecast view — a scenario cockpit.

   Each sentence ("war", "sanctions", a user idea…) gets a throttle dial:
   drag it like a gas grip and the probability of that sentence moves. The
   model stays put until you run it, so the UI keeps a live linear estimate
   from the last run's impacts while you twist.

   The chart is the product: smooth price line, 80% volatility cone, the
   model's expected path, an optional pinned run for A/B comparison, and a
   crosshair that reads out price and date under the pointer.

   Paper only. No buy or sell advice, no order path.
   ====================================================================== */

const FORECAST_KEY = 'tse-forecast-v1';
const FC = {
  symbolsLoaded: false, symbol: '', horizon: 20, scenarios: [], savedScenarios: null,
  context: null, ctxSymbol: '', result: null, pinned: null, timer: null, token: 0,
  maxScenarios: 8, runSig: '', pendingSig: '',
  tools: { band: true, proj: true, smooth: true, compare: false },
  range: 60, hoverIdx: null, drag: null, geo: null,
  compare: [], compareCache: {}, compareBusy: {}, allSymbols: [],
};
const FC_MAX_COMPARE = 4;
const FC_IDEAS = [
  'افزایش سرمایه', 'گزارش ۹ ماهه', 'لغو تحریم ها', 'جهش دلار نیما',
  'افت قیمت جهانی کامودیتی', 'افزایش نرخ بهره', 'ورود نقدینگی حقیقی',
];

/* ---------- state ---------- */

function forecastSaved() {
  try {
    const raw = localStorage.getItem(FORECAST_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (e) { return null; }
}

function forecastSave() {
  try {
    localStorage.setItem(FORECAST_KEY, JSON.stringify({
      symbol: FC.symbol, horizon: FC.horizon, tools: FC.tools, range: FC.range,
      compare: FC.compare,
      scenarios: FC.scenarios.map(s => ({
        id: s.id, label: s.label, probability: s.probability,
        custom: !!s.custom, enabled: s.enabled !== false,
      })),
    }));
  } catch (e) { /* storage unavailable: the tab still works */ }
}

let _fcSaveTimer = null;

function forecastSaveSoon() {
  if (_fcSaveTimer) return;
  _fcSaveTimer = setTimeout(() => { _fcSaveTimer = null; forecastSave(); }, 250);
}

function _fcProb(v) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : 50;
}

function forecastEnsureScenarios(defaults, saved) {
  const out = (defaults || []).map(d => {
    const hit = (saved || []).find(x => x && x.id === d.id);
    return {
      id: d.id, label: d.label,
      probability: _fcProb(hit ? hit.probability : d.probability),
      custom: false, enabled: hit ? hit.enabled !== false : true,
    };
  });
  const room = Math.max(0, (FC.maxScenarios || 8) - out.length);
  (saved || []).filter(x => x && x.custom && x.label).slice(0, room).forEach((x, i) => {
    out.push({
      id: String(x.id || ('custom_' + (i + 1))),
      label: String(x.label).slice(0, 160),
      probability: _fcProb(x.probability),
      custom: true,
      enabled: x.enabled !== false,
    });
  });
  return out;
}

function forecastMetaHtml(ctx) {
  const st = ctx.stats || {};
  const bits = [];
  bits.push('نماد: <b>' + esc(ctx.name || ctx.symbol) + '</b>' + (ctx.sector ? ' · ' + esc(ctx.sector) : ''));
  bits.push('آخرین قیمت: <b>' + fmt(ctx.last_price) + '</b> ریال');
  bits.push('تاریخ داده: ' + esc(ctx.as_of || '—'));
  if (st.ret_5_pct != null) bits.push('رشد ۵ جلسه: ' + (st.ret_5_pct > 0 ? '+' : '') + st.ret_5_pct + '٪');
  if (st.ret_20_pct != null) bits.push('رشد ۲۰ جلسه: ' + (st.ret_20_pct > 0 ? '+' : '') + st.ret_20_pct + '٪');
  if (st.vol20_daily_pct != null) bits.push('نوسان روزانه ۲۰ جلسه: ' + st.vol20_daily_pct + '٪');
  return bits.join(' · ');
}

/* ---------- throttle dials ---------- */

const FC_ARC_R = 42;
const FC_ARC_C = 2 * Math.PI * FC_ARC_R;
const FC_ARC_LEN = FC_ARC_C * 0.75;   /* 270° sweep, opening at the bottom */
const FC_ARC_START = 135;             /* degrees, SVG space (y is down) */

function fcTier(p) {
  return p < 30 ? 'lo' : p < 65 ? 'mid' : 'hi';
}

function fcAnglePoint(p, radius) {
  const a = (FC_ARC_START + 270 * p / 100) * Math.PI / 180;
  return { x: 50 + radius * Math.cos(a), y: 50 + radius * Math.sin(a) };
}

/* the server's own suggestion for this scenario id, if it has one */
function fcDefaultProb(id) {
  const rows = (FC.context && FC.context.default_scenarios) || [];
  const row = rows.find(r => r && String(r.id) === String(id));
  const v = row ? Number(row.probability) : NaN;
  return Number.isFinite(v) ? _fcProb(v) : null;
}

function forecastKnobHtml(s) {
  const p = _fcProb(s.probability);
  const on = s.enabled !== false;
  const dot = fcAnglePoint(p, FC_ARC_R);
  const fill = (FC_ARC_LEN * p / 100).toFixed(2);
  let ticks = '';
  /* where the server's own suggestion sits, so drifting away from it is visible */
  const baseP = fcDefaultProb(s.id);
  let base = '';
  if (baseP !== null) {
    const a = fcAnglePoint(baseP, 44.2);
    const b = fcAnglePoint(baseP, 49.6);
    base = '<line class="fc-knob-base' + (Math.abs(baseP - p) >= 2 ? '' : ' is-hidden') +
      '" x1="' + a.x.toFixed(2) + '" y1="' + a.y.toFixed(2) +
      '" x2="' + b.x.toFixed(2) + '" y2="' + b.y.toFixed(2) + '"/>';
  }
  for (let i = 0; i <= 4; i += 1) {
    const a = fcAnglePoint(i * 25, 46.5);
    const b = fcAnglePoint(i * 25, 48.6);
    ticks += '<line class="fc-knob-tick" x1="' + a.x.toFixed(2) + '" y1="' + a.y.toFixed(2) +
      '" x2="' + b.x.toFixed(2) + '" y2="' + b.y.toFixed(2) + '"/>';
  }
  return '<div class="fc-knob' + (on ? '' : ' is-off') + '" data-id="' + esc(s.id) + '" data-tier="' + fcTier(p) + '"' +
    ' role="slider" tabindex="0" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + p + '"' +
    ' aria-valuetext="' + fmt(p) + ' درصد" aria-label="احتمال ' + esc(s.label) + '">' +
    '<svg viewBox="0 0 100 100" aria-hidden="true" focusable="false">' +
      '<circle class="fc-knob-track" cx="50" cy="50" r="' + FC_ARC_R + '"' +
        ' stroke-dasharray="' + FC_ARC_LEN.toFixed(2) + ' ' + FC_ARC_C.toFixed(2) + '"' +
        ' transform="rotate(' + FC_ARC_START + ' 50 50)"/>' +
      '<circle class="fc-knob-fill" cx="50" cy="50" r="' + FC_ARC_R + '"' +
        ' stroke-dasharray="' + fill + ' ' + FC_ARC_C.toFixed(2) + '"' +
        ' transform="rotate(' + FC_ARC_START + ' 50 50)"/>' +
      ticks + base +
      '<circle class="fc-knob-dot" cx="' + dot.x.toFixed(2) + '" cy="' + dot.y.toFixed(2) + '" r="4.6"/>' +
    '</svg>' +
    '<div class="fc-knob-read"><b id="fc-val-' + esc(s.id) + '">' + fmt(p) + '</b><i>٪ احتمال</i></div>' +
  '</div>';
}

function forecastScenarioHtml(s) {
  const p = _fcProb(s.probability);
  const on = s.enabled !== false;
  const del = s.custom
    ? '<button class="fc-del" type="button" data-del="' + esc(s.id) + '" title="حذف این سناریو" aria-label="حذف ' +
      esc(s.label) + '">×</button>'
    : '';
  const quick = [0, 25, 50, 75, 100].map(q =>
    '<button type="button" data-q="' + q + '" data-id="' + esc(s.id) + '" aria-label="' + fmt(q) + ' درصد">' +
    fmt(q) + '</button>').join('');
  return '<div class="fc-sc' + (on ? '' : ' is-off') + '" data-id="' + esc(s.id) + '">' +
    '<div class="fc-sc-head">' +
      '<label class="fc-switch" title="' + (on ? 'خارج کردن این سناریو از محاسبه' : 'برگرداندن این سناریو به محاسبه') + '">' +
        '<input type="checkbox" class="fc-on" data-id="' + esc(s.id) + '"' + (on ? ' checked' : '') +
        ' aria-label="فعال بودن سناریوی ' + esc(s.label) + '"><span></span>' +
      '</label>' +
      '<span class="fc-sc-label">' + esc(s.label) + '</span>' + del +
    '</div>' +
    forecastKnobHtml(s) +
    '<div class="fc-sc-stats" data-stats="' + esc(s.id) + '"></div>' +
    '<div class="fc-quick">' + quick + '</div>' +
  '</div>';
}

function fcCard(id) {
  const host = $('forecast-scenarios');
  if (!host) return null;
  const cards = host.querySelectorAll('.fc-sc');
  for (let i = 0; i < cards.length; i += 1) {
    if (cards[i].dataset.id === id) return cards[i];
  }
  return null;
}

function forecastRenderScenarios() {
  const host = $('forecast-scenarios');
  if (!host) return;
  host.innerHTML = FC.scenarios.map(forecastScenarioHtml).join('') ||
    '<div class="empty">هیچ سناریویی تعریف نشده است.</div>';
  const note = $('forecast-scenario-note');
  const active = FC.scenarios.filter(s => s.enabled !== false).length;
  if (note) {
    note.textContent = fmt(FC.scenarios.length) + ' جمله · ' + fmt(active) + ' فعال · سقف ' +
      fmt(FC.maxScenarios || 8);
  }
  FC.scenarios.forEach(s => forecastSyncScenario(s.id));
  forecastRenderChips();
  forecastLiveEstimate();
  forecastRenderBreakdown();
}

/* repaint one dial in its place so dragging never rebuilds the grid */
function forecastSyncScenario(id) {
  const sc = FC.scenarios.find(s => s.id === id);
  const card = fcCard(id);
  if (!sc || !card) return;
  const p = _fcProb(sc.probability);
  const on = sc.enabled !== false;
  const knob = card.querySelector('.fc-knob');
  card.classList.toggle('is-off', !on);
  if (knob) {
    knob.classList.toggle('is-off', !on);
    knob.dataset.tier = fcTier(p);
    knob.setAttribute('aria-valuenow', String(p));
    knob.setAttribute('aria-valuetext', fmt(p) + ' درصد');
    const fill = knob.querySelector('.fc-knob-fill');
    if (fill) fill.setAttribute('stroke-dasharray', (FC_ARC_LEN * p / 100).toFixed(2) + ' ' + FC_ARC_C.toFixed(2));
    const dot = knob.querySelector('.fc-knob-dot');
    if (dot) {
      const pt = fcAnglePoint(p, FC_ARC_R);
      dot.setAttribute('cx', pt.x.toFixed(2));
      dot.setAttribute('cy', pt.y.toFixed(2));
    }
    const read = knob.querySelector('.fc-knob-read b');
    if (read) read.textContent = fmt(p);
    const mark = knob.querySelector('.fc-knob-base');
    if (mark) {
      const baseP = fcDefaultProb(id);
      mark.classList.toggle('is-hidden', baseP === null || Math.abs(baseP - p) < 2);
    }
  }
  const sw = card.querySelector('.fc-on');
  if (sw) sw.checked = on;
  card.querySelectorAll('.fc-quick button').forEach(b => { b.disabled = !on; });
  forecastSyncScenarioStats(id);
}

/* the "if it happens / its share" line under the dial */
function forecastSyncScenarioStats(id) {
  const host = document.querySelector('[data-stats="' + id + '"]');
  if (!host) return;
  const sc = FC.scenarios.find(s => s.id === id);
  if (!sc) { host.innerHTML = ''; return; }
  const row = ((FC.result && FC.result.scenarios) || []).find(r => r && r.id === id);
  if (!row) {
    host.innerHTML = sc.enabled === false
      ? '<span>از محاسبه خارج است</span>'
      : '<span>اثر: بعد از اجرا</span>';
    return;
  }
  const impact = Number(row.impact_pct) || 0;
  const weighted = _fcProb(sc.probability) / 100 * impact;
  const ic = impact > 0.05 ? 'up' : impact < -0.05 ? 'down' : '';
  const wc = weighted > 0.05 ? 'up' : weighted < -0.05 ? 'down' : '';
  const baseP = fcDefaultProb(id);
  const now = _fcProb(sc.probability);
  let gap = '';
  if (baseP !== null) {
    const d = Math.round(now - baseP);
    gap = d === 0
      ? '<span class="fc-sc-gap">همان پیشنهاد ' + fmt(baseP) + '٪</span>'
      : '<span class="fc-sc-gap far">پیشنهاد ' + fmt(baseP) + '٪ · ' + (d > 0 ? '+' : '−') +
        fmt(Math.abs(d)) + '</span>';
  }
  host.innerHTML = '<span>اثر <b class="' + ic + '">' + (impact > 0 ? '+' : '') + impact.toFixed(1) +
    '٪</b></span><span>سهم <b class="' + wc + '">' + (weighted > 0 ? '+' : '') + weighted.toFixed(2) +
    '٪</b></span>' + gap;
}

function forecastSetProb(id, value) {
  const sc = FC.scenarios.find(s => s.id === id);
  if (!sc) return;
  const next = _fcProb(value);
  if (next === sc.probability) {
    forecastSyncScenario(id);
    return;
  }
  sc.probability = next;
  forecastSyncScenario(id);
  forecastTouch('اول یک بار «اجرای پیش بینی» را بزن؛ بعد از آن هر چرخش پیچ مسیر را همان لحظه عوض می کند.');
}

function forecastToggleScenario(id, on) {
  const sc = FC.scenarios.find(s => s.id === id);
  if (!sc) return;
  sc.enabled = !!on;
  forecastSyncScenario(id);
  forecastTouch(on ? 'سناریو به محاسبه برگشت؛ برای دیدن مسیر تازه اجرا کن.'
                   : 'سناریو از محاسبه خارج شد؛ برای دیدن مسیر تازه اجرا کن.');
}

/* pointer → angle → probability */
function forecastKnobValue(ev, el) {
  const r = el.getBoundingClientRect();
  if (!r.width) return 50;
  const cx = r.left + r.width / 2;
  const cy = r.top + r.height / 2;
  let a = Math.atan2(ev.clientY - cy, ev.clientX - cx) * 180 / Math.PI;
  if (a < 0) a += 360;
  let rel = a - FC_ARC_START;
  if (rel < 0) rel += 360;
  if (rel <= 270) return rel / 270 * 100;
  return rel > 315 ? 0 : 100;   /* the open gap at the bottom snaps to an end */
}

/* ---------- live weighted estimate ---------- */

function forecastImpacts() {
  const map = {};
  ((FC.result && FC.result.scenarios) || []).forEach(r => {
    const v = Number(r.impact_pct);
    if (r && r.id != null && Number.isFinite(v)) map[r.id] = v;
  });
  return map;
}

const FC_MAX_EXPECTED = 25;
const fcR2 = v => Math.round(v * 100) / 100;

/* A mirror of the server's parse_model_output path. Once the model has given us
   the per-scenario impacts, the expected return is just a weighted sum, so a dial
   move can redraw the whole projection without another LLM call. `force` skips the
   "dials still match the last run" shortcut and exists for the tests. */
function fcLiveModel(force) {
  const res = FC.result;
  if (!res) return null;
  if (!force && (!FC.runSig || forecastSignature() === FC.runSig)) return null;
  /* a different horizon means a different x-grid and different future dates:
     that path can only come from the model, so do not fake it here */
  if (!force && Number(FC.horizon) !== Number(res.horizon)) return null;
  const impacts = forecastImpacts();
  const h = Number(res.horizon) || 20;
  const last = Number((FC.context && FC.context.last_price) || res.last_price);
  if (!Number.isFinite(last) || last <= 0) return null;
  const hist = (Array.isArray(res.history) && res.history.length)
    ? res.history : ((FC.context && FC.context.history) || []);
  const vol = fcVolDaily(hist);
  const rows = Array.isArray(res.projection) ? res.projection : [];
  const parts = {};
  let total = Number(res.base_drift_pct) || 0;
  let missing = 0;
  FC.scenarios.forEach(s => {
    if (s.enabled === false) return;
    const imp = impacts[s.id];
    if (imp === undefined) { missing += 1; return; }
    const w = fcR2(_fcProb(s.probability) / 100 * imp);
    parts[s.id] = w;
    total += w;
  });
  const expected = fcR2(Math.max(-FC_MAX_EXPECTED, Math.min(FC_MAX_EXPECTED, total)));
  const projection = [];
  for (let t = 1; t <= h; t += 1) {
    const pctT = expected * t / h;
    const priceT = last * (1 + pctT / 100);
    const band = FC_Z80 * vol * Math.sqrt(t) * 100;
    projection.push({
      session: t,
      date: rows[t - 1] ? rows[t - 1].date : null,
      expected_pct: fcR2(pctT),
      expected: fcR2(priceT),
      low: fcR2(priceT * (1 - band / 100)),
      high: fcR2(priceT * (1 + band / 100)),
    });
  }
  return {
    expected, projection, parts, missing, horizon: h, last,
    base: fcR2(Number(res.base_drift_pct) || 0),
    clamped: expected !== fcR2(total),
    model: fcR2(Number(res.expected_pct) || 0),
  };
}

/* the dial with the biggest say in the answer — the one a beginner should try first */
function fcTopLever(impacts) {
  const list = FC.scenarios
    .filter(s => s.enabled !== false && impacts[s.id] !== undefined)
    .map(s => ({ label: s.label, impact: impacts[s.id], weight: _fcProb(s.probability) / 100 * impacts[s.id] }));
  if (!list.length) return null;
  list.sort((a, b) => Math.abs(b.impact) - Math.abs(a.impact));
  return list[0];
}

/* the model text belongs to the last run, so say so while the dials are ahead of it */
function forecastSyncNarrativeNote() {
  const nar = $('forecast-narrative');
  if (!nar) return;
  const dirty = !!FC.result && !!FC.runSig && FC.runSig !== forecastSignature();
  const chip = nar.querySelector('.fc-note-stale');
  if (!dirty) { if (chip) chip.remove(); return; }
  if (chip) return;
  const el = document.createElement('p');
  el.className = 'fc-note fc-note-stale';
  el.textContent = 'این روایت برای اجرای قبلی است و با پیچ های تازه به روز نشده؛ ' +
    'نمودار و عدد های بالا زنده اند. برای متن تازه «اجرای پیش بینی» را بزن.';
  nar.insertBefore(el, nar.firstChild);
}

function forecastLiveEstimate() {
  const host = $('forecast-live');
  if (!host) return;
  if (!FC.scenarios.length) { host.innerHTML = ''; return; }
  const active = FC.scenarios.filter(s => s.enabled !== false);
  const sum = active.reduce((a, s) => a + _fcProb(s.probability), 0);
  const head = '<b>' + fmt(active.length) + '</b> جمله فعال · جمع احتمال <b>' + fmt(sum) + '٪</b>';
  if (!FC.result) {
    host.innerHTML = '<span>آماده اجرا</span><span class="fc-live-hint">' + head +
      ' · عدد هر پیچ یعنی «چقدر باور داری این جمله رخ بدهد»؛ جمعشان لازم نیست ۱۰۰ باشد.</span>';
    return;
  }
  const live = FC.live;
  const exp = live ? live.expected : (Number(FC.result.expected_pct) || 0);
  const last = live ? live.last : Number((FC.context && FC.context.last_price) || 0);
  const target = Number.isFinite(last) && last > 0 ? Math.round(last * (1 + exp / 100)) : null;
  const cls = exp > 0.05 ? 'up' : exp < -0.05 ? 'down' : 'mut';
  const sign = exp > 0 ? '+' : '';
  const horizon = live ? live.horizon : Number(FC.result.horizon) || 20;
  const lever = fcTopLever(forecastImpacts());
  const per10 = lever ? Math.abs(lever.impact) / 10 : 0;
  const leverTxt = lever
    ? ' · مهم ترین پیچ «' + esc(lever.label) + '» است: هر ۱۰ واحد احتمال حدود ' +
      fmt(per10.toFixed(1)) + '٪ ' + (lever.impact < 0 ? 'نزول' : 'رشد') + ' جابه جا می کند.'
    : '';
  const missingTxt = (live && live.missing)
    ? ' · ' + fmt(live.missing) + ' جمله تازه هنوز اثر ندارد؛ یک بار دیگر اجرا کن.' : '';
  const horizonTxt = Number(FC.horizon) !== horizon
    ? ' · افق تازه (' + fmt(FC.horizon) + ' جلسه) بعد از اجرا اعمال می شود.'
    : '';
  host.innerHTML = '<span class="fc-live-pill' + (live ? ' on' : '') + '">' +
    (live ? 'پیش بینی زنده' : 'نتیجه مدل') + '</span>' +
    '<span class="fc-live-sum ' + cls + '">' + sign + exp.toFixed(2) + '٪</span>' +
    '<span>یعنی حدود <b>' + (target === null ? '—' : fmt(target)) + '</b> ریال در ' +
    fmt(horizon) + ' جلسه</span>' +
    '<span class="fc-live-hint">' + head + leverTxt + horizonTxt + missingTxt + '</span>';
}

/* ---------- dirty state ---------- */

function forecastSignature() {
  return JSON.stringify([
    FC.symbol, FC.horizon,
    FC.scenarios.filter(s => s.enabled !== false).map(s => [s.id, _fcProb(s.probability)]),
  ]);
}

function forecastChartNote() {
  const note = $('forecast-chart-note');
  if (!note) return;
  if (!FC.result) {
    note.textContent = FC.context && FC.context.as_of ? 'آخرین داده: ' + FC.context.as_of : '';
    return;
  }
  const dirty = !!FC.runSig && FC.runSig !== forecastSignature();
  const rows = (FC.result.projection || []);
  const ghost = !!(FC.live && rows.length);
  const prevTarget = rows.length ? Number(rows[rows.length - 1].expected) : NaN;
  note.innerHTML = 'افق ' + fmt(FC.result.horizon) + ' جلسه · از ' + esc(FC.result.as_of || '') +
    (ghost ? '<span class="fc-ghost-note">خط محو = اجرای قبلی' +
        (Number.isFinite(prevTarget) ? ' · ' + fmt(Math.round(prevTarget)) + ' ریال' : '') +
        '</span>'
      : (dirty ? '<span class="fc-stale-note">تنظیمات عوض شد</span>' : ''));
}

function forecastSyncDirty() {
  const dirty = !!FC.result && !!FC.runSig && FC.runSig !== forecastSignature();
  /* dials moved but the impacts from the last run are still valid, so the whole
     projection is rebuilt here instead of blanking the page */
  FC.live = fcLiveModel();
  const liveOn = !!FC.live;
  const btn = $('forecast-run');
  if (btn) btn.classList.toggle('needs-run', dirty);
  const chart = $('forecast-chart');
  if (chart) {
    chart.classList.toggle('fc-stale', dirty && !liveOn);
    chart.classList.toggle('fc-live', liveOn);
  }
  const sum = $('forecast-summary');
  if (sum) sum.classList.toggle('fc-stale', dirty && !liveOn);
  const kpis = $('forecast-kpis');
  if (kpis) kpis.classList.toggle('fc-stale', dirty && !liveOn);
  forecastChartNote();
  forecastSyncNarrativeNote();
  forecastSyncNarrativeTable();
  forecastLiveEstimate();
  forecastRenderBreakdown();
  forecastRenderRisk();
  return dirty;
}

function forecastTouch(message, opts) {
  if (FC.drag) forecastSaveSoon(); else forecastSave();
  forecastInvalidate(message, opts || { keepResult: true });
}

/* ---------- chart ---------- */

const FC_CH = { W: 760, H: 320, L: 56, R: 66, T: 24, B: 34 };
const FC_Z50 = 0.6745;
const FC_Z80 = 1.2816;
const FC_COLORS = ['#6f92f5', '#42c6b0', '#e0a951', '#c084fc', '#f472b6'];

/* daily volatility as a fraction: the backend's 20-session number when present,
   otherwise measured from the visible history so the fan never disappears */
function fcVolDaily(hist) {
  const st = (FC.context && FC.context.stats) || {};
  const v = Number(st.vol20_daily_pct);
  if (Number.isFinite(v) && v > 0) return v / 100;
  const closes = hist.map(p => Number(p.close)).filter(Number.isFinite);
  const rets = [];
  for (let i = 1; i < closes.length; i += 1) {
    if (closes[i] > 0 && closes[i - 1] > 0) rets.push(Math.log(closes[i] / closes[i - 1]));
  }
  if (rets.length < 2) return 0.02;
  const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
  const varr = rets.reduce((a, b) => a + (b - mean) * (b - mean), 0) / (rets.length - 1);
  const sd = Math.sqrt(varr);
  return Number.isFinite(sd) && sd > 0 ? sd : 0.02;
}

/* nearest index of `date` inside a sorted date list */
function fcDateIndex(dates, date) {
  let lo = 0, hi = dates.length - 1;
  if (hi < 0) return -1;
  if (date <= dates[0]) return 0;
  if (date >= dates[hi]) return hi;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (dates[mid] === date) return mid;
    if (dates[mid] < date) lo = mid + 1; else hi = mid - 1;
  }
  const a = Math.max(0, Math.min(dates.length - 1, hi));
  const b = Math.max(0, Math.min(dates.length - 1, lo));
  return Math.abs(fcDay(dates[a]) - fcDay(date)) <= Math.abs(fcDay(dates[b]) - fcDay(date)) ? a : b;
}

function fcDay(iso) {
  const t = Date.parse(String(iso || '') + 'T00:00:00Z');
  return Number.isFinite(t) ? t / 86400000 : 0;
}

function fcGeom() {
  const ctx = FC.context;
  if (!ctx || !Array.isArray(ctx.history) || !ctx.history.length) return null;
  const W = FC_CH.W, H = FC_CH.H, L = FC_CH.L, R = FC_CH.R, T = FC_CH.T, B = FC_CH.B;
  const innerW = W - L - R;
  const innerH = H - T - B;

  let hist = ctx.history;
  const range = Number(FC.range) || 0;
  if (range > 0 && hist.length > range) hist = hist.slice(-range);

  /* comparison mode: every line is a percent move from the first visible session,
     so a 60,000 rial stock and a 1,000 rial stock share one honest axis */
  const compareOn = !!FC.tools.compare;
  const baseDate = hist[0].date;
  const baseClose = Number(hist[0].close);
  const toAxis = compareOn
    ? p => (Number(p) / baseClose - 1) * 100
    : p => Number(p);

  /* the live rebuild wins while the dials differ from the last run; the run's own
     path stays as a faint ghost so "before and after" is visible at once */
  const live = (FC.live && Array.isArray(FC.live.projection) && FC.live.projection.length) ? FC.live : null;
  const serverProj = (FC.result && Array.isArray(FC.result.projection)) ? FC.result.projection : [];
  const proj = FC.tools.proj ? (live ? live.projection : serverProj) : [];
  const ghostSrc = (live && serverProj.length) ? serverProj : [];
  const pin = (FC.pinned && Array.isArray(FC.pinned.projection) && FC.tools.proj) ? FC.pinned.projection : [];
  const hasProj = proj.length > 0 || pin.length > 0;
  const histEndX = hasProj ? L + innerW * 0.62 : L + innerW;
  const projX = (i, n) => histEndX + (W - R - histEndX) * (i + 1) / Math.max(n, 1);
  const dates = hist.map(p => p.date);
  const hx = hist.map((_, i) => (hist.length === 1 ? L : L + (histEndX - L) * i / (hist.length - 1)));

  const vol = fcVolDaily(hist);
  const lastClose = Number.isFinite(Number(ctx.last_price)) && Number(ctx.last_price) > 0
    ? Number(ctx.last_price) : Number(hist[hist.length - 1].close);

  /* --- series --- */
  const series = [{
    symbol: FC.symbol,
    name: ctx.name || FC.symbol,
    color: FC_COLORS[0],
    primary: true,
    values: hist.map(p => toAxis(p.close)),
  }];
  series[0].pts = hist.map((p, i) => ({
    x: hx[i], date: p.date, price: Number(p.close), value: series[0].values[i],
  }));

  if (compareOn) {
    FC.compare.forEach((sym, idx) => {
      const cached = FC.compareCache[sym];
      if (!cached || !Array.isArray(cached.history) || !cached.history.length) return;
      const rows = cached.history.filter(r => r && r.date >= baseDate);
      if (!rows.length) return;
      const b = Number(rows[0].close);
      if (!Number.isFinite(b) || !b) return;
      const pts = [];
      rows.forEach(r => {
        const price = Number(r.close);
        if (!Number.isFinite(price)) return;
        const i = fcDateIndex(dates, r.date);
        if (i < 0) return;
        pts.push({ x: hx[i], date: r.date, price, value: (price / b - 1) * 100 });
      });
      if (!pts.length) return;
      series.push({
        symbol: sym,
        name: cached.name || sym,
        color: FC_COLORS[(idx + 1) % FC_COLORS.length],
        primary: false,
        values: pts.map(p => p.value),
        pts,
      });
    });
  }

  /* --- projection + fan, in axis units --- */
  const bands = { p50: [], p80: [] };
  if (proj.length && FC.tools.band) {
    proj.forEach((p, i) => {
      const t = i + 1;
      const exp = Number(p.expected);
      if (!Number.isFinite(exp)) return;
      const s = vol * Math.sqrt(t);
      bands.p50.push({ x: projX(i, proj.length), lo: toAxis(exp * (1 - FC_Z50 * s)), hi: toAxis(exp * (1 + FC_Z50 * s)) });
      const lo = Number(p.low), hi = Number(p.high);
      bands.p80.push({
        x: projX(i, proj.length),
        lo: toAxis(Number.isFinite(lo) ? lo : exp * (1 - FC_Z80 * s)),
        hi: toAxis(Number.isFinite(hi) ? hi : exp * (1 + FC_Z80 * s)),
      });
    });
  }

  const vals = [];
  series.forEach(sr => sr.values.forEach(v => { if (Number.isFinite(v)) vals.push(v); }));
  proj.forEach(p => { const v = toAxis(p.expected); if (Number.isFinite(v)) vals.push(v); });
  pin.forEach(p => { const v = toAxis(p.expected); if (Number.isFinite(v)) vals.push(v); });
  ghostSrc.forEach(p => { const v = toAxis(Number(p.expected)); if (Number.isFinite(v)) vals.push(v); });
  bands.p80.forEach(b => vals.push(b.lo, b.hi));
  bands.p50.forEach(b => vals.push(b.lo, b.hi));
  if (!compareOn && Number.isFinite(lastClose)) vals.push(lastClose);
  if (compareOn) vals.push(0);

  let lo = Math.min.apply(null, vals);
  let hi = Math.max.apply(null, vals);
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  if (hi === lo) hi = lo + Math.max(1, Math.abs(lo) * 0.02);
  const pad = (hi - lo) * 0.08;
  lo -= pad; hi += pad;

  const y = v => T + innerH * (1 - (Number(v) - lo) / (hi - lo));

  const histPts = series[0].pts.map(p => ({
    x: p.x, y: y(p.value), date: p.date, price: p.price, value: p.value, kind: 'hist',
  }));
  const projPts = proj.map((p, i) => ({
    x: projX(i, proj.length), y: y(toAxis(p.expected)), date: p.date,
    price: Number(p.expected), value: toAxis(p.expected),
    low: Number(p.low), high: Number(p.high), kind: 'proj',
  }));
  const pinPts = pin.map((p, i) => ({ x: projX(i, pin.length), y: y(toAxis(p.expected)) }));
  const peerPts = series.slice(1).map(sr => sr.pts.map(p => ({ x: p.x, y: y(p.value) })));
  const ghostPts = ghostSrc.map((p, i) => ({ x: projX(i, ghostSrc.length), value: toAxis(Number(p.expected)) }))
    .map(q => ({ x: q.x, y: y(q.value) }))
    .filter(q => Number.isFinite(q.y));

  return {
    W, H, L, R, T, B, innerW, innerH, hist, proj, pin, lastClose, baseClose, vol,
    pct: price => (Number.isFinite(lastClose) && lastClose ? (Number(price) / lastClose - 1) * 100 : 0),
    compareOn, series, peerPts, histEndX, lo, hi, y, hx, projX, toAxis,
    histPts, projPts, pinPts, ghostPts, bands, live,
    pool: histPts.concat(projPts),
  };
}

function fcCurve(pts, smooth) {
  if (!pts.length) return '';
  const n = pts.length;
  if (n === 1 || !smooth) {
    return 'M' + pts.map(p => p.x.toFixed(2) + ',' + p.y.toFixed(2)).join(' L');
  }
  const t = 0.16;
  let d = 'M' + pts[0].x.toFixed(2) + ',' + pts[0].y.toFixed(2);
  for (let i = 0; i < n - 1; i += 1) {
    const p0 = pts[i - 1] || pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] || p2;
    const c1x = p1.x + (p2.x - p0.x) * t;
    const c1y = p1.y + (p2.y - p0.y) * t;
    const c2x = p2.x - (p3.x - p1.x) * t;
    const c2y = p2.y - (p3.y - p1.y) * t;
    d += 'C' + c1x.toFixed(2) + ',' + c1y.toFixed(2) + ' ' + c2x.toFixed(2) + ',' + c2y.toFixed(2) +
      ' ' + p2.x.toFixed(2) + ',' + p2.y.toFixed(2);
  }
  return d;
}

/* a closed band: forward along the top edge, back along the bottom edge */
function fcBandPath(start, pts, g) {
  if (!pts.length) return '';
  const top = [start].concat(pts.map(p => ({ x: p.x, y: g.y(p.hi) })));
  const bot = pts.map(p => ({ x: p.x, y: g.y(p.lo) })).reverse();
  return fcCurve(top, true) + 'L' + fcCurve(bot, false).slice(1) + 'Z';
}

function fcPctText(v) {
  const n = Number(v) || 0;
  const sign = n > 0.05 ? '+' : '';
  return iso(sign + n.toFixed(1) + '٪');
}

function forecastChartHtml() {
  const g = fcGeom();
  const tip = '<div class="fc-tip" id="forecast-tip" aria-hidden="true" aria-live="polite"></div>';
  if (!g) {
    FC.geo = null;
    return '<div class="empty">داده تاریخچه ای برای این نماد در دسترس نیست.</div>' + tip;
  }
  FC.geo = g;
  const smooth = !!FC.tools.smooth;
  const x0 = g.L, x1 = g.W - g.R, baseY = g.H - g.B;

  /* horizontal grid + left axis + right axis; in compare mode the left axis is
     percent and the right one keeps the primary symbol's price for reference */
  let grid = '';
  for (let i = 0; i <= 4; i += 1) {
    const v = g.lo + (g.hi - g.lo) * i / 4;
    const gy = g.y(v);
    const leftTxt = g.compareOn ? fcPctText(v) : fmt(Math.round(v));
    const rightTxt = g.compareOn
      ? fmt(Math.round(g.baseClose * (1 + v / 100)))
      : fcPctText((v / g.lastClose - 1) * 100);
    grid += '<line class="fc-grid" x1="' + x0 + '" y1="' + gy.toFixed(1) + '" x2="' + x1 +
      '" y2="' + gy.toFixed(1) + '"/>';
    grid += '<text class="fc-axis" x="' + (x0 - 8) + '" y="' + (gy + 3.5).toFixed(1) +
      '" text-anchor="end">' + esc(leftTxt) + '</text>';
    grid += '<text class="fc-axis fc-axis-pct" x="' + (x1 + 8) + '" y="' + (gy + 3.5).toFixed(1) +
      '" text-anchor="start">' + esc(rightTxt) + '</text>';
  }

  /* vertical guides under the date labels */
  const hN = g.hist.length;
  const idxs = hN <= 1 ? [0] : [0, Math.round((hN - 1) / 3), Math.round((hN - 1) * 2 / 3), hN - 1];
  const seen = {};
  let xgrid = '';
  idxs.forEach(i => {
    if (seen[i]) return;
    seen[i] = 1;
    const gx = g.hx[i];
    xgrid += '<line class="fc-grid fc-grid-v" x1="' + gx.toFixed(1) + '" y1="' + g.T + '" x2="' +
      gx.toFixed(1) + '" y2="' + baseY + '"/>';
  });

  const histPath = fcCurve(g.histPts, smooth);
  const firstH = g.histPts[0] || { x: x0, y: baseY };
  const lastH = g.histPts[g.histPts.length - 1] || firstH;
  const areaD = histPath + ' L' + lastH.x.toFixed(2) + ',' + baseY + ' L' + firstH.x.toFixed(2) +
    ',' + baseY + ' Z';

  /* peer lines */
  let peers = '';
  g.series.slice(1).forEach((sr, k) => {
    const pts = g.peerPts[k] || [];
    if (!pts.length) return;
    peers += '<path class="fc-peer-line" style="stroke:' + sr.color + '" d="' + fcCurve(pts, smooth) + '"/>';
    const end = pts[pts.length - 1];
    peers += '<circle class="fc-peer-dot" cx="' + end.x.toFixed(2) + '" cy="' + end.y.toFixed(2) +
      '" r="3" style="fill:' + sr.color + '"/>';
  });

  /* fan + expected path */
  let fan = '', projLine = '', endMark = '', pinLine = '';
  if (g.bands.p80.length) {
    fan += '<path class="fc-fan fc-fan-80" d="' + fcBandPath(lastH, g.bands.p80, g) + '"/>';
  }
  if (g.bands.p50.length) {
    fan += '<path class="fc-fan fc-fan-50" d="' + fcBandPath(lastH, g.bands.p50, g) + '"/>';
  }
  if (g.projPts.length) {
    projLine = '<path class="fc-proj-line" d="' + fcCurve([lastH].concat(g.projPts), smooth) + '"/>';
    const end = g.projPts[g.projPts.length - 1];
    /* in compare mode the axis is a cumulative percent from the first session, so the
       end badge must read the same unit it is positioned in */
    const label = g.compareOn
      ? fcPctText(Number(g.projPts[g.projPts.length - 1].value) || 0)
      : fmt(Math.round(Number(g.proj[g.proj.length - 1].expected)));
    const bw = Math.max(52, String(label).replace(/[^\d]/g, '').length * 7 + 26);
    const bh = 20;
    const bx = Math.max(x0 + 4, Math.min(x1 - bw, end.x - bw * 0.55));
    const by = Math.max(g.T + 2, Math.min(baseY - bh - 6, end.y - bh - 16));
    endMark =
      '<circle class="fc-end-halo" cx="' + end.x.toFixed(2) + '" cy="' + end.y.toFixed(2) + '" r="7"/>' +
      '<line class="fc-badge-link" x1="' + end.x.toFixed(2) + '" y1="' + (end.y - 5).toFixed(2) +
        '" x2="' + end.x.toFixed(2) + '" y2="' + (by + bh).toFixed(2) + '"/>' +
      '<circle class="fc-end-dot" cx="' + end.x.toFixed(2) + '" cy="' + end.y.toFixed(2) + '" r="4"/>' +
      '<rect class="fc-badge" x="' + bx.toFixed(2) + '" y="' + by.toFixed(2) + '" width="' + bw.toFixed(1) +
        '" height="' + bh + '" rx="7"/>' +
      '<text class="fc-badge-text" x="' + (bx + bw / 2).toFixed(2) + '" y="' + (by + 13.5).toFixed(2) +
        '" text-anchor="middle">' + esc(label) + '</text>';
  }
  if (g.pinPts.length) {
    pinLine = '<path class="fc-pin-line" d="' + fcCurve([lastH].concat(g.pinPts), smooth) + '"/>';
  }
  let ghostLine = '';
  if (g.ghostPts && g.ghostPts.length) {
    const ge = g.ghostPts[g.ghostPts.length - 1];
    ghostLine = '<path class="fc-ghost-line" d="' + fcCurve([lastH].concat(g.ghostPts), smooth) + '"/>' +
      '<text class="fc-ghost-tag" x="' + (ge.x - 8).toFixed(1) + '" y="' +
        (ge.y + 13).toFixed(1) + '" text-anchor="end">قبلی</text>';
  }

  /* reference level: last close in price mode, the 0% base in compare mode */
  let lastMark = '';
  const refValue = g.compareOn ? 0 : g.lastClose;
  if (Number.isFinite(refValue)) {
    const ly = g.y(g.compareOn ? 0 : refValue);
    const chipW = 48;
    lastMark =
      '<line class="fc-last-line" x1="' + x0 + '" y1="' + ly.toFixed(1) + '" x2="' + x1 + '" y2="' + ly.toFixed(1) + '"/>' +
      '<rect class="fc-last-chip" x="' + (x0 - chipW - 2) + '" y="' + (ly - 8).toFixed(1) + '" width="' +
        chipW + '" height="16" rx="5"/>' +
      '<text class="fc-last-text" x="' + (x0 - chipW / 2 - 2) + '" y="' + (ly + 3.5).toFixed(1) +
        '" text-anchor="middle">' + esc(g.compareOn ? '۰٪' : fmt(Math.round(g.lastClose))) + '</text>';
  }

  let marks = '';
  if (g.projPts.length || g.pinPts.length) {
    marks += '<line class="fc-today-line" x1="' + g.histEndX.toFixed(1) + '" y1="' + g.T + '" x2="' +
      g.histEndX.toFixed(1) + '" y2="' + baseY + '"/>';
    marks += '<text class="fc-today-text" x="' + (g.histEndX + 6).toFixed(1) + '" y="' + (g.T + 12) +
      '" text-anchor="start">امروز</text>';
  }
  idxs.forEach((i, n) => {
    if (n && seen[i] === 2) return;
    seen[i] = 2;
    marks += '<text class="fc-axis" x="' + g.hx[i].toFixed(1) + '" y="' + (g.H - 10) +
      '" text-anchor="middle">' + esc(g.hist[i].date || '') + '</text>';
  });
  if (g.projPts.length) {
    marks += '<text class="fc-axis fc-axis-strong" x="' + x1 + '" y="' + (g.H - 10) +
      '" text-anchor="end">' + esc(g.proj[g.proj.length - 1].date || '') + '</text>';
  }

  const cross = '<g id="fc-cross" style="opacity:0">' +
    '<line class="fc-cross-line" x1="0" y1="' + g.T + '" x2="0" y2="' + baseY + '"/>' +
    '<circle class="fc-cross-dot" r="4" cx="0" cy="0"/></g>';

  return '<svg viewBox="0 0 ' + g.W + ' ' + g.H + '" aria-hidden="true" focusable="false">' +
    '<defs>' +
      '<linearGradient id="fc-area-grad" x1="0" y1="0" x2="0" y2="1">' +
        '<stop offset="0" stop-color="var(--accent)" stop-opacity=".26"/>' +
        '<stop offset="1" stop-color="var(--accent)" stop-opacity="0"/>' +
      '</linearGradient>' +
      '<linearGradient id="fc-fan-80" x1="0" y1="0" x2="0" y2="1">' +
        '<stop offset="0" stop-color="var(--ui-accent-2)" stop-opacity=".16"/>' +
        '<stop offset="1" stop-color="var(--ui-accent-2)" stop-opacity=".02"/>' +
      '</linearGradient>' +
      '<linearGradient id="fc-fan-50" x1="0" y1="0" x2="0" y2="1">' +
        '<stop offset="0" stop-color="var(--ui-accent-2)" stop-opacity=".32"/>' +
        '<stop offset="1" stop-color="var(--ui-accent-2)" stop-opacity=".1"/>' +
      '</linearGradient>' +
    '</defs>' +
    grid + xgrid + lastMark +
    '<path d="' + areaD + '" fill="url(#fc-area-grad)"/>' +
    fan + peers +
    '<path class="fc-hist-line" d="' + histPath + '"/>' +
    pinLine + ghostLine + projLine + endMark +
    marks + cross + '</svg>' + tip;
}

function forecastRenderChart() {
  const host = $('forecast-chart');
  if (!host) return;
  host.innerHTML = forecastChartHtml();
  const legendPin = $('forecast-legend-pin');
  if (legendPin) legendPin.hidden = !FC.pinned;
  const pinBtn = document.querySelector('#forecast-chart-tools button[data-tool="pin"]');
  if (pinBtn) {
    const on = !!FC.pinned;
    pinBtn.classList.toggle('on', on);
    pinBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
  document.querySelectorAll('#forecast-legend [data-legend]').forEach(el => {
    const key = el.dataset.legend;
    const on = key === 'hist' ? true : key === 'pin' ? !!FC.pinned : !!FC.tools[key];
    el.classList.toggle('off', !on);
    el.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  forecastSyncRange();
  forecastSyncCompareUI();
  forecastChartNote();
}

function forecastSyncRange() {
  const host = $('forecast-range-sel');
  if (!host) return;
  host.querySelectorAll('button[data-range]').forEach(b => {
    const on = Number(b.dataset.range) === (Number(FC.range) || 0);
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

/* ---------- multi-symbol comparison ---------- */

function forecastSyncCompareUI() {
  const bar = $('forecast-compare');
  if (!bar) return;
  const on = !!FC.tools.compare;
  bar.hidden = !on;
  const btn = document.querySelector('#forecast-chart-tools button[data-tool="compare"]');
  if (btn) {
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
  if (!on) return;

  const chipsHost = $('forecast-compare-chips');
  if (chipsHost) {
    chipsHost.innerHTML = FC.compare.map(sym => {
      const color = FC_COLORS[(FC.compare.indexOf(sym) + 1) % FC_COLORS.length];
      const cached = FC.compareCache[sym];
      const busy = !!FC.compareBusy[sym];
      const name = busy ? 'در حال آوردن…' : ((cached && cached.name) || symLabel(sym));
      const last = fcSeriesLastPct(sym);
      return '<span class="fc-cmp-chip' + (busy ? ' is-busy' : '') + '" style="--c:' + color + '">' +
        '<i class="fc-cmp-dot"></i>' + esc(name) +
        (last === null ? '' : '<b class="' + (last > 0 ? 'up' : last < 0 ? 'down' : '') + '">' + fcPctText(last) + '</b>') +
        '<button type="button" data-remove="' + esc(sym) + '" aria-label="حذف ' + esc(name) + ' از مقایسه">×</button></span>';
    }).join('') || '<span class="fc-cmp-empty">نمادی برای مقایسه اضافه نشده؛ از فهرست کنار اضافه کن.</span>';
  }

  const sel = $('forecast-compare-symbol');
  if (sel) {
    const all = (FC.allSymbols || []).filter(s => s && s !== FC.symbol && FC.compare.indexOf(s) < 0);
    const prev = sel.value;
    sel.innerHTML = all.map(s => '<option value="' + esc(s) + '">' + esc(symLabel(s)) + '</option>').join('');
    if (prev && all.indexOf(prev) >= 0) sel.value = prev;
    const addBtn = $('forecast-compare-add');
    if (addBtn) addBtn.disabled = !all.length || FC.compare.length >= FC_MAX_COMPARE;
  }
}

function fcSeriesLastPct(sym) {
  const cached = FC.compareCache[sym];
  if (!cached || !cached.history || !cached.history.length) return null;
  const rows = cached.history.filter(r => r && r.date >= fcBaseDate());
  if (rows.length < 2) return null;
  const b = Number(rows[0].close);
  const last = Number(rows[rows.length - 1].close);
  if (!b || !Number.isFinite(last)) return null;
  return (last / b - 1) * 100;
}

function fcBaseDate() {
  const hist = (FC.context && FC.context.history) || [];
  if (!hist.length) return '';
  const range = Number(FC.range) || 0;
  const win = range > 0 && hist.length > range ? hist.slice(-range) : hist;
  return win[0].date || '';
}

function fcPeerPctAt(sym, date) {
  const cached = FC.compareCache[sym];
  if (!cached || !cached.history || !cached.history.length) return null;
  const rows = cached.history.filter(r => r && r.date >= fcBaseDate());
  if (!rows.length) return null;
  const b = Number(rows[0].close);
  let pick = rows[0];
  rows.forEach(r => { if (r.date <= date) pick = r; });
  const v = Number(pick.close);
  if (!b || !Number.isFinite(v)) return null;
  return (v / b - 1) * 100;
}

async function forecastLoadPeer(sym) {
  if (!sym || FC.compareCache[sym] || FC.compareBusy[sym]) return;
  FC.compareBusy[sym] = true;
  forecastSyncCompareUI();
  try {
    const ctx = await get('/api/forecast/context?symbol=' + encodeURIComponent(sym));
    FC.compareCache[sym] = {
      name: ctx.name || sym,
      last_price: ctx.last_price,
      history: Array.isArray(ctx.history) ? ctx.history : [],
    };
  } catch (e) {
    FC.compare = FC.compare.filter(s => s !== sym);
    forecastSetStatus('داده ' + sym + ' نیامد');
  } finally {
    FC.compareBusy[sym] = false;
    forecastRenderChart();
    forecastRenderBreakdown();
  }
}

function forecastAddCompare(sym) {
  const s = String(sym || '').trim();
  if (!s) return;
  if (s === FC.symbol) { forecastSetStatus('نماد اصلی خودش روی نمودار است'); return; }
  if (FC.compare.indexOf(s) >= 0) return;
  if (FC.compare.length >= FC_MAX_COMPARE) {
    forecastSetStatus('حداکثر ' + fmt(FC_MAX_COMPARE) + ' نماد برای مقایسه');
    return;
  }
  FC.compare.push(s);
  forecastSave();
  forecastLoadPeer(s);
  forecastSyncCompareUI();
}

function forecastRemoveCompare(sym) {
  FC.compare = FC.compare.filter(s => s !== sym);
  forecastSave();
  forecastRenderChart();
}

/* ---------- crosshair + tooltip ---------- */

/* value of a comparison series at a date (carry forward the last known point) */
function fcSeriesValueAt(sr, date) {
  if (!sr || !sr.pts || !sr.pts.length) return null;
  let pick = null;
  sr.pts.forEach(p => { if (p.date <= date) pick = p; });
  return pick ? pick.value : sr.pts[0].value;
}

function fcTipHtml(g, pt) {
  if (g.compareOn) {
    let html = '<span class="t-date">' + esc(pt.date || '') + '</span>' +
      '<span class="t-row"><b>' + esc(fmt(Math.round(pt.price))) + '</b> ریال</span>';
    g.series.forEach(sr => {
      /* the crosshair rides the primary line, so its row must read the hovered point
         itself; peers fall back to their last level when the date is in the future */
      const v = sr.primary && Number.isFinite(pt.value) ? pt.value : fcSeriesValueAt(sr, pt.date);
      if (v === null) return;
      html += '<span class="t-series"><i style="background:' + sr.color + '"></i>' +
        esc(sr.primary ? 'همین نماد' : sr.name) +
        '<b class="' + (v > 0.05 ? 'up' : v < -0.05 ? 'down' : '') + '">' + esc(fcPctText(v)) + '</b></span>';
    });
    return html;
  }
  const pct = g.pct(pt.price);
  const cls = pct > 0.05 ? 'up' : pct < -0.05 ? 'down' : '';
  let html = '<span class="t-date">' + esc(pt.date || '') + '</span>' +
    '<span class="t-row"><b>' + esc(fmt(Math.round(pt.price))) + '</b> ریال</span>' +
    '<span class="t-row ' + cls + '">' + esc(fcPctText(pct)) + ' از آخرین قیمت</span>';
  if (pt.kind === 'proj' && Number.isFinite(pt.low) && Number.isFinite(pt.high)) {
    html += '<span class="t-band">بازه ۸۰٪: ' + esc(fmt(Math.round(pt.low))) + ' تا ' +
      esc(fmt(Math.round(pt.high))) + '</span>';
  }
  return html;
}

function fcShowPoint(pt) {
  const host = $('forecast-chart');
  const g = FC.geo;
  if (!host || !g || !pt) return;
  const svg = host.querySelector('svg');
  const tip = host.querySelector('#forecast-tip');
  if (!svg || !tip) return;
  const rect = svg.getBoundingClientRect();
  if (!rect.width) return;
  const scale = rect.width / g.W;
  const cross = svg.querySelector('#fc-cross');
  if (cross) {
    cross.style.opacity = '1';
    const line = cross.querySelector('.fc-cross-line');
    if (line) { line.setAttribute('x1', pt.x.toFixed(2)); line.setAttribute('x2', pt.x.toFixed(2)); }
    const dot = cross.querySelector('.fc-cross-dot');
    if (dot) {
      dot.setAttribute('cx', pt.x.toFixed(2));
      dot.setAttribute('cy', pt.y.toFixed(2));
      dot.classList.toggle('is-proj', pt.kind === 'proj');
    }
  }
  const left = Math.max(64, Math.min(rect.width - 64, pt.x * scale));
  const top = pt.y * scale;
  tip.innerHTML = fcTipHtml(g, pt);
  tip.style.left = left.toFixed(1) + 'px';
  tip.style.top = Math.max(8, top).toFixed(1) + 'px';
  /* near the top edge the tooltip flips under the point instead of clipping */
  tip.classList.toggle('below', top < 150);
  tip.classList.add('on');
  tip.setAttribute('aria-hidden', 'false');
}

function forecastChartHover(ev) {
  const host = $('forecast-chart');
  const g = FC.geo;
  if (!host || !g) return;
  const svg = host.querySelector('svg');
  if (!svg) return;
  const rect = svg.getBoundingClientRect();
  if (!rect.width) return;
  const scale = rect.width / g.W;
  const xv = (ev.clientX - rect.left) / scale;
  const pool = (g.projPts.length && xv > g.histEndX - 2) ? g.projPts : g.histPts;
  if (!pool.length) return;
  let best = pool[0];
  let bd = Infinity;
  pool.forEach(p => {
    const d = Math.abs(p.x - xv);
    if (d < bd) { bd = d; best = p; }
  });
  FC.hoverIdx = g.pool.indexOf(best);
  fcShowPoint(best);
}

/* keyboard: tab to the chart, then walk the series with the arrows */
function forecastChartKey(ev) {
  const g = FC.geo;
  if (!g || !g.pool.length) return;
  const pool = g.pool;
  let i = Number.isFinite(FC.hoverIdx) ? FC.hoverIdx : pool.length - 1;
  if (ev.key === 'ArrowRight') i += 1;
  else if (ev.key === 'ArrowLeft') i -= 1;
  else if (ev.key === 'Home') i = 0;
  else if (ev.key === 'End') i = pool.length - 1;
  else if (ev.key === 'Escape') { forecastChartHoverOff(); FC.hoverIdx = null; return; }
  else return;
  ev.preventDefault();
  i = Math.max(0, Math.min(pool.length - 1, i));
  FC.hoverIdx = i;
  fcShowPoint(pool[i]);
}

function forecastChartHoverOff() {
  const host = $('forecast-chart');
  if (!host) return;
  const tip = host.querySelector('#forecast-tip');
  if (tip) { tip.classList.remove('on'); tip.setAttribute('aria-hidden', 'true'); }
  const cross = host.querySelector('#fc-cross');
  if (cross) cross.style.opacity = '0';
}

/* ---------- KPIs, summary, breakdown ---------- */

function forecastRenderKpis() {
  const host = $('forecast-kpis');
  if (!host) return;
  const ctx = FC.context;
  const res = FC.result;
  const active = FC.scenarios.filter(s => s.enabled !== false);
  const sum = active.reduce((a, s) => a + _fcProb(s.probability), 0);
  const items = [];

  if (!res) {
    items.push({ l: 'قیمت آخر', v: ctx ? fmt(ctx.last_price) : '—', s: ctx ? 'ریال · ' + esc(ctx.as_of || '') : '' });
    items.push({ l: 'جمله های فعال', v: fmt(active.length) + ' از ' + fmt(FC.scenarios.length), s: 'در محاسبه' });
    items.push({ l: 'جمع احتمال', v: fmt(sum) + '٪', s: 'بار ریسک فرض های تو' });
    items.push({ l: 'وضعیت', v: 'منتظر اجرا', s: 'عدد مدل بعد از اجرا' });
  } else {
    const live = FC.live;
    const exp = live ? live.expected : (Number(res.expected_pct) || 0);
    const cls = exp > 0.05 ? 'up' : exp < -0.05 ? 'down' : '';
    const last = live ? live.last : (ctx ? Number(ctx.last_price) : NaN);
    const target = Number.isFinite(last) ? last * (1 + exp / 100) : NaN;
    const rows = live ? live.projection : (res.projection || []);
    const tail = rows[rows.length - 1] || {};
    const conf = { low: 'کم', medium: 'متوسط', high: 'زیاد' }[res.confidence] || 'کم';
    items.push({
      l: 'تغییر مورد انتظار', cls,
      v: (exp > 0 ? '+' : '') + exp.toFixed(2) + '٪',
      s: 'در ' + fmt(res.horizon) + ' جلسه' + (live ? ' · زنده' : ''),
    });
    items.push({ l: 'قیمت هدف', v: Number.isFinite(target) ? fmt(Math.round(target)) : '—', s: 'ریال' });
    items.push({
      l: 'بازه ۸۰٪',
      v: (tail.low != null ? fmt(Math.round(tail.low)) : '—') + ' تا ' + (tail.high != null ? fmt(Math.round(tail.high)) : '—'),
      s: 'ریال',
    });
    items.push({ l: 'اطمینان مدل', v: conf, s: esc(res.model || '') });
  }
  host.innerHTML = items.map(it =>
    '<div class="fc-kpi ' + (it.cls || '') + '"><span class="l">' + it.l + '</span>' +
    '<span class="v">' + it.v + '</span>' +
    (it.s ? '<span class="s">' + it.s + '</span>' : '') + '</div>').join('');
}

function forecastRenderSummary() {
  const sum = $('forecast-summary');
  if (!sum) return;
  const res = FC.result;
  if (!res) { sum.innerHTML = ''; return; }
  const live = FC.live;
  const exp = live ? live.expected : (Number(res.expected_pct) || 0);
  const cls = exp > 0.05 ? 'up' : exp < -0.05 ? 'down' : 'mut';
  const conf = { low: 'کم', medium: 'متوسط', high: 'زیاد' }[res.confidence] || 'کم';
  const drift = live ? live.base : Number(res.base_drift_pct || 0);
  sum.innerHTML = '<div><span class="fc-big ' + cls + '">' + (exp > 0 ? '+' : '') + exp.toFixed(2) +
    '٪</span> تغییر مورد انتظار در ' + fmt(res.horizon) + ' جلسه' +
    (live ? '<span class="fc-live-pill on">زنده</span>' : '') + '</div>' +
    '<div class="note">' + (live
      ? 'این عدد با پیچ های همین حالا حساب شده؛ اثر هر جمله از اجرای مدل آمده.'
      : 'نتیجه اجرای مدل.') +
    ' روند پایه: ' + (drift > 0 ? '+' : '') + drift.toFixed(2) + '٪ · اطمینان: ' + conf +
    ' · مدل: ' + esc(res.model || '') + '</div>';
}

function forecastRenderBreakdown() {
  const host = $('forecast-breakdown');
  if (!host) return;
  const note = $('forecast-side-note');
  if (FC.result) {
    /* live shares: the dials move, so the bars must move with them */
    const impacts = forecastImpacts();
    const rows = FC.scenarios.map(s => {
      const impact = impacts[s.id];
      const off = s.enabled === false;
      const p = off ? 0 : _fcProb(s.probability);
      return { label: s.label, off, known: impact !== undefined, w: impact === undefined ? 0 : p / 100 * impact };
    });
    const max = Math.max.apply(null, rows.map(r => Math.abs(r.w)).concat([0.5]));
    host.innerHTML = rows.map(r => {
      const cls = r.w > 0.05 ? 'pos' : r.w < -0.05 ? 'neg' : '';
      const ink = r.w > 0.05 ? 'up' : r.w < -0.05 ? 'down' : '';
      const txt = r.off ? 'خارج' : r.known ? (r.w > 0 ? '+' : '') + r.w.toFixed(2) + '٪' : '—';
      return '<div class="fc-bd-row">' +
        '<div class="fc-bd-top"><span class="lb">' + esc(r.label) + '</span>' +
        '<b class="' + ink + '">' + txt + '</b></div>' +
        '<div class="fc-bd-bar"><i class="fc-bd-fill ' + cls + '" style="width:' +
        Math.min(100, Math.abs(r.w) / max * 100).toFixed(1) + '%"></i></div></div>';
    }).join('');
    if (note) note.textContent = 'سهم زنده با چرخاندن پیچ';
    return;
  }
  const maxP = Math.max.apply(null, FC.scenarios.map(s => _fcProb(s.probability)).concat([1]));
  host.innerHTML = FC.scenarios.map(s => {
    const p = _fcProb(s.probability);
    const off = s.enabled === false;
    return '<div class="fc-bd-row">' +
      '<div class="fc-bd-top"><span class="lb">' + esc(s.label) + '</span>' +
      '<b class="' + (off ? '' : 'up') + '">' + (off ? 'خارج' : fmt(p) + '٪') + '</b></div>' +
      '<div class="fc-bd-bar"><i class="fc-bd-fill" style="width:' +
      (off ? 0 : Math.min(100, p / maxP * 100)).toFixed(1) + '%"></i></div></div>';
  }).join('') || '<div class="fc-risk-hint">هنوز سناریویی نیست.</div>';
  if (note) note.textContent = 'پیش از اجرا: احتمال ها';
}

function forecastRenderRisk() {
  const host = $('forecast-risk');
  if (!host) return;
  const res = FC.result;
  if (!res) {
    host.innerHTML = '<div class="fc-risk-hint">بعد از اجرا، سهم مثبت و منفی جمله ها همین جا وزن کشی می شود تا ببینی خالص فرض هایت به کدام سمت است.</div>';
    return;
  }
  /* live split, recomputed from the current dials and the last run's impacts */
  const impacts = forecastImpacts();
  let pos = 0, neg = 0, unknown = 0;
  FC.scenarios.forEach(s => {
    if (s.enabled === false) return;
    if (impacts[s.id] === undefined) { unknown += 1; return; }
    const w = _fcProb(s.probability) / 100 * impacts[s.id];
    if (w > 0) pos += w; else neg += -w;
  });
  const tot = pos + neg;
  const pw = tot > 0 ? pos / tot * 100 : 50;
  const net = pos - neg;
  const ncls = net > 0.05 ? 'up' : net < -0.05 ? 'down' : '';
  host.innerHTML =
    '<div class="fc-risk-net"><span>خالص سناریو ها</span><b class="' + ncls + '">' +
      (net > 0 ? '+' : '') + net.toFixed(2) + '٪</b></div>' +
    '<div class="fc-risk-bar"><i class="p" style="width:' + pw.toFixed(1) + '%"></i>' +
      '<i class="n" style="width:' + (100 - pw).toFixed(1) + '%"></i></div>' +
    '<div class="fc-risk-legend"><span class="up">مثبت <b>' + pos.toFixed(2) + '٪</b></span>' +
      '<span class="down">منفی <b>' + neg.toFixed(2) + '٪</b></span></div>' +
    '<div class="fc-risk-hint">روند پایه مدل: ' + (Number(res.base_drift_pct) > 0 ? '+' : '') +
      Number(res.base_drift_pct || 0).toFixed(2) + '٪ — روی این خالص سوار می شود.' +
      (unknown ? ' · ' + fmt(unknown) + ' جمله بدون برآورد.' : '') + '</div>';
}

function forecastPaint() {
  /* resolve the live rebuild first: everything below draws from it, and a fresh
     run has to drop the ghost in the same frame it clears the flag */
  FC.live = fcLiveModel();
  forecastRenderKpis();
  forecastRenderChart();
  forecastRenderSummary();
  forecastRenderBreakdown();
  forecastRenderRisk();
  forecastSyncDirty();
}

/* ---------- narrative ---------- */

/* the table follows the current dials and the current sentence list, so it can
   never contradict the chart (a removed sentence used to keep its old row) */
function fcNarrativeRows() {
  const res = FC.result || {};
  const byId = {};
  (res.scenarios || []).forEach(r => { if (r && r.id != null) byId[r.id] = r; });
  return FC.scenarios.map(sc => {
    const row = byId[sc.id] || {};
    const off = sc.enabled === false;
    const prob = off ? 0 : _fcProb(sc.probability);
    const impact = Number(row.impact_pct);
    const has = Number.isFinite(impact);
    const weight = has ? prob / 100 * impact : null;
    const c = has ? (impact > 0.05 ? 'up' : impact < -0.05 ? 'down' : 'mut') : '';
    const probTxt = off ? 'خارج' : fmt(Math.round(prob)) + '٪';
    const impTxt = has ? (impact > 0 ? '+' : '') + impact.toFixed(2) + '٪' : '—';
    const wTxt = has ? (weight > 0 ? '+' : '') + weight.toFixed(2) + '٪' : '—';
    return '<tr' + (off ? ' class="is-off"' : '') + '><td>' + esc(sc.label) + '</td><td>' + probTxt +
      '</td><td class="' + c + '">' + impTxt + '</td><td class="' + c + '">' + wTxt +
      '</td><td class="fc-why">' + esc(row.why || '') + '</td></tr>';
  }).join('');
}

/* update only the rows when the dials move, so the model text stays put */
function forecastSyncNarrativeTable() {
  const nar = $('forecast-narrative');
  if (!nar || !FC.result) return;
  const body = nar.querySelector('table.fc-table tbody');
  if (!body) return;
  const rows = fcNarrativeRows();
  body.innerHTML = rows;
  const table = body.closest('table');
  if (table) table.hidden = !rows;
}

function forecastRenderNarrative(placeholder) {
  const nar = $('forecast-narrative');
  if (!nar) return;
  const res = FC.result;
  if (!res) {
    nar.innerHTML = '<div class="empty">' + esc(placeholder || 'هنوز پیش بینی اجرا نشده است.') + '</div>';
    return;
  }
  const rows = fcNarrativeRows();
  nar.innerHTML =
    '<p class="fc-note">' + esc(res.narrative || '') + '</p>' +
    (rows ? '<table class="fc-table"><thead><tr><th>سناریو</th><th>احتمال</th><th>اثر اگر رخ دهد</th><th>سهم وزنی</th><th>دلیل</th></tr></thead><tbody>' +
      rows + '</tbody></table>' : '') +
    (res.invalidation ? '<p class="fc-note"><b>چه چیزی این تحلیل را باطل می کند؟</b> ' + esc(res.invalidation) + '</p>' : '') +
    '<p class="note">' + esc(res.notice || '') + '</p>';
  const modelNote = $('forecast-model-note');
  if (modelNote) modelNote.textContent = res.model ? 'مدل: ' + res.model : '';
}

function forecastSetStatus(text) {
  const el = $('forecast-status');
  if (el) el.textContent = text || '';
}

function forecastFinishButton(label) {
  const btn = $('forecast-run');
  if (!btn) return;
  const span = btn.querySelector('.fc-run-label');
  btn.disabled = false;
  if (span) span.textContent = label || 'اجرای پیش بینی';
  else btn.textContent = label || 'اجرای پیش بینی';
}

function forecastInvalidate(message, opts) {
  const keepResult = !!(opts && opts.keepResult) && !!FC.result;
  if (FC.timer) { clearInterval(FC.timer); FC.timer = null; FC.token += 1; }
  if (keepResult) {
    forecastSyncDirty();
    forecastRenderChart();
    forecastRenderKpis();
    forecastRenderSummary();
  } else {
    FC.result = null;
    FC.runSig = '';
    forecastFinishButton('اجرای پیش بینی');
    forecastRenderNarrative(message ||
      'برای دیدن مسیر، یک بار «اجرای پیش بینی» را بزن.');
    forecastPaint();
  }
  forecastSetStatus(keepResult ? 'تنظیمات عوض شد' : 'منتظر اجرا');
}

/* ---------- load + run ---------- */

async function forecastLoadContext() {
  if (!FC.symbol) return;
  try {
    const ctx = await get('/api/forecast/context?symbol=' + encodeURIComponent(FC.symbol));
    FC.context = ctx;
    FC.ctxSymbol = ctx.symbol;
    FC.maxScenarios = Number(ctx.max_scenarios) || 8;
    FC.scenarios = forecastEnsureScenarios(ctx.default_scenarios || [], FC.savedScenarios);
    FC.savedScenarios = null;
    forecastSave();
    const notice = ctx.notice || '';
    if ($('forecast-notice-text')) $('forecast-notice-text').textContent = notice;
    if ($('forecast-disclaimer')) $('forecast-disclaimer').textContent = notice;
    if ($('forecast-meta')) $('forecast-meta').innerHTML = forecastMetaHtml(ctx);
    FC.result = null;
    FC.runSig = '';
    FC.pinned = null;
    forecastRenderScenarios();
    forecastRenderNarrative('هنوز پیش بینی اجرا نشده است. پیچ ها را تنظیم کن و «اجرای پیش بینی» را بزن.');
    forecastPaint();
    forecastSetStatus('');
  } catch (e) {
    const chart = $('forecast-chart');
    if (chart) chart.innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    forecastSetStatus('خطا');
  }
}

async function forecastRun() {
  if (!FC.symbol) return;
  if (FC.timer) { clearInterval(FC.timer); FC.timer = null; }
  const active = FC.scenarios.filter(s => s.enabled !== false);
  if (!active.length) {
    forecastSetStatus('حداقل یکی از پیچ ها باید باز باشد');
    return;
  }
  const token = ++FC.token;
  const sig = forecastSignature();
  const btn = $('forecast-run');
  if (btn) { btn.disabled = true; btn.classList.remove('needs-run'); }
  forecastFinishButton('در حال تحلیل…');
  if (btn) btn.disabled = true;
  forecastSetStatus('در حال تحلیل… ممکن است تا دو دقیقه طول بکشد');
  try {
    const started = await postJson('/api/forecast/analyze', {
      symbol: FC.symbol, horizon: FC.horizon,
      scenarios: active.map(s => ({ id: s.id, label: s.label, probability: _fcProb(s.probability), custom: !!s.custom })),
    });
    const jobId = started.job_id;
    FC.pendingSig = sig;
    FC.timer = setInterval(async () => {
      if (token !== FC.token) return;
      try {
        const st = await get('/api/forecast/analyze/' + encodeURIComponent(jobId));
        if (token !== FC.token) return;
        if (st.status === 'done') {
          clearInterval(FC.timer); FC.timer = null;
          FC.result = st.result;
          FC.runSig = FC.pendingSig || sig;
          forecastFinishButton('اجرای دوباره');
          forecastRenderNarrative();
          forecastPaint();
          forecastSetStatus('تحلیل شد');
        } else if (st.status === 'error') {
          clearInterval(FC.timer); FC.timer = null;
          forecastFinishButton('اجرای پیش بینی');
          forecastSetStatus('خطا');
          forecastRenderNarrative('تحلیل انجام نشد: ' + (st.error || 'خطای نامشخص'));
        }
      } catch (e) {
        if (token !== FC.token) return;
        clearInterval(FC.timer); FC.timer = null;
        forecastFinishButton('اجرای پیش بینی');
        forecastSetStatus('خطا');
        forecastRenderNarrative('خطا در خواندن نتیجه: ' + e.message);
      }
    }, 2000);
  } catch (e) {
    forecastFinishButton('اجرای پیش بینی');
    forecastSetStatus('خطا');
    forecastRenderNarrative('خطا در شروع تحلیل: ' + e.message);
  }
}

/* ---------- presets, suggestions, comparison ---------- */

function forecastDefaultsById() {
  const out = {};
  ((FC.context && FC.context.default_scenarios) || []).forEach(d => { out[d.id] = _fcProb(d.probability); });
  return out;
}

function forecastPresetActive(name) {
  const host = $('forecast-presets');
  if (!host) return;
  host.querySelectorAll('button[data-preset]').forEach(b => {
    b.classList.toggle('on', b.dataset.preset === name);
  });
}

function forecastApplyPreset(name) {
  const dflt = forecastDefaultsById();
  const impacts = forecastImpacts();
  const hasSigns = Object.keys(impacts).length > 0;
  const put = (s, p) => { s.probability = _fcProb(p); s.enabled = true; };

  if (name === 'reset') {
    FC.scenarios = forecastEnsureScenarios((FC.context && FC.context.default_scenarios) || [],
      FC.scenarios.filter(s => s.custom));
  } else if (name === 'zero') {
    FC.scenarios.forEach(s => put(s, 0));
  } else if (name === 'realistic') {
    FC.scenarios.forEach(s => put(s, dflt[s.id] != null ? dflt[s.id] : 50));
  } else if (name === 'optimistic' || name === 'pessimistic') {
    const up = name === 'optimistic';
    FC.scenarios.forEach(s => {
      const impact = impacts[s.id];
      if (impact === undefined) {
        const base = dflt[s.id] != null ? dflt[s.id] : 50;
        put(s, Math.round(base * (up ? 0.5 : 1.5)));
      } else {
        put(s, (impact >= 0) === up ? 80 : 15);
      }
    });
  } else {
    return;
  }
  forecastPresetActive(name);
  forecastRenderScenarios();
  forecastTouch('پریست اعمال شد؛ مسیر پایین همان لحظه به روز شد.', { keepResult: true });
}

function forecastRenderChips() {
  const host = $('forecast-chips');
  if (!host) return;
  const have = new Set(FC.scenarios.map(s => s.label));
  const full = FC.scenarios.length >= (FC.maxScenarios || 8);
  const items = FC_IDEAS.filter(x => !have.has(x));
  host.innerHTML = (full || !items.length) ? '' :
    '<span class="fc-presets-label">پیشنهاد:</span>' +
    items.slice(0, 5).map(x =>
      '<button type="button" data-idea="' + esc(x) + '">+ ' + esc(x) + '</button>').join('');
}

function forecastAddScenario(label) {
  const text = String(label || '').trim();
  if (!text) { forecastSetStatus('متن سناریو را بنویس'); return; }
  if (FC.scenarios.length >= (FC.maxScenarios || 8)) {
    forecastSetStatus('سقف ' + fmt(FC.maxScenarios || 8) + ' سناریو');
    return;
  }
  FC.scenarios.push({
    id: 'custom_' + Date.now().toString(36), label: text.slice(0, 160),
    probability: 50, custom: true, enabled: true,
  });
  forecastPresetActive('');
  forecastRenderScenarios();
  forecastTouch('جمله تازه اضافه شد؛ برای دیدن مسیر تازه دوباره اجرا کن.');
}

function forecastTogglePin() {
  if (!FC.result && !FC.pinned) {
    forecastSetStatus('اول یک پیش بینی اجرا کن');
    return;
  }
  FC.pinned = FC.pinned ? null : JSON.parse(JSON.stringify(FC.result));
  forecastRenderChart();
  forecastSetStatus(FC.pinned ? 'نتیجه سنجاق شد؛ اجرای بعدی را با آن مقایسه کن' : 'سنجاق برداشته شد');
}

/* ---------- horizon ---------- */

function forecastSyncHorizonSeg() {
  const seg = $('forecast-horizon-seg');
  const sel = $('forecast-horizon');
  if (sel) sel.value = String(FC.horizon);
  if (!seg) return;
  seg.querySelectorAll('button[data-h]').forEach(b => {
    const on = Number(b.dataset.h) === Number(FC.horizon);
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

async function loadForecastView() {
  try {
    if (!FC.symbolsLoaded) {
      const d = await get('/api/symbols');
      const all = (d.symbols || []).map(s => s.symbol).filter(Boolean);
      const plain = (d.symbols || []).filter(s => !s.is_benchmark).map(s => s.symbol).filter(Boolean);
      const syms = plain.length ? plain : all;
      FC.allSymbols = all;
      const sel = $('forecast-symbol');
      if (sel) sel.innerHTML = syms.map(s => '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
      FC.symbolsLoaded = true;
      const saved = forecastSaved() || {};
      FC.symbol = syms.indexOf(saved.symbol) >= 0 ? saved.symbol : (syms[0] || '');
      FC.horizon = [5, 10, 20].indexOf(Number(saved.horizon)) >= 0 ? Number(saved.horizon) : 20;
      FC.savedScenarios = Array.isArray(saved.scenarios) ? saved.scenarios : null;
      if ([20, 60, 0].indexOf(Number(saved.range)) >= 0) FC.range = Number(saved.range);
      if (Array.isArray(saved.compare)) {
        FC.compare = saved.compare.map(String).filter(s => s && syms.indexOf(s) < 0).slice(0, FC_MAX_COMPARE);
      }
      if (saved.tools && typeof saved.tools === 'object') {
        ['band', 'proj', 'smooth', 'compare'].forEach(k => {
          if (typeof saved.tools[k] === 'boolean') FC.tools[k] = saved.tools[k];
        });
      }
      if (sel && FC.symbol) sel.value = FC.symbol;
      forecastSyncHorizonSeg();
      forecastSyncTools();
    }
    if (FC.symbol && !(FC.context && FC.ctxSymbol === FC.symbol)) await forecastLoadContext();
  } catch (e) {
    const chart = $('forecast-chart');
    if (chart) chart.innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    forecastSetStatus('خطا');
  }
}

function forecastSyncTools() {
  const host = $('forecast-chart-tools');
  if (!host) return;
  host.querySelectorAll('button[data-tool]').forEach(b => {
    const tool = b.dataset.tool;
    if (tool === 'pin') return;
    const on = !!FC.tools[tool];
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

/* ---------- wiring ---------- */

if ($('forecast-run')) $('forecast-run').addEventListener('click', forecastRun);

if ($('forecast-symbol')) $('forecast-symbol').addEventListener('change', () => {
  FC.symbol = $('forecast-symbol').value;
  FC.context = null;
  FC.ctxSymbol = '';
  FC.result = null;
  FC.pinned = null;
  forecastSave();
  forecastInvalidate('نماد عوض شد؛ پیش بینی تازه را اجرا کن.');
  forecastLoadContext();
});

if ($('forecast-horizon')) $('forecast-horizon').addEventListener('change', () => {
  FC.horizon = Number($('forecast-horizon').value) || 20;
  FC.pinned = null;
  forecastSyncHorizonSeg();
  forecastSave();
  forecastInvalidate('افق عوض شد؛ طول مسیر تازه با اجرای بعدی می آید.');
});

if ($('forecast-horizon-seg')) {
  $('forecast-horizon-seg').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-h]') : null;
    if (!btn) return;
    const sel = $('forecast-horizon');
    if (!sel) return;
    sel.value = String(Number(btn.dataset.h) || 20);
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  });
}

if ($('forecast-chart-tools')) {
  $('forecast-chart-tools').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-tool]') : null;
    if (!btn) return;
    if (btn.dataset.tool === 'pin') { forecastTogglePin(); return; }
    FC.tools[btn.dataset.tool] = !FC.tools[btn.dataset.tool];
    forecastSyncTools();
    forecastSave();
    forecastRenderChart();
  });
}

if ($('forecast-range-sel')) {
  $('forecast-range-sel').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-range]') : null;
    if (!btn) return;
    FC.range = Number(btn.dataset.range) || 0;
    forecastSave();
    forecastRenderChart();
  });
}

if ($('forecast-legend')) {
  $('forecast-legend').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-legend]') : null;
    if (!btn) return;
    const key = btn.dataset.legend;
    if (key === 'pin') { forecastTogglePin(); return; }
    if (key === 'hist') return;
    FC.tools[key] = !FC.tools[key];
    forecastSyncTools();
    forecastSave();
    forecastRenderChart();
  });
}

if ($('forecast-compare-add')) {
  $('forecast-compare-add').addEventListener('click', () => {
    const sel = $('forecast-compare-symbol');
    if (sel) forecastAddCompare(sel.value);
  });
}

if ($('forecast-compare-symbol')) {
  $('forecast-compare-symbol').addEventListener('change', () => {
    if (FC.compare.length >= FC_MAX_COMPARE) return;
    const sel = $('forecast-compare-symbol');
    if (sel && sel.value) forecastAddCompare(sel.value);
  });
}

if ($('forecast-compare-chips')) {
  $('forecast-compare-chips').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-remove]') : null;
    if (btn) forecastRemoveCompare(btn.dataset.remove);
  });
}

if ($('forecast-chart')) {
  $('forecast-chart').addEventListener('pointermove', forecastChartHover);
  $('forecast-chart').addEventListener('pointerdown', forecastChartHover);
  $('forecast-chart').addEventListener('pointerleave', forecastChartHoverOff);
  $('forecast-chart').addEventListener('keydown', forecastChartKey);
  $('forecast-chart').addEventListener('blur', () => { FC.hoverIdx = null; forecastChartHoverOff(); });
}

if ($('forecast-presets')) {
  $('forecast-presets').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-preset]') : null;
    if (btn) forecastApplyPreset(btn.dataset.preset);
  });
}

if ($('forecast-chips')) {
  $('forecast-chips').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('button[data-idea]') : null;
    if (btn) forecastAddScenario(btn.dataset.idea);
  });
}

if ($('forecast-add')) {
  $('forecast-add').addEventListener('click', () => {
    const input = $('forecast-new-label');
    const label = input ? input.value.trim() : '';
    forecastAddScenario(label);
    if (input && label) input.value = '';
  });
}

if ($('forecast-new-label')) {
  $('forecast-new-label').addEventListener('keydown', e => {
    if (e.key === 'Enter' && $('forecast-add')) { e.preventDefault(); $('forecast-add').click(); }
  });
}

if ($('forecast-scenarios')) {
  const host = $('forecast-scenarios');

  host.addEventListener('pointerdown', e => {
    const knob = e.target && e.target.closest ? e.target.closest('.fc-knob') : null;
    if (!knob) return;
    e.preventDefault();
    if (knob.setPointerCapture && e.pointerId != null) {
      try { knob.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    }
    FC.drag = { id: knob.dataset.id, el: knob };
    if (knob.focus) knob.focus({ preventScroll: true });
    forecastSetProb(knob.dataset.id, forecastKnobValue(e, knob));
  });

  host.addEventListener('pointermove', e => {
    if (!FC.drag) return;
    e.preventDefault();
    forecastSetProb(FC.drag.id, forecastKnobValue(e, FC.drag.el));
  });

  const endDrag = () => {
    if (!FC.drag) return;
    FC.drag = null;
    forecastSave();
  };
  host.addEventListener('pointerup', endDrag);
  host.addEventListener('pointercancel', endDrag);

  host.addEventListener('keydown', e => {
    const knob = e.target && e.target.closest ? e.target.closest('.fc-knob') : null;
    if (!knob) return;
    const sc = FC.scenarios.find(s => s.id === knob.dataset.id);
    if (!sc) return;
    const step = e.shiftKey ? 5 : 1;
    let next = _fcProb(sc.probability);
    if (e.key === 'ArrowUp' || e.key === 'ArrowRight') next += step;
    else if (e.key === 'ArrowDown' || e.key === 'ArrowLeft') next -= step;
    else if (e.key === 'PageUp') next += 10;
    else if (e.key === 'PageDown') next -= 10;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = 100;
    else return;
    e.preventDefault();
    forecastSetProb(knob.dataset.id, next);
  });

  host.addEventListener('wheel', e => {
    const knob = e.target && e.target.closest ? e.target.closest('.fc-knob') : null;
    if (!knob) return;
    e.preventDefault();
    const sc = FC.scenarios.find(s => s.id === knob.dataset.id);
    if (!sc) return;
    const step = e.shiftKey ? 5 : 1;
    forecastSetProb(knob.dataset.id, _fcProb(sc.probability) + (e.deltaY > 0 ? -step : step));
  }, { passive: false });

  host.addEventListener('change', e => {
    const el = e.target;
    if (el && el.classList && el.classList.contains('fc-on')) {
      forecastToggleScenario(el.dataset.id, el.checked);
    }
  });

  host.addEventListener('click', e => {
    const target = e.target;
    if (!target || !target.closest) return;
    const del = target.closest('.fc-del');
    if (del) {
      FC.scenarios = FC.scenarios.filter(s => s.id !== del.dataset.del);
      forecastRenderScenarios();
      forecastTouch('جمله حذف شد؛ سهمش از مسیر برداشته شد.', { keepResult: true });
      return;
    }
    const quick = target.closest('.fc-quick button[data-q]');
    if (quick) forecastSetProb(quick.dataset.id, quick.dataset.q);
  });
}
