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
