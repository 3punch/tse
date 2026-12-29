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
