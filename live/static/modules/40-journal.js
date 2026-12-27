/* ======================================================================
   Journal view — the user's own decisions («قبل از تصمیم»), recorded before
   acting and scored later against their own stated reason and exit rule.
   Paper only. No gold comparison, no money amount, no signal, and nothing
   here calls a broker or writes an order.
   ====================================================================== */

const JRN = { actions: {}, tags: {}, loaded: false, items: [] };

function journalEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const JOURNAL_VERDICT_FA = {
  not_conclusive: 'هنوز زود است',
  not_measurable: 'قابل اندازه گیری نیست',
  positive: 'میانگین نتیجه ها مثبت',
  negative: 'میانگین نتیجه ها منفی',
  even: 'تقریباً صفر'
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
    ['میانگین نتیجهٔ تصمیم های متعهد', journalPct(s.mean_return_pct)],
    ['نتیجهٔ مثبت', (s.positive_count || 0) + ' تصمیم'],
    ['نتیجهٔ منفی', (s.negative_count || 0) + ' تصمیم'],
    ['میانگین حرکت نماد', journalPct(s.mean_symbol_return_pct)],
    ['شرط خروج نقض شده', s.conditions_broken + ' تصمیم']
  ];
  box.innerHTML = '<table class="kv"><tbody>' +
    rows.map(r => '<tr><th>' + r[0] + '</th><td class="num">' + r[1] + '</td></tr>').join('') +
    '</tbody></table>' +
    (s.conclusive ? '' : '<p class="note">زیر ' + s.min_for_conclusion +
      ' تصمیمِ متعهدِ حل شده، هیچ میانگینی معنا ندارد. این عدد فقط برای پیگیری است.</p>') +
    '<p class="note">' + journalEsc(s.notice || '') + '</p>';
}

function journalRenderItems(items) {
  JRN.items = items || [];
  const box = $('journal-items');
  if (!box) return;
  if (!items || !items.length) {
    box.innerHTML = '<p class="note">هنوز تصمیمی ثبت نشده. اولین تصمیمت را با دلیل بنویس — ' +
      'همان چیزی که بعداً می توانی بسنجی.</p>';
    return;
  }
  const statusFa = { open: 'باز', resolved: 'حل شده', unresolvable: 'قابل حل نیست' };
  box.innerHTML = '<table><thead><tr><th>تاریخ</th><th>نماد</th><th>نوع</th><th>انضباط</th>' +
    '<th>دلیل</th><th>ورود</th><th>خروج</th><th>نتیجهٔ تصمیم</th><th>MAE / MFE نماد</th><th>حرکت نماد</th>' +
    '<th>وضعیت</th><th></th></tr></thead><tbody>' +
    items.map(it => {
      const tag = it.discipline_tag || 'planned';
      const maeTxt = it.mae_pct == null ? '—' : journalPct(it.mae_pct, 1);
      const mfeTxt = it.mfe_pct == null ? '—' : journalPct(it.mfe_pct, 1);
      // Legacy rows resolved before the sign fix have no symbol move stored:
      // their return_pct WAS the symbol move, so derive it until the next
      // resolve backfills it server-side.
      const symRet = it.symbol_return_pct != null ? it.symbol_return_pct
        : (it.action === 'avoid' && it.return_pct != null ? -it.return_pct : it.return_pct);
      return '<tr>' +
      '<td>' + journalEsc((it.decided_at || '').slice(0, 10)) + '</td>' +
      '<td>' + journalEsc(it.symbol) + '</td>' +
      '<td>' + journalEsc(JRN.actions[it.action] || it.action) + '</td>' +
      '<td>' + journalEsc(JRN.tags[tag] || tag) + '</td>' +
      '<td class="reason">' + journalEsc(it.reason) + '</td>' +
      '<td class="num">' + (it.entry_price == null ? '—' : fmt(it.entry_price)) + '</td>' +
      '<td class="num">' + (it.exit_price == null ? '—' : fmt(it.exit_price)) + '</td>' +
      '<td class="num ' + (it.return_pct == null ? '' : (it.return_pct > 0 ? 'pos' : 'neg')) + '">' +
        journalPct(it.return_pct) + '</td>' +
      '<td class="num">' + maeTxt + ' / ' + mfeTxt + '</td>' +
      '<td class="num ' + (symRet == null ? '' : (symRet > 0 ? 'pos' : 'neg')) + '">' +
        journalPct(symRet) +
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
    '<p class="note">«نتیجهٔ تصمیم» با نیت خودت سنجیده می شود: رد کردنِ یک سهم ریزشی نتیجهٔ مثبت است و رد کردنِ یک سهم صعودی، از دست دادن. «حرکت نماد» جدا نشان داده شده تا ببینی سهم چه کرد، فارغ از تصمیم تو.</p>';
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
    const ex = d.excursion || {};
    if ($('journal-tilt-badge')) {
      $('journal-tilt-badge').textContent = (tilt.label || '') +
        (tilt.score != null ? ' · ' + fmt2(tilt.score) + '٪' : '');
    }
    const rows = [
      ['امتیاز انضباط', tilt.score != null ? fmt2(tilt.score) + '٪ (' + (tilt.label || '') + ')' : '—'],
      ['میانگین MAE / MFE نماد', (ex.mean_mae_pct != null ? journalPct(ex.mean_mae_pct) : '—') + ' / ' + (ex.mean_mfe_pct != null ? journalPct(ex.mean_mfe_pct) : '—')],
      ['What-If (حذف تصمیم های خارج از برنامه)', wi.delta_return_pct != null ? journalPct(wi.disciplined_mean_return_pct) + ' (تفاوت: ' + journalPct(wi.delta_return_pct) + ')' : 'داده کافی نیست'],
    ];
    const tagRows = (tilt.by_tag || []).map(t =>
      '<tr><td>' + journalEsc(t.label) + '</td><td class="num">' + t.count + '</td>' +
      '<td class="num">' + journalPct(t.mean_return_pct) + '</td></tr>'
    ).join('');
    box.innerHTML = '<table class="kv"><tbody>' +
      rows.map(r => '<tr><th>' + journalEsc(r[0]) + '</th><td class="num">' + journalEsc(r[1]) + '</td></tr>').join('') +
      '</tbody></table>' +
      (tagRows ? '<table style="margin-top:10px"><thead><tr><th>حالت ذهنی</th><th>تعداد</th><th>میانگین نتیجه</th></tr></thead><tbody>' + tagRows + '</tbody></table>' : '') +
      '<p class="note">' + journalEsc(d.notice || '') + '</p>';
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

/* «قبل از تصمیم»: mirror of the user's own history for the draft being
   written right now. Purely from already-loaded journal rows — no call,
   no prediction, no signal. At most two warnings; it never blocks. */
function journalPrecheck() {
  const box = $('journal-precheck');
  if (!box) return;
  const items = JRN.items || [];
  const sym = (($('journal-symbol') || {}).value || '');
  const action = (($('journal-action') || {}).value || 'watch');
  const tag = (($('journal-tag') || {}).value || 'planned');
  const reason = ((($('journal-reason') || {}).value) || '').trim();
  const warns = [];
  const notes = [];
  const resolved = items.filter(it => it.status === 'resolved' && it.return_pct != null);

  if (action === 'buy_paper') {
    const v = parseFloat((($('journal-exit') || {}).value));
    if (!Number.isFinite(v) || v <= 0) {
      warns.push('برای خرید کاغذی شرط خروج نداری؛ قیمتی بنویس که اگر پایین تر رفت، تصمیم باطل است.');
    }
  }
  const openSame = items.find(it => it.status === 'open' && it.symbol === sym);
  if (openSame) {
    warns.push('برای «' + sym + '» یک تصمیم باز از ' +
      String(openSame.decided_at || '').slice(0, 10) + ' داری؛ پیش از ثبت تازه، اول آن را مرور کن.');
  }
  const sameTag = resolved.filter(it => (it.discipline_tag || 'planned') === tag);
  if (sameTag.length >= 1 && tag !== 'planned') {
    const mean = sameTag.reduce((a, b) => a + Number(b.return_pct), 0) / sameTag.length;
    const txt = 'قبلاً ' + sameTag.length + ' تصمیم با حالت «' + (JRN.tags[tag] || tag) +
      '» گرفتی؛ میانگین نتیجه ات ' + journalPct(mean) + ' بوده.';
    if (mean < 0) warns.push(txt); else notes.push(txt);
  } else if (tag === 'planned' && sameTag.length >= 3) {
    const mean = sameTag.reduce((a, b) => a + Number(b.return_pct), 0) / sameTag.length;
    notes.push('تصمیم های طبق برنامه ات (' + sameTag.length + ' مورد) میانگین نتیجهٔ ' + journalPct(mean) + ' داشته اند.');
  }
  if (reason.length > 0 && reason.length < 10) {
    notes.push('دلیلت کوتاه است؛ چیزی بنویس که هفتهٔ بعد هم بشود سنجیدش.');
  }

  let html = '';
  warns.slice(0, 2).forEach(w => {
    html += '<div class="hero-note info" style="margin:0 0 8px"><b>از سابقهٔ خودت:</b> ' + journalEsc(w) + '</div>';
  });
  notes.slice(0, warns.length ? 1 : 2).forEach(n => {
    html += '<p class="note">' + journalEsc(n) + '</p>';
  });
  if (!html) {
    html = items.length
      ? '<p class="note">در این وضعیت سابقهٔ هشداردهنده ای از خودت نداری. دلیل و شرط خروج را بنویس و ثبت کن.</p>'
      : '<p class="note">هنوز تاریخی نداری؛ اولین تصمیم را با دلیل و شرط خروج ثبت کن تا دفعهٔ بعد سابقه ات جلوی چشمت باشد.</p>';
  }
  box.innerHTML = html;
}

async function journalLoad() {
  try {
    const d = await getJSON('/api/journal');
    JRN.actions = d.actions || {};
    JRN.tags = d.discipline_tags || {};
    JRN.loaded = true;
    journalRenderSummary(d.summary);
    journalRenderItems(d.items);
    journalPrecheck();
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
  on('journal-action', 'change', () => { journalToggleExit(); journalPrecheck(); });
  on('journal-symbol', 'change', journalPrecheck);
  on('journal-tag', 'change', journalPrecheck);
  on('journal-exit', 'input', journalPrecheck);
  on('journal-reason', 'input', journalPrecheck);
  on('journal-save', 'click', journalSave);
  on('journal-resolve', 'click', journalResolve);
})();

