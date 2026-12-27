/* ======================================================================
   My Forecast view — user probabilities drive the local LLM's scenario
   impacts. The chart path is the model's expected move, bounded server-side;
   the uncertainty band width comes from the symbol's historical volatility.
   Paper only. No buy or sell advice, no order path.
   ====================================================================== */

const FORECAST_KEY = 'tse-forecast-v1';
const FC = {
  symbolsLoaded: false, symbol: '', horizon: 20, scenarios: [], savedScenarios: null,
  context: null, ctxSymbol: '', result: null, timer: null, token: 0, maxScenarios: 8,
};

function forecastSaved() {
  try {
    const raw = localStorage.getItem(FORECAST_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (e) { return null; }
}

function forecastSave() {
  try {
    localStorage.setItem(FORECAST_KEY, JSON.stringify({
      symbol: FC.symbol, horizon: FC.horizon,
      scenarios: FC.scenarios.map(s => ({ id: s.id, label: s.label, probability: s.probability, custom: !!s.custom })),
    }));
  } catch (e) { /* storage unavailable: the tab still works */ }
}

function _fcProb(v) {
  const n = Number(v);
  return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : 50;
}

function forecastEnsureScenarios(defaults, saved) {
  const out = (defaults || []).map(d => {
    const hit = (saved || []).find(x => x && x.id === d.id);
    return { id: d.id, label: d.label, probability: _fcProb(hit ? hit.probability : d.probability), custom: false };
  });
  const room = Math.max(0, (FC.maxScenarios || 8) - out.length);
  (saved || []).filter(x => x && x.custom && x.label).slice(0, room).forEach((x, i) => {
    out.push({
      id: String(x.id || ('custom_' + (i + 1))),
      label: String(x.label).slice(0, 160),
      probability: _fcProb(x.probability),
      custom: true,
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

function forecastRenderScenarios() {
  const host = $('forecast-scenarios');
  if (!host) return;
  host.innerHTML = FC.scenarios.map(s => {
    const del = s.custom
      ? '<button class="fc-del" type="button" data-del="' + esc(s.id) + '" title="حذف این سناریو">×</button>' : '';
    return '<div class="fc-sc" data-id="' + esc(s.id) + '">' +
      '<div class="fc-sc-head">' +
        '<span class="fc-sc-label">' + esc(s.label) + '</span>' +
        '<span class="fc-sc-val" id="fc-val-' + esc(s.id) + '">' + fmt(_fcProb(s.probability)) + '٪</span>' + del +
      '</div>' +
      '<input type="range" class="fc-range" data-id="' + esc(s.id) + '" min="0" max="100" step="1" value="' + _fcProb(s.probability) + '" aria-label="' + esc(s.label) + '">' +
      '</div>';
  }).join('') || '<div class="empty">هیچ سناریویی تعریف نشده است.</div>';
  const note = $('forecast-scenario-note');
  if (note) note.textContent = 'حداکثر ' + (FC.maxScenarios || 8) + ' سناریو · ' + FC.scenarios.length + ' سناریوی فعال';
}

function _fcX(i, n, x0, x1) {
  if (n <= 1) return x0;
  return x0 + (x1 - x0) * i / (n - 1);
}

function forecastChartSvg() {
  const ctx = FC.context;
  if (!ctx || !Array.isArray(ctx.history) || !ctx.history.length) {
    return '<div class="empty">داده تاریخچه ای برای این نماد در دسترس نیست.</div>';
  }
  const W = 640, H = 240, L = 54, R = 14, T = 16, B = 26;
  const hist = ctx.history;
  const proj = FC.result && Array.isArray(FC.result.projection) ? FC.result.projection : [];
  const innerW = W - L - R, innerH = H - T - B;
  const histEndX = proj.length ? L + innerW * 0.62 : L + innerW;
  const vals = hist.map(p => Number(p.close)).filter(Number.isFinite);
  proj.forEach(p => { [p.expected, p.low, p.high].forEach(v => { if (Number.isFinite(Number(v))) vals.push(Number(v)); }); });
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) { lo = 0; hi = 1; }
  if (hi === lo) { hi = lo + Math.max(1, Math.abs(lo) * 0.02); }
  const pad = (hi - lo) * 0.08;
  lo -= pad; hi += pad;
  const y = v => T + innerH * (1 - (Number(v) - lo) / (hi - lo));
  const hx = hist.map((_, i) => _fcX(i, hist.length, L, histEndX));
  const histPts = hist.map((p, i) => hx[i].toFixed(1) + ',' + y(p.close).toFixed(1)).join(' ');

  let grid = '';
  for (let g = 0; g <= 3; g++) {
    const v = lo + (hi - lo) * g / 3;
    const gy = y(v);
    grid += '<line x1="' + L + '" y1="' + gy.toFixed(1) + '" x2="' + (W - R) + '" y2="' + gy.toFixed(1) + '" stroke="var(--line)" stroke-width="0.5" stroke-dasharray="2 4"/>';
    grid += '<text x="' + (L - 6) + '" y="' + (gy + 3).toFixed(1) + '" text-anchor="end" font-size="10" fill="var(--ink-2)">' + esc(fmt(Math.round(v))) + '</text>';
  }

  let band = '', projLine = '', labels = '';
  if (proj.length) {
    const startX = histEndX;
    const startY = y(hist[hist.length - 1].close);
    const px = proj.map((_, i) => _fcX(i + 1, proj.length + 1, L, L + innerW));
    const up = [startX.toFixed(1) + ',' + startY.toFixed(1)].concat(
      proj.map((p, i) => px[i].toFixed(1) + ',' + y(p.high).toFixed(1)));
    const dn = proj.map((p, i) => px[i].toFixed(1) + ',' + y(p.low).toFixed(1)).reverse();
    band = '<polygon points="' + up.concat(dn).join(' ') + '" fill="var(--ui-accent-2)" fill-opacity="0.18"/>';
    const pts = [startX.toFixed(1) + ',' + startY.toFixed(1)].concat(
      proj.map((p, i) => px[i].toFixed(1) + ',' + y(p.expected).toFixed(1)));
    projLine = '<polyline points="' + pts.join(' ') + '" fill="none" stroke="var(--ui-accent-2)" stroke-width="2" stroke-dasharray="5 4"/>';
    labels += '<line x1="' + startX.toFixed(1) + '" y1="' + T + '" x2="' + startX.toFixed(1) + '" y2="' + (H - B) + '" stroke="var(--line)" stroke-width="0.5" stroke-dasharray="3 3"/>';
    const last = proj[proj.length - 1];
    labels += '<text x="' + (L + innerW) + '" y="' + (H - 8) + '" text-anchor="end" font-size="10" fill="var(--ink-2)">' + esc(last.date || '') + '</text>';
  }
  labels += '<text x="' + L + '" y="' + (H - 8) + '" text-anchor="start" font-size="10" fill="var(--ink-2)">' + esc(hist[0].date || '') + '</text>';
  labels += '<text x="' + histEndX.toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" font-size="10" fill="var(--ink-2)">' + esc(hist[hist.length - 1].date || '') + '</text>';

  return '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="نمودار قیمت واقعی و مسیر مورد انتظار">' +
    grid + band +
    '<polyline points="' + histPts + '" fill="none" stroke="var(--accent)" stroke-width="2"/>' +
    projLine + labels + '</svg>';
}

function forecastResetResult(placeholder) {
  FC.result = null;
  const chart = $('forecast-chart');
  if (chart) { chart.classList.remove('fc-stale'); chart.innerHTML = forecastChartSvg(); }
  const sum = $('forecast-summary');
  if (sum) { sum.classList.remove('fc-stale'); sum.innerHTML = ''; }
  const nar = $('forecast-narrative');
  if (nar) nar.innerHTML = '<div class="empty">' + esc(placeholder || 'هنوز پیشبینی اجرا نشده است.') + '</div>';
  const modelNote = $('forecast-model-note');
  if (modelNote) modelNote.textContent = '';
  const chartNote = $('forecast-chart-note');
  if (chartNote) chartNote.textContent = FC.context && FC.context.as_of ? 'آخرین داده: ' + FC.context.as_of : '';
}

function forecastRenderResult() {
  const res = FC.result;
  if (!res) return;
  const chart = $('forecast-chart');
  if (chart) { chart.classList.remove('fc-stale'); chart.innerHTML = forecastChartSvg(); }
  const chartNote = $('forecast-chart-note');
  if (chartNote) chartNote.textContent = 'افق ' + res.horizon + ' جلسه · از ' + res.as_of;

  const cls = res.expected_pct > 0.05 ? 'up' : res.expected_pct < -0.05 ? 'down' : 'mut';
  const sign = res.expected_pct > 0 ? '+' : '';
  const conf = { low: 'کم', medium: 'متوسط', high: 'زیاد' }[res.confidence] || 'کم';
  const sum = $('forecast-summary');
  if (sum) {
    sum.innerHTML = '<div><span class="fc-big ' + cls + '">' + sign + res.expected_pct.toFixed(2) + '٪</span> ' +
      'تغییر مورد انتظار در ' + fmt(res.horizon) + ' جلسه</div>' +
      '<div class="note">روند پایه مدل: ' + (res.base_drift_pct > 0 ? '+' : '') + res.base_drift_pct.toFixed(2) +
      '٪ · اطمینان مدل: ' + conf + ' · مدل: ' + esc(res.model || '') + '</div>';
  }

  const rows = (res.scenarios || []).map(s => {
    const c = s.impact_pct > 0.05 ? 'up' : s.impact_pct < -0.05 ? 'down' : 'mut';
    return '<tr><td>' + esc(s.label) + '</td><td>' + fmt(Math.round(s.probability)) + '٪</td>' +
      '<td class="' + c + '">' + (s.impact_pct > 0 ? '+' : '') + s.impact_pct.toFixed(2) + '٪</td>' +
      '<td class="' + c + '">' + (s.weighted_pct > 0 ? '+' : '') + s.weighted_pct.toFixed(2) + '٪</td>' +
      '<td class="fc-why">' + esc(s.why || '') + '</td></tr>';
  }).join('');
  const nar = $('forecast-narrative');
  if (nar) {
    nar.innerHTML =
      '<p class="fc-note">' + esc(res.narrative || '') + '</p>' +
      (rows ? '<table class="fc-table"><thead><tr><th>سناریو</th><th>احتمال</th><th>اثر اگر رخ دهد</th><th>سهم وزنی</th><th>دلیل</th></tr></thead><tbody>' + rows + '</tbody></table>' : '') +
      (res.invalidation ? '<p class="fc-note"><b>چه چیزی این تحلیل را باطل می کند؟</b> ' + esc(res.invalidation) + '</p>' : '') +
      '<p class="note">' + esc(res.notice || '') + '</p>';
  }
  const modelNote = $('forecast-model-note');
  if (modelNote) modelNote.textContent = 'مدل: ' + (res.model || '');
}

function forecastSetStatus(text) {
  const el = $('forecast-status');
  if (el) el.textContent = text || '';
}

function forecastFinishButton(label) {
  const btn = $('forecast-run');
  if (btn) { btn.disabled = false; btn.textContent = label || 'اجرای پیشبینی'; }
}

function forecastInvalidate(message) {
  if (FC.timer) { clearInterval(FC.timer); FC.timer = null; }
  FC.token += 1;
  FC.result = null;
  forecastFinishButton('اجرای پیشبینی');
  forecastResetResult(message || 'سناریو ها تغییر کرد؛ برای دیدن مسیر تازه دوباره «اجرای پیشبینی» را بزن.');
  forecastSetStatus('منتظر اجرا');
}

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
    forecastRenderScenarios();
    forecastResetResult('هنوز پیشبینی اجرا نشده است. پیچ ها را تنظیم کن و «اجرای پیشبینی» را بزن.');
    forecastSetStatus('');
  } catch (e) {
    if ($('forecast-chart')) $('forecast-chart').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    forecastSetStatus('خطا');
  }
}

async function forecastRun() {
  if (!FC.symbol) return;
  if (FC.timer) { clearInterval(FC.timer); FC.timer = null; }
  const token = ++FC.token;
  const btn = $('forecast-run');
  if (btn) { btn.disabled = true; btn.textContent = 'در حال تحلیل…'; }
  forecastSetStatus('در حال تحلیل… ممکن است تا دو دقیقه طول بکشد');
  try {
    const started = await postJson('/api/forecast/analyze', {
      symbol: FC.symbol, horizon: FC.horizon,
      scenarios: FC.scenarios.map(s => ({ id: s.id, label: s.label, probability: _fcProb(s.probability), custom: !!s.custom })),
    });
    const jobId = started.job_id;
    FC.timer = setInterval(async () => {
      if (token !== FC.token) return;
      try {
        const st = await get('/api/forecast/analyze/' + encodeURIComponent(jobId));
        if (token !== FC.token) return;
        if (st.status === 'done') {
          clearInterval(FC.timer); FC.timer = null;
          FC.result = st.result;
          forecastRenderResult();
          forecastFinishButton('اجرای دوباره');
          forecastSetStatus('تحلیل شد');
        } else if (st.status === 'error') {
          clearInterval(FC.timer); FC.timer = null;
          forecastFinishButton('اجرای پیشبینی');
          forecastSetStatus('خطا');
          if ($('forecast-narrative')) {
            $('forecast-narrative').innerHTML = '<div class="err">' + esc(st.error || 'تحلیل انجام نشد') +
              ' <span class="note">نمودار قیمت واقعی همچنان قابل مشاهده است؛ می توانی دوباره تلاش کنی.</span></div>';
          }
        }
      } catch (e) {
        if (token !== FC.token) return;
        clearInterval(FC.timer); FC.timer = null;
        forecastFinishButton('اجرای پیشبینی');
        forecastSetStatus('خطا');
        if ($('forecast-narrative')) $('forecast-narrative').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
      }
    }, 2000);
  } catch (e) {
    forecastFinishButton('اجرای پیشبینی');
    forecastSetStatus('خطا');
    if ($('forecast-narrative')) $('forecast-narrative').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
  }
}

async function loadForecastView() {
  try {
    if (!FC.symbolsLoaded) {
      const d = await get('/api/symbols');
      const all = (d.symbols || []).map(s => s.symbol).filter(Boolean);
      const plain = (d.symbols || []).filter(s => !s.is_benchmark).map(s => s.symbol).filter(Boolean);
      const syms = plain.length ? plain : all;
      const sel = $('forecast-symbol');
      if (sel) sel.innerHTML = syms.map(s => '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
      FC.symbolsLoaded = true;
      const saved = forecastSaved() || {};
      FC.symbol = syms.indexOf(saved.symbol) >= 0 ? saved.symbol : (syms[0] || '');
      FC.horizon = [5, 10, 20].indexOf(Number(saved.horizon)) >= 0 ? Number(saved.horizon) : 20;
      FC.savedScenarios = Array.isArray(saved.scenarios) ? saved.scenarios : null;
      if (sel && FC.symbol) sel.value = FC.symbol;
      if ($('forecast-horizon')) $('forecast-horizon').value = String(FC.horizon);
    }
    if (FC.symbol && !(FC.context && FC.ctxSymbol === FC.symbol)) await forecastLoadContext();
  } catch (e) {
    if ($('forecast-chart')) $('forecast-chart').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    forecastSetStatus('خطا');
  }
}

if ($('forecast-run')) $('forecast-run').addEventListener('click', forecastRun);
if ($('forecast-symbol')) $('forecast-symbol').addEventListener('change', () => {
  FC.symbol = $('forecast-symbol').value;
  FC.context = null;
  FC.ctxSymbol = '';
  FC.result = null;
  forecastSave();
  forecastInvalidate('نماد عوض شد؛ پیشبینی تازه را اجرا کن.');
  forecastLoadContext();
});
if ($('forecast-horizon')) $('forecast-horizon').addEventListener('change', () => {
  FC.horizon = Number($('forecast-horizon').value) || 20;
  forecastSave();
  forecastInvalidate('افق عوض شد؛ برای دیدن مسیر تازه دوباره «اجرای پیشبینی» را بزن.');
});
if ($('forecast-add')) $('forecast-add').addEventListener('click', () => {
  const input = $('forecast-new-label');
  const label = input ? input.value.trim() : '';
  if (!label) { forecastSetStatus('متن سناریو را بنویس'); return; }
  if (FC.scenarios.length >= (FC.maxScenarios || 8)) {
    forecastSetStatus('حداکثر ' + (FC.maxScenarios || 8) + ' سناریو می شود');
    return;
  }
  FC.scenarios.push({ id: 'custom_' + Date.now().toString(36), label: label.slice(0, 160), probability: 50, custom: true });
  if (input) input.value = '';
  forecastSave();
  forecastRenderScenarios();
  forecastInvalidate('سناریوی تازه اضافه شد؛ برای دیدن مسیر تازه دوباره اجرا کن.');
});
if ($('forecast-new-label')) $('forecast-new-label').addEventListener('keydown', e => {
  if (e.key === 'Enter' && $('forecast-add')) { e.preventDefault(); $('forecast-add').click(); }
});
if ($('forecast-scenarios')) {
  $('forecast-scenarios').addEventListener('input', e => {
    const el = e.target;
    if (!el || !el.classList || !el.classList.contains('fc-range')) return;
    const sc = FC.scenarios.find(s => s.id === el.dataset.id);
    if (!sc) return;
    sc.probability = _fcProb(el.value);
    const badge = $('fc-val-' + el.dataset.id);
    if (badge) badge.textContent = fmt(sc.probability) + '٪';
    forecastSave();
    if (FC.result || FC.timer) forecastInvalidate('سناریو ها تغییر کرد؛ برای دیدن مسیر تازه دوباره «اجرای پیشبینی» را بزن.');
  });
  $('forecast-scenarios').addEventListener('click', e => {
    const btn = e.target && e.target.closest ? e.target.closest('.fc-del') : null;
    if (!btn) return;
    const id = btn.dataset.del;
    FC.scenarios = FC.scenarios.filter(s => s.id !== id);
    forecastSave();
    forecastRenderScenarios();
    forecastInvalidate('سناریو حذف شد؛ برای دیدن مسیر تازه دوباره اجرا کن.');
  });
}
