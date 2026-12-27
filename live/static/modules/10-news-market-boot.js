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
  $('market-symbol').addEventListener('change', loadMarketDetails);
  $('screener-run').addEventListener('click', loadScreener);
  $('watch-flow-run').addEventListener('click', loadWatchFlow);
  $('vis-run').addEventListener('click', () => { syncLegacyFromVisual(); loadVisual(); loadAnalysis(); });
  if ($('vis-more-btn')) $('vis-more-btn').addEventListener('click', () => {
    const extra = document.querySelectorAll('.vis-extra');
    const show = extra.length && extra[0].hidden;
    extra.forEach(el => { el.hidden = !show; });
    $('vis-more-btn').textContent = show ? 'گزینه های کمتر' : 'گزینه های بیشتر';
  });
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

