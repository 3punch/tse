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

function _faInt(v) {
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',') : null;
}

function _faPct(v) {
  const n = Number(v);
  return Number.isFinite(n) ? (n > 0 ? '+' : '') + n.toFixed(1) + '٪' : null;
}

function renderAnalysis(d) {
  const items = d.symbols || [];
  $('analysis-notice-text').textContent = d.notice || '';
  $('disclaimer').textContent = d.disclaimer || '';
  $('analysis-msg').textContent = d.as_of ? 'تاریخ داده: ' + d.as_of : '';
  $('freshness-badge').textContent = d.as_of ? 'داده: ' + d.as_of : 'داده: —';
  $('review-count').textContent = items.length + ' نماد';

  if (!items.length) {
    $('review-list').innerHTML = '';
    $('review-empty').style.display = '';
    $('review-empty').textContent = d.empty_message || '';
  } else {
    $('review-empty').style.display = 'none';
    $('review-list').innerHTML = items.map(s => {
      const ch = _faPct(s.change_pct);
      const val = _faInt(s.value_median_20);
      const facts = [];
      if (ch !== null) facts.push('تغییر اخیر <b>' + esc(ch) + '</b>');
      if (val !== null) facts.push('نقدینگی ۲۰ جلسه <b>' + esc(val) + ' میلیارد ریال</b>');
      if (s.horizon_sessions) facts.push('افق ' + esc(String(s.horizon_sessions)) + ' جلسه');
      const badges = String(s.reason || '').split(' · ').filter(Boolean).map(t =>
        '<span style="display:inline-block;font-size:11px;padding:2px 8px;' +
        'border:1px solid var(--ui-border);border-radius:10px;margin:4px 4px 0 0">' +
        esc(t) + '</span>').join('');
      const lowConf = s.confidence === 'low'
        ? '<span style="font-size:11px;margin-inline-start:8px">داده محدود</span>' : '';
      const notes = (s.warnings || []).map(w =>
        '<div class="note">' + esc(w) + '</div>').join('');
      return '<div class="review-card"><div class="review-body"><b>' +
        esc(s.symbol) + '</b>' + lowConf +
        '<div style="font-size:12px;margin-top:6px">' + facts.join(' · ') + '</div>' +
        '<div>' + badges + '</div>' + notes +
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

