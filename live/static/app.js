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
  view: 'charts', range: 120, intraday: null, symbols: [], selected: null, detail: null,
  overview: null, league: null, sens: null, explain: null,
  lab: { items: null, audit: null }, leagueLog: false, lang: LANG,
};

const GOAL_PRESETS = {
  calm:       { risk: 'low',    score: 'easy',   limit: '3', liquidity: 'low' },
  balanced:   { risk: 'medium', score: 'normal', limit: '5', liquidity: 'medium' },
  responsive: { risk: 'high',   score: 'easy',   limit: '8', liquidity: 'high' },
};
const RISK_LABEL = { low: 'کم', medium: 'متوسط', high: 'بالا' };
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
    const detail = data.detail || (data.errors || []).join(' · ') || res.statusText;
    throw Object.assign(new Error(String(detail)), { data });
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
  if (name === 'charts') { loadSymbolsList(); loadOverview(); }
  if (name === 'market') {
    loadMarketSymbols(preferSymbol); loadMarketStatus(); loadScreener(); loadHeatmap();
    loadArbitrage(); loadIndex(); loadCrossAsset();
  }
  if (name === 'analysis') loadVisual();
  if (name === 'news') loadGlobalNews();
  if (name === 'features') loadFeatureView();
  if (name === 'notify') loadNotifyView();
  if (name === 'journal') loadJournalView();
  if (name === 'notes') loadNotesView();
  if (name === 'calendar') loadCalendarView();
  if (name === 'breadth') loadBreadthView();
}

/* ---------------- analysis ---------------- */
function applyGoalPreset() {
  const p = GOAL_PRESETS[$('goal').value] || GOAL_PRESETS.balanced;
  $('risk').value = p.risk;
  $('score-strictness').value = p.score;
  $('max-candidates').value = p.limit;
  $('liquidity-importance').value = p.liquidity;
  syncVisualFromLegacy();
}

function syncVisualFromLegacy() {
  for (const [a, b] of [['goal','vis-goal'], ['risk','vis-risk'],
                        ['score-strictness','vis-score'],
                        ['max-candidates','vis-limit'],
                        ['liquidity-importance','vis-liquidity'],
                        ['min-liquidity','vis-min-liquidity'],
                        ['cost-scenario','vis-cost']]) {
    if ($(a) && $(b)) $(b).value = $(a).value;
  }
}

function syncLegacyFromVisual() {
  for (const [a, b] of [['goal','vis-goal'], ['risk','vis-risk'],
                        ['score-strictness','vis-score'],
                        ['max-candidates','vis-limit'],
                        ['liquidity-importance','vis-liquidity'],
                        ['min-liquidity','vis-min-liquidity'],
                        ['cost-scenario','vis-cost']]) {
    if ($(a) && $(b)) $(a).value = $(b).value;
  }
}

function collectControls() {
  return {
    goal: $('goal').value, horizon: $('horizon').value, risk: $('risk').value,
    score: $('score-strictness').value,
    complete: $('complete-data-only').value,
    show_halted: $('show-halted').value,
    limit: $('max-candidates').value,
    liquidity: $('liquidity-importance').value,
    min_liquidity: $('min-liquidity').value,
    cost: $('cost-scenario').value,
    as_of: $('as-of').value || '',
    watchlist: $('watchlist').value.trim(),
  };
}

function profileControls() {
  return {
    goal: $('goal').value, horizon: $('horizon').value, risk: $('risk').value,
    score: $('score-strictness').value,
    complete: $('complete-data-only').value === 'true',
    show_halted: $('show-halted').value === 'true',
    limit: Number($('max-candidates').value),
    liquidity: $('liquidity-importance').value,
    min_liquidity: Number($('min-liquidity').value),
    cost: $('cost-scenario').value,
    as_of: $('as-of').value || null,
  };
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
    const c = d.controls || {};
    if (c.goal) $('goal').value = c.goal;
    if (c.horizon) $('horizon').value = c.horizon;
    if (c.risk) $('risk').value = c.risk;
    if (c.score) $('score-strictness').value = c.score;
    if (c.complete !== undefined) $('complete-data-only').value = String(c.complete);
    if (c.show_halted !== undefined) $('show-halted').value = String(c.show_halted);
    if (c.limit) $('max-candidates').value = String(c.limit);
    if (c.liquidity) $('liquidity-importance').value = c.liquidity;
    if (c.min_liquidity !== undefined) $('min-liquidity').value = String(c.min_liquidity);
    if (c.cost) $('cost-scenario').value = c.cost;
    if (c.as_of) $('as-of').value = c.as_of.slice(0, 4) + '-' + c.as_of.slice(4, 6) + '-' + c.as_of.slice(6, 8);
    return Boolean(d && d.controls);
  } catch (e) { return false; }
}

async function saveProfile() {
  const watchlist = $('watchlist').value.split(/[،,]/).map(s => s.trim()).filter(Boolean);
  try {
    const res = await fetch('/api/profile', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ watchlist, controls: profileControls() }),
    });
    const d = await res.json();
    if (res.ok) S.profile = d;
    $('analysis-msg').textContent = res.ok ? 'فهرست نماد ها ذخیره شد' : (d.errors || []).join(' · ');
  } catch (e) { $('analysis-msg').textContent = 'ذخیرهٔ فهرست نماد ها ممکن نشد'; }
}

function renderAnalysis(d) {
  $('analysis-notice-text').textContent = d.notice || '';
  $('disclaimer').textContent = d.disclaimer || '';
  $('analysis-msg').textContent = d.as_of ? 'تاریخ داده: ' + d.as_of : '';
  $('freshness-badge').textContent = d.as_of ? 'داده: ' + d.as_of : 'داده: —';
  $('review-count').textContent = d.symbols.length + ' نماد';

  if (!d.symbols.length) {
    $('review-list').innerHTML = '';
    $('review-empty').style.display = '';
    $('review-empty').textContent = d.empty_message || '';
  } else {
    $('review-empty').style.display = 'none';
    $('review-list').innerHTML = d.symbols.map((s, i) => {
      const notes = (s.warnings || []).map(w =>
        '<div class="note">' + esc(w) + '</div>').join('');
      return '<div class="review-card"><div class="review-body"><b>' +
        esc(s.symbol) + '</b><div>' + esc(s.reason) + '</div>' + notes +
        '</div></div>';
    }).join('');
  }

  const wi = d.what_if || {};
  $('whatif-setting').textContent = wi.alternative
    ? 'اگر تحمل ریسک «' + (RISK_LABEL[wi.alternative] || wi.alternative) + '» باشد' : '';
  $('whatif-entered').textContent = 'وارد فهرست: ' + ((wi.entered || []).join('، ') || 'هیچ');
  $('whatif-left').textContent = 'خارج از فهرست: ' + ((wi.left || []).join('، ') || 'هیچ');
  $('whatif-note').textContent = wi.note || '';
  $('conn').textContent = 'متصل';
}

const SKELETON = '<div class="skeleton"><i></i><i></i><i></i></div>';

async function loadAnalysis() {
  $('analysis-msg').textContent = 'در حال محاسبه…';
  $('review-list').innerHTML = SKELETON;
  try {
    renderAnalysis(await get('/api/analysis?' +
      new URLSearchParams(collectControls()).toString()));
  } catch (e) {
    $('analysis-msg').textContent = '';
    $('review-list').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
}

function exportAnalysis() {
  download('/api/export/analysis.csv?' + new URLSearchParams(collectControls()).toString());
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

/* ---------------- visual parameter lab ---------------- */
function visualParams() {
  return {
    goal: $('vis-goal').value, risk: $('vis-risk').value,
    score: $('vis-score').value, limit: $('vis-limit').value,
    liquidity: $('vis-liquidity').value,
    min_liquidity: $('vis-min-liquidity').value, cost: $('vis-cost').value,
  };
}

function renderVisual(d) {
  const items = d.items || [];
  $('vis-count').textContent = items.length
    ? fa(items.length) + ' نماد تحت بررسی · ' + fa(d.excluded_count || 0) + ' کنار گذاشته شده'
    : 'هیچ نماد های یافت نشد';
  $('vis-note').textContent = d.as_of ? 'تاریخ داده: ' + fa(d.as_of) : '';
  $('vis-result').innerHTML = items.length
    ? items.map(x => {
        const facts = [];
        if (Number.isFinite(x.change_pct)) {
          facts.push('تغییر مشاهدهشدهٔ روز: ' + pct(x.change_pct));
        }
        if (Number.isFinite(x.value_median_20)) {
          facts.push('ارزش معاملات ۲۰ روز: ' + fmt(x.value_median_20) + ' ریال');
        }
        return '<div class="vis-item"><div class="vis-head"><b>' + esc(x.symbol) +
          '</b></div>' +
          '<div class="vis-reason">' + esc(x.reason) + '</div>' +
          (facts.length ? '<div class="vis-facts">' + facts.map(f =>
            '<span>' + esc(f) + '</span>').join('') + '</div>' : '') +
          ((x.warnings || []).length
            ? '<div class="vis-warn">' + esc(x.warnings.join(' ')) + '</div>' : '') +
          '</div>';
      }).join('')
    : '<div class="empty">' + esc(d.notice || 'هیچ نماد های یافت نشد') + '</div>';
}

async function loadVisual() {
  $('vis-result').innerHTML = SKELETON;
  $('vis-count').textContent = 'در حال محاسبه…';
  try {
    renderVisual(await get('/api/lab/visual?' +
      new URLSearchParams(visualParams()).toString()));
  } catch (e) {
    $('vis-result').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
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
      : '<div class="err">' + esc(d.error || 'متن اعلامیه در دسترس نیست.') +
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
    if (!d.ok) throw new Error(d.error || 'تحلیل ممکن نشد');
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
    $('codal-empty').textContent = d.error || 'دریافت اخبار کدال ممکن نشد.';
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
    $('market-flow').innerHTML = '<div class="empty">' + esc(d.error || 'داده ای نیست') + '</div>';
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
    $('market-book').innerHTML = '<div class="empty">' + esc(d.error || 'داده ای نیست') + '</div>';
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
    $('market-holders').innerHTML = '<div class="empty">' + esc(d.error || 'داده ای نیست') + '</div>';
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
    $('indicators-note').textContent = d.ok ? fa((d.items || []).length) + ' روز' : (d.error || '');
    $('indicators-summary').innerHTML = d.ok ? [
      ['قیمت', fmt2(d.summary.close), ''],
      ['میانگین ۲۰ روزه', fmt2(d.summary.sma20), ''],
      ['RSI ۱۴', fmt2(d.summary.rsi14), ''],
      ['MACD', fmt2(d.summary.macd), ''],
    ].map(([l, v, s]) => '<div class="kpi"><div class="l">' + l +
      '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>').join('')
      : '<div class="err">' + esc(d.error || '') + '</div>';
    _lwcLine($('indicators-chart'), d.items || [], [
      { name: 'قیمت', field: 'close', color: css('--accent', '#6f92f5') },
      { name: 'میانگین ۲۰', field: 'sma20', color: css('--warn', '#b45309') },
    ], 'lwcIndicators');
  } catch (e) { $('indicators-note').textContent = e.message; }
}

async function loadIndex() {
  try {
    const d = await get('/api/bourse/index?days=120');
    $('index-note').textContent = d.ok && d.name ? d.name : (d.error || '');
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
  [$('horizon'), $('risk'), $('score-strictness'),
   $('complete-data-only'), $('show-halted'), $('max-candidates'),
   $('liquidity-importance')].forEach(el => el.addEventListener('change', () => {
    syncVisualFromLegacy(); loadAnalysis(); loadVisual();
  }));
  // The goal is a preset, not an independent filter: apply it before reloading
  // so choosing «آرام» actually changes risk, score, limit and liquidity.
  $('goal').addEventListener('change', () => {
    applyGoalPreset(); loadAnalysis(); loadVisual();
  });
  $('analyze-btn').addEventListener('click', loadAnalysis);
  $('save-watchlist').addEventListener('click', saveProfile);
  $('export-analysis').addEventListener('click', exportAnalysis);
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
  ['min-liquidity', 'cost-scenario', 'as-of'].forEach(id =>
    $(id).addEventListener('change', loadAnalysis));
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
  if ($('journal-qa-ask')) $('journal-qa-ask').addEventListener('click', journalQaAsk);
  $('market-symbol').addEventListener('change', loadMarketDetails);
  $('screener-run').addEventListener('click', loadScreener);
  $('watch-flow-run').addEventListener('click', loadWatchFlow);
  $('vis-run').addEventListener('click', () => { syncLegacyFromVisual(); loadVisual(); loadAnalysis(); });
  ['vis-goal','vis-risk','vis-score','vis-limit','vis-liquidity','vis-min-liquidity','vis-cost'].forEach(id =>
    $(id).addEventListener('change', () => {
      syncLegacyFromVisual(); loadVisual(); loadAnalysis();
    }));
  $('lab-example-json').addEventListener('click', () => loadExample('json'));
  $('lab-example-python').addEventListener('click', () => loadExample('python'));
  $('lab-validate').addEventListener('click', validateLab);
  $('lab-save').addEventListener('click', saveLab);
  $('lab-run').addEventListener('click', runLab);
  $('lab-kind').addEventListener('change', () => {
    $('lab-fmt').value = $('lab-kind').value === 'python' ? 'py' : 'json';
  });
  loadProfile().then(hasProfile => {
    if (!hasProfile) applyGoalPreset();
    syncVisualFromLegacy();
    loadAnalysis(); loadVisual();
  });
  loadOverview();
  // Charts is the first page now: populate the symbol picker and draw it on
  // first paint, not only after the user clicks the tab.
  if (S.view === 'charts') loadSymbolsList();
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
   1. Market Time Machine  2. Knowledge Graph  3. Codal Detective
   4. Excitement Radar & Bookmap  5. Bull vs Bear Debate & Pre-Mortem
   6. Behavioral Coach & Ghost Trades  7/8. Macro Simulator & Regime
   10. Safe Data Copilot (with Web Speech voice support)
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
      fillSymbolSelect('tm-symbol'),
      fillSymbolSelect('bookmap-symbol'),
      fillSymbolSelect('debate-symbol'),
    ]);
    _tmLoadDates();
  }

  /* ---- 1. Market Time Machine ---- */
  let _tmSession = null;
  let _tmTimer = null;

  function _tmStopPlay() {
    if (_tmTimer) { clearInterval(_tmTimer); _tmTimer = null; }
    if ($('tm-play-btn')) $('tm-play-btn').textContent = 'پخش خودکار';
  }

  async function _tmLoadDates() {
    const sym = ($('tm-symbol') && $('tm-symbol').value) || 'فولاد';
    const sel = $('tm-date');
    if (!sel) return;
    try {
      const d = await getJSON('/api/time-machine/sessions/' + encodeURIComponent(sym));
      const rows = d.sessions || [];
      sel.innerHTML = rows.map(s =>
        '<option value="' + esc(s.date) + '">' + esc(s.date) + ' (' + _num(s.change_pct, 1) + '%)</option>'
      ).join('') || '<option value="">داده ای نیست</option>';
    } catch (_) {
      sel.innerHTML = '<option value="">—</option>';
    }
  }

  function _tmRenderChart(bars, trades) {
    const svg = $('tm-chart');
    if (!svg || !bars || !bars.length) return;
    const W = 920, H = 220, pad = 22;
    const vals = bars.map(b => Number(b.close));
    const minP = Math.min(...vals), maxP = Math.max(...vals);
    const span = Math.max(1e-6, maxP - minP);
    const pts = bars.map((b, i) => {
      const x = pad + (i / Math.max(1, bars.length - 1)) * (W - 2 * pad);
      const y = H - pad - ((Number(b.close) - minP) / span) * (H - 2 * pad);
      return [x, y, b];
    });
    const pathD = pts.map((p, i) => (i === 0 ? 'M' : 'L') + p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');
    const dots = (trades || []).map(t => {
      const idx = Math.max(0, Math.min(pts.length - 1, (t.bar_index || 1) - 1));
      const p = pts[idx];
      const col = t.side === 'buy' ? '#22c55e' : '#ef4444';
      return '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="5" fill="' + col + '"></circle>';
    }).join('');
    svg.innerHTML =
      '<path d="' + pathD + '" fill="none" stroke="var(--accent, #38bdf8)" stroke-width="2.2"></path>' +
      dots +
      '<text x="' + (W - pad) + '" y="18" text-anchor="end" fill="currentColor" font-size="11">' +
      esc(bars[bars.length - 1].time) + ' · ' + _num(bars[bars.length - 1].close, 0) + '</text>';
  }

  function _tmRender(sess) {
    _tmSession = sess;
    if (!sess) return;
    if ($('tm-stage')) $('tm-stage').hidden = false;
    if ($('tm-status')) {
      $('tm-status').textContent = sess.display_symbol + ' · ' + sess.display_date +
        ' · کندل ' + noteFa(sess.cursor) + ' از ' + noteFa(sess.total_bars);
    }
    const p = sess.paper || {};
    if ($('tm-paper-stat')) {
      $('tm-paper-stat').textContent = 'سرمایه کاغذی: ' + _num(p.equity, 0) +
        ' | بازده: ' + _num(p.return_pct, 2) + '% (نگهداری ساده: ' + _num(p.buy_and_hold_pct, 2) + '%)';
    }
    _tmRenderChart(sess.bars || [], sess.trades || []);
    const nBox = $('tm-news-box');
    if (nBox) {
      const news = sess.news || [];
      nBox.innerHTML = news.length
        ? '<b>خبر های تا این لحظه:</b><ul>' + news.slice(-5).map(n =>
            '<li><span class="note">' + esc(String(n.posted_at || '').slice(11, 16)) + '</span> ' + esc(n.text) + '</li>'
          ).join('') + '</ul>'
        : '<p class="note">تا این لحظه خبری ثبت نشده است.</p>';
    }
    const sBox = $('tm-scorecard-box');
    if (sBox) {
      if (sess.scorecard) {
        const sc = sess.scorecard;
        sBox.innerHTML = '<div class="studio-preview"><b>کارنامه پایان جلسه</b><p>' +
          esc(sc.summary) + ' (اختلاف با نگهداری: ' + _num(sc.excess_vs_bh_pct, 2) + '%)</p></div>';
      } else {
        sBox.innerHTML = '';
      }
    }
    if (sess.finished) _tmStopPlay();
  }

  async function _tmStart(challenge) {
    _tmStopPlay();
    try {
      const d = await postJson('/api/time-machine/start', {
        symbol: ($('tm-symbol') && $('tm-symbol').value) || 'فولاد',
        session_date: ($('tm-date') && $('tm-date').value) || null,
        challenge: !!challenge,
      });
      _tmRender(d.session);
    } catch (e) {
      if ($('tm-status')) $('tm-status').textContent = e.message || 'خطا در شروع بازپخش';
    }
  }

  async function _tmStep(n) {
    if (!_tmSession) return;
    try {
      const d = await postJson('/api/time-machine/step', { session_id: _tmSession.id, steps: n || 1 });
      _tmRender(d.session);
    } catch (e) {
      _tmStopPlay();
      if ($('tm-status')) $('tm-status').textContent = e.message || 'خطا';
    }
  }

  async function _tmTrade(side) {
    if (!_tmSession) return;
    try {
      const d = await postJson('/api/time-machine/trade', {
        session_id: _tmSession.id, side, fraction: 1.0,
      });
      _tmRender(d.session);
    } catch (e) {
      if ($('tm-status')) $('tm-status').textContent = e.message || 'اقدام انجام نشد';
    }
  }

  async function _tmReveal() {
    if (!_tmSession) return;
    _tmStopPlay();
    try {
      const d = await postJson('/api/time-machine/reveal', { session_id: _tmSession.id });
      _tmRender(d.session);
    } catch (e) {
      if ($('tm-status')) $('tm-status').textContent = e.message || 'خطا';
    }
  }

  function _tmTogglePlay() {
    if (!_tmSession) return;
    if (_tmTimer) { _tmStopPlay(); return; }
    const ms = Number(($('tm-speed') && $('tm-speed').value) || 900);
    if ($('tm-play-btn')) $('tm-play-btn').textContent = 'توقف پخش';
    _tmTimer = setInterval(() => _tmStep(1), ms);
  }

  /* ---- 5b. Pre-Mortem & 6. Behavioral Coach ---- */
  async function _runPremortem() {
    const box = $('journal-premortem-box');
    if (!box) return;
    box.hidden = false;
    box.innerHTML = '<p class="note">در حال بررسی سناریو های شکست احتمالی…</p>';
    try {
      const d = await postJson('/api/journal/premortem', {
        symbol: ($('journal-symbol') && $('journal-symbol').value) || '',
        action: ($('journal-action') && $('journal-action').value) || 'watch',
        reason: ($('journal-reason') && $('journal-reason').value) || '',
      });
      box.innerHTML = '<div class="studio-preview"><b>' + esc(d.question) + '</b><ul>' +
        (d.scenarios || []).map(s => '<li>' + esc(s.title) + ' <span class="note">(' + esc(s.source) + ')</span></li>').join('') +
        '</ul></div>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'بررسی انجام نشد') + '</p>';
    }
  }

  async function _loadCoach() {
    const box = $('coach-box');
    if (!box) return;
    box.innerHTML = '<p class="note">در حال تحلیل DNA معامله گری…</p>';
    try {
      const d = await getJSON('/api/journal/coach');
      const cards = (d.dna || []).map(t =>
        '<div class="kpi"><span class="kpi-l">' + esc(t.label) + '</span>' +
        '<b class="kpi-v">' + esc(t.status) + '</b>' +
        '<span class="note">' + esc(t.detail) + '</span></div>'
      ).join('');
      const gt = d.ghost_trades || {};
      box.innerHTML = '<div class="dash-kpis">' + cards + '</div>' +
        '<div class="studio-preview" style="margin-top:10px"><b>معامله شبح (من واقعی در برابر من منضبط)</b><p>' +
        esc(gt.summary || '') + '</p></div>';
    } catch (e) {
      box.innerHTML = '<p class="note">' + esc(e.message || 'خطا در تحلیل رفتار') + '</p>';
    }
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
  on('tm-symbol', 'change', _tmLoadDates);
  on('tm-start-btn', 'click', () => _tmStart(false));
  on('tm-challenge-btn', 'click', () => _tmStart(true));
  on('tm-play-btn', 'click', _tmTogglePlay);
  on('tm-step-btn', 'click', () => _tmStep(1));
  on('tm-buy-btn', 'click', () => _tmTrade('buy'));
  on('tm-sell-btn', 'click', () => _tmTrade('sell'));
  on('tm-reveal-btn', 'click', _tmReveal);

  on('journal-premortem-btn', 'click', _runPremortem);
  on('coach-refresh-btn', 'click', _loadCoach);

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
/* ======================================================================
   Journal view — the user's own decisions, and what happened to them.
   Paper only. Nothing here calls a broker or writes an order.
   ====================================================================== */

const JRN = { actions: {}, tags: {}, loaded: false };

function journalEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const JOURNAL_VERDICT_FA = {
  not_conclusive: 'هنوز زود است',
  not_measurable: 'قابل اندازه گیری نیست',
  ahead_of_gold: 'جلوتر از طلا',
  behind_gold: 'عقب تر از طلا',
  even: 'برابر با طلا'
};

function journalPct(v, d) {
  if (v == null || Number.isNaN(v)) return '—';
  const sign = v > 0 ? '+' : '';
  return sign + Number(v).toFixed(d == null ? 2 : d) + '٪';
}

async function journalLoadSymbols() {
  const sel = $('journal-symbol');
  if (!sel) return;
  try {
    const d = await getJSON('/api/config');
    const syms = (d.universes && d.universes.stored) || (d.universes && d.universes.live) || [];
    sel.innerHTML = syms.map(s => '<option value="' + journalEsc(s) + '">' +
      journalEsc(s) + '</option>').join('');
  } catch (e) { /* the form still works with an empty select */ }
}

function journalToggleExit() {
  const action = $('journal-action').value;
  const wrap = $('journal-exit-wrap');
  // a watch or a refusal has no paper entry, so no exit price
  if (wrap) wrap.style.display = action === 'buy_paper' ? '' : 'none';
}

function journalRenderSummary(s) {
  const box = $('journal-summary');
  if (!box) return;
  if (!s) { box.innerHTML = '<p class="note">نتیجه ای نیست.</p>'; return; }
  const verdict = JOURNAL_VERDICT_FA[s.verdict] || s.verdict;
  const chip = $('journal-verdict');
  if (chip) chip.textContent = verdict;
  const counts = $('journal-counts');
  if (counts) {
    counts.textContent = s.entries + ' ثبت · ' + s.resolved + ' حل شده · ' + s.open + ' باز';
  }
  const rows = [
    ['میانگین بازده تصمیم ها', journalPct(s.mean_return_pct)],
    ['میانگین اختلاف با طلا', journalPct(s.mean_excess_pct)],
    ['جلوتر از طلا', s.beat_gold + ' تصمیم'],
    ['عقب تر از طلا', s.lost_to_gold + ' تصمیم'],
    ['شرط خروج نقض شده', s.conditions_broken + ' تصمیم']
  ];
  box.innerHTML = '<table class="kv"><tbody>' +
    rows.map(r => '<tr><th>' + r[0] + '</th><td class="num">' + r[1] + '</td></tr>').join('') +
    '</tbody></table>' +
    (s.conclusive ? '' : '<p class="note">زیر ' + s.min_for_conclusion +
      ' تصمیمِ حل شده، هیچ میانگینی معنا ندارد. این عدد فقط برای پیگیری است.</p>') +
    '<p class="note">' + journalEsc(s.notice || '') + '</p>';
}

function journalRenderItems(items) {
  const box = $('journal-items');
  if (!box) return;
  if (!items || !items.length) {
    box.innerHTML = '<p class="note">هنوز تصمیمی ثبت نشده. اولین تصمیمت را با دلیل بنویس — ' +
      'همان چیزی که بعداً می توانی بسنجی.</p>';
    return;
  }
  const statusFa = { open: 'باز', resolved: 'حل شده', unresolvable: 'قابل حل نیست' };
  box.innerHTML = '<table><thead><tr><th>تاریخ</th><th>نماد</th><th>نوع</th><th>انضباط</th>' +
    '<th>دلیل</th><th>ورود</th><th>خروج</th><th>بازده</th><th>MAE / MFE</th><th>نسبت به طلا</th>' +
    '<th>وضعیت</th><th></th></tr></thead><tbody>' +
    items.map(it => {
      const tag = it.discipline_tag || 'planned';
      const maeTxt = it.mae_pct == null ? '—' : journalPct(it.mae_pct, 1);
      const mfeTxt = it.mfe_pct == null ? '—' : journalPct(it.mfe_pct, 1);
      return '<tr>' +
      '<td>' + journalEsc((it.decided_at || '').slice(0, 10)) + '</td>' +
      '<td>' + journalEsc(it.symbol) + '</td>' +
      '<td>' + journalEsc(JRN.actions[it.action] || it.action) + '</td>' +
      '<td>' + journalEsc(JRN.tags[tag] || tag) + '</td>' +
      '<td class="reason">' + journalEsc(it.reason) + '</td>' +
      '<td class="num">' + (it.entry_price == null ? '—' : fmt(it.entry_price)) + '</td>' +
      '<td class="num">' + (it.exit_price == null ? '—' : fmt(it.exit_price)) + '</td>' +
      '<td class="num">' + journalPct(it.return_pct) + '</td>' +
      '<td class="num">' + maeTxt + ' / ' + mfeTxt + '</td>' +
      '<td class="num ' + (it.excess_pct == null ? '' : (it.excess_pct > 0 ? 'pos' : 'neg')) + '">' +
        journalPct(it.excess_pct) +
        // A capital increase inside the window changes the share count. The
        // return already accounts for it; saying so stops the user reading an
        // adjusted number as if it were a raw one.
        ((it.capital_actions_in_window || []).length
          ? '<span class="ca-tag" title="' +
            journalEsc(it.capital_actions_in_window.map(c => c.session + ' · ' + c.label_fa).join(' | ')) +
            '">افزایش سرمایه</span>'
          : '') +
        '</td>' +
      '<td>' + journalEsc(statusFa[it.status] || it.status) +
        (it.condition_broken ? '<br><span class="note">شرط خروج نقض شد</span>' : '') + '</td>' +
      '<td>' +
        (it.status === 'resolved'
          ? '<button class="btn btn-sm" data-replay-journal="' + journalEsc(it.id) + '">بازپخش</button> '
          : '') +
        '<button class="btn btn-sm" data-del-journal="' + journalEsc(it.id) + '">حذف</button></td>' +
      '</tr>';
    }).join('') + '</tbody></table>' +
    '<p class="note">بازده نسبت به طلا سنجیده می شود. سودی که از طلا عقب بماند اینجا باخت است.</p>';
  box.querySelectorAll('[data-replay-journal]').forEach(b => {
    b.onclick = () => journalReplay(b.dataset.replayJournal);
  });
  box.querySelectorAll('[data-del-journal]').forEach(b => {
    b.onclick = async () => {
      try {
        await fetch('/api/journal/' + encodeURIComponent(b.dataset.delJournal),
                    { method: 'DELETE' });
        await journalLoad();
      } catch (e) { /* the refresh below is the source of truth */ }
    };
  });
}

async function journalAnalyticsLoad() {
  const box = $('journal-analytics-box');
  if (!box) return;
  try {
    const d = await getJSON('/api/journal/analytics');
    const tilt = d.tiltmeter || {};
    const wi = d.what_if || {};
    const cf = d.coin_flip || {};
    const ex = d.excursion || {};
    if ($('journal-tilt-badge')) {
      $('journal-tilt-badge').textContent = (tilt.label || '') +
        (tilt.score != null ? ' · ' + fmt2(tilt.score) + '٪' : '');
    }
    const rows = [
      ['امتیاز انضباط', tilt.score != null ? fmt2(tilt.score) + '٪ (' + (tilt.label || '') + ')' : '—'],
      ['میانگین MAE / MFE', (ex.mean_mae_pct != null ? journalPct(ex.mean_mae_pct) : '—') + ' / ' + (ex.mean_mfe_pct != null ? journalPct(ex.mean_mfe_pct) : '—')],
      ['What-If (حذف تصمیم های خارج از برنامه)', wi.delta_excess_pct != null ? journalPct(wi.disciplined_mean_excess_pct) + ' (تفاوت: ' + journalPct(wi.delta_excess_pct) + ')' : 'داده کافی نیست'],
      ['آزمون شانس (ورود تصادفی)', cf.ready ? ('میانگین تصادفی ' + journalPct(cf.random_mean_excess_pct) + ' · صدک شما: ' + fmt2(cf.percentile) + '٪') : (cf.message || 'داده کافی نیست')],
    ];
    const tagRows = (tilt.by_tag || []).map(t =>
      '<tr><td>' + journalEsc(t.label) + '</td><td class="num">' + t.count + '</td>' +
      '<td class="num">' + journalPct(t.mean_return_pct) + '</td>' +
      '<td class="num">' + journalPct(t.mean_excess_pct) + '</td></tr>'
    ).join('');
    box.innerHTML = '<table class="kv"><tbody>' +
      rows.map(r => '<tr><th>' + journalEsc(r[0]) + '</th><td class="num">' + journalEsc(r[1]) + '</td></tr>').join('') +
      '</tbody></table>' +
      (tagRows ? '<table style="margin-top:10px"><thead><tr><th>برچسب</th><th>تعداد</th><th>بازده</th><th>نسبت به طلا</th></tr></thead><tbody>' + tagRows + '</tbody></table>' : '') +
      '<p class="note">' + journalEsc(cf.message || d.notice || '') + '</p>';
  } catch (e) {
    box.innerHTML = '<p class="note">تحلیل انضباط خوانده نشد.</p>';
  }
}

async function journalReplay(id) {
  const box = $('journal-replay-box');
  if (!box || !id) return;
  box.innerHTML = '<p class="note">در حال بارگذاری بازپخش…</p>';
  try {
    const d = await getJSON('/api/journal/replay/' + encodeURIComponent(id));
    if (!d.ok || !(d.bars || []).length) {
      box.innerHTML = '<p class="note">' + journalEsc(d.error || 'داده ای نیست') + '</p>';
      return;
    }
    const en = d.entry || {};
    const bars = d.bars || [];
    if ($('journal-replay-note')) {
      $('journal-replay-note').textContent = (en.symbol || '') + ' · ' + (en.entry_session || '') + ' تا ' + (en.exit_session || '');
    }
    const vals = bars.map(b => b.close);
    if (en.exit_condition != null) vals.push(Number(en.exit_condition));
    let lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    if (lo === hi) { lo -= 1; hi += 1; }
    const W = 680, H = 200, pad = 22, n = bars.length;
    const xAt = i => pad + (i / Math.max(1, n - 1)) * (W - 2 * pad);
    const yAt = v => H - pad - ((v - lo) / (hi - lo)) * (H - 2 * pad);
    const line = bars.map((b, i) => (i === 0 ? 'M' : 'L') + xAt(i).toFixed(1) + ',' + yAt(b.close).toFixed(1)).join(' ');
    const iEntry = bars.findIndex(b => b.session === en.entry_session);
    const iExit = bars.findIndex(b => b.session === en.exit_session);
    const condLine = en.exit_condition != null
      ? '<line x1="' + pad + '" y1="' + yAt(en.exit_condition).toFixed(1) + '" x2="' + (W - pad) + '" y2="' + yAt(en.exit_condition).toFixed(1) + '" stroke="#e05252" stroke-dasharray="4 4"/>'
      : '';
    const dot = (idx, color) => idx >= 0
      ? '<circle cx="' + xAt(idx).toFixed(1) + '" cy="' + yAt(bars[idx].close).toFixed(1) + '" r="5" fill="' + color + '"/>'
      : '';
    const evs = (d.events || []).map(ev =>
      '<li><b>' + journalEsc(ev.date) + '</b> — ' + journalEsc(ev.title) + '</li>'
    ).join('');
    box.innerHTML =
      '<div class="note"><b>دلیل:</b> ' + journalEsc(en.reason || '') +
      ' · <b>تگ:</b> ' + journalEsc(en.discipline_label || '') +
      ' · <b>MAE:</b> ' + journalPct(en.mae_pct) +
      ' · <b>MFE:</b> ' + journalPct(en.mfe_pct) + '</div>' +
      '<svg viewBox="0 0 ' + W + ' ' + H + '" style="width:100%;height:auto;margin-top:8px">' +
      condLine + '<path d="' + line + '" fill="none" stroke="#6f92f5" stroke-width="2"/>' +
      dot(iEntry, '#42c6b0') + dot(iExit, '#e0a91b') + '</svg>' +
      (evs ? '<ul class="note" style="margin-top:6px">' + evs + '</ul>' : '<p class="note">رویداد خبری هم زمانی ثبت نشده است.</p>');
  } catch (e) {
    box.innerHTML = '<p class="note">' + journalEsc(e.message) + '</p>';
  }
}

async function journalQaAsk() {
  const input = $('journal-qa-input');
  const box = $('journal-qa-answer');
  const eng = $('journal-qa-engine');
  if (!input || !box) return;
  const q = input.value.trim();
  if (!q) { box.innerHTML = '<p class="note">سؤال را بنویس.</p>'; return; }
  box.innerHTML = '<p class="note">در حال بررسی ژورنال…</p>';
  try {
    const d = await postJson('/api/journal/qa', { question: q });
    if (eng) eng.textContent = d.engine === 'llm' ? 'مدل محلی' : 'تحلیل قطعی';
    box.innerHTML = '<div style="white-space:pre-line">' + journalEsc(d.answer || '') + '</div>';
  } catch (e) {
    box.innerHTML = '<p class="note">' + journalEsc(e.message) + '</p>';
  }
}

async function journalLoad() {
  try {
    const d = await getJSON('/api/journal');
    JRN.actions = d.actions || {};
    JRN.tags = d.discipline_tags || {};
    JRN.loaded = true;
    journalRenderSummary(d.summary);
    journalRenderItems(d.items);
    const deg = $('journal-degraded');
    if (deg) {
      deg.textContent = d.degraded
        ? 'فایل ژورنال خوانده نشد؛ نسخهٔ خالی نشان داده می شود.'
        : '';
    }
    const nt = $('journal-notice-text');
    if (nt && d.notice) nt.textContent = d.notice;
    journalAnalyticsLoad();
  } catch (e) {
    const box = $('journal-items');
    if (box) box.innerHTML = '<p class="note">ژورنال خوانده نشد.</p>';
  }
}

async function journalSave() {
  const msg = $('journal-form-msg');
  const action = $('journal-action').value;
  const payload = {
    symbol: $('journal-symbol').value,
    action: action,
    reason: $('journal-reason').value,
    horizon_sessions: Number($('journal-horizon').value),
    discipline_tag: ($('journal-tag') || {}).value || 'planned'
  };
  if (action === 'buy_paper') {
    const v = parseFloat($('journal-exit').value);
    if (!Number.isFinite(v) || v <= 0) {
      if (msg) msg.innerHTML = '<p class="note">برای خرید کاغذی، شرط خروج لازم است.</p>';
      return;
    }
    payload.exit_condition = v;
  }
  try {
    const res = await fetch('/api/journal', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || 'خطا در ثبت');
    if (msg) msg.innerHTML = '<p class="note">ثبت شد.</p>';
    $('journal-reason').value = '';
    $('journal-exit').value = '';
    await journalLoad();
  } catch (e) {
    if (msg) msg.innerHTML = '<p class="note">' + journalEsc(e.message) + '</p>';
  }
}

async function journalResolve() {
  const msg = $('journal-form-msg');
  try {
    await fetch('/api/journal/resolve', { method: 'POST' });
    await journalLoad();
    if (msg) msg.innerHTML = '<p class="note">نتیجه ها به روز شد.</p>';
  } catch (e) {
    if (msg) msg.innerHTML = '<p class="note">به روزرسانی انجام نشد.</p>';
  }
}

async function loadJournalView() {
  await journalLoadSymbols();
  journalToggleExit();
  await journalLoad();
}

(function journalWire() {
  const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
  on('journal-action', 'change', journalToggleExit);
  on('journal-save', 'click', journalSave);
  on('journal-resolve', 'click', journalResolve);
})();

/* ---------------- print everything ---------------- */
const PRINT_VIEWS = ['charts', 'features', 'market', 'notify', 'journal',
                     'notes', 'analysis', 'news', 'calendar', 'breadth'];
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
    } else if (scope === 'decision') {
      const d = await getJSON('/api/journal');
      list = ((d.items || []).slice(0, 120)).map(e => ({
        value: e.id, label: sentenceCut(e.reason || e.symbol || e.id, 70)
      }));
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
    if (msg) msg.textContent = editing ? 'بهروز شد.' : 'ذخیره شد.';
    noteClearForm();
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

/* A horizon in sessions is how the journal stores a decision, but the thing a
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
