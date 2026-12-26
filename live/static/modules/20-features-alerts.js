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

