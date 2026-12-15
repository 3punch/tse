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

