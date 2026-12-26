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

