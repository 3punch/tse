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
