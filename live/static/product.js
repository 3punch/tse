'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[<>&"]/g, c => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;' }[c]));
const fa = s => String(s ?? '').replace(/[0-9]/g, d => '۰۱۲۳۴۵۶۷۸۹'[d]);
const pct = n => (n === null || n === undefined || isNaN(n)) ? '—' : (n * 100).toFixed(2) + '٪';
const S = { info: null, brief: null, symbols: [], profile: null };

async function get(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

(function theme() {
  const saved = localStorage.getItem('tse-theme');
  document.documentElement.setAttribute('data-theme',
    saved || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
})();

function renderInfo() {
  const i = S.info;
  if (!i) return;
  $('brand').textContent = i.brand;
  $('tagline').textContent = i.tagline;
  $('footer-brand').textContent = i.brand;
  $('disclaimer').textContent = i.disclaimer;
  $('plans').innerHTML = i.plans.map(p => `<div class="p-plan">
    <b>${esc(p.name)}</b><div class="p-price">${esc(p.price)}</div>
    <ul>${p.features.map(f => `<li>${esc(f)}</li>`).join('')}</ul>
    <button class="p-btn" data-plan="${esc(p.id)}">${esc(p.cta)}</button>
  </div>`).join('');
}

function renderBrief() {
  const b = S.brief;
  if (!b) return;
  $('market').textContent = b.market === 'open' ? 'بازار باز' : 'بازار بسته';
  const cyc = b.last_cycle || {};
  $('cycle').textContent = cyc.last_cycle ? 'آخرین بهروزرسانی: ' + fa(cyc.last_cycle) : '—';
  $('hello').textContent = 'سلام، همراهتان هستم';
  $('hero-sub').textContent = `${fa(b.symbol_count)} نماد رصد می شود · ` +
    `${fa(b.event_count || 0)} رویداد ثبت شده · ` +
    `${fa(b.decision_count || 0)} تصمیم اخیر`;
  $('kpis').innerHTML = `
    <div class="p-kpi"><span>نماد های رصدشده</span><b>${fa(b.symbol_count)}</b><small>بورس تهران</small></div>
    <div class="p-kpi"><span>رویداد های خبری</span><b>${fa(b.event_count || 0)}</b><small>ساختاریافته</small></div>
    <div class="p-kpi"><span> وضعیت سفارش</span><b>هیچ</b><small>فقط رصد کاغذی</small></div>`;
  $('messages').innerHTML = (b.messages || []).map(m =>
    `<div class="p-message">${esc(m)}</div>`).join('');
  renderWatchlist();
}

function renderWatchlist() {
  const b = S.brief;
  if (!b) return;
  const ids = new Set((b.watchlist || []).map(s => s.symbol));
  const rows = (b.watchlist && b.watchlist.length ? b.watchlist : b.top || []);
  $('watch-note').textContent = ids.size ? `${fa(ids.size)} نماد انتخابی شما` : 'برترین های امروز';
  $('watchlist').innerHTML = rows.length ? `<table><thead><tr>
    <th>نماد</th><th>رتبه</th><th>تغییر</th><th>وضعیت</th></tr></thead><tbody>${rows.map(r =>
    `<tr><td><b>${esc(r.symbol)}</b><small> ${esc(r.name || '')}</small></td>
      <td>${r.rank ? fa(r.rank) : '—'}</td>
      <td>${esc(pct(r.change_pct))}</td>
      <td>${r.halted ? 'متوقف' : 'عادی'}</td></tr>`).join('')}</tbody></table>`
    : '<div class="p-message">هنوز نماد های کافی وجود ندارد.</div>';
  $('all-symbols').innerHTML = S.symbols.map(s =>
    `<button class="p-chip ${ids.has(s.symbol) ? 'active' : ''}" data-sym="${esc(s.symbol)}">${esc(s.symbol)}</button>`).join('');
  document.querySelectorAll('[data-sym]').forEach(el => {
    el.onclick = async () => {
      const cur = new Set(S.profile.watchlist || []);
      cur.has(el.dataset.sym) ? cur.delete(el.dataset.sym) : cur.add(el.dataset.sym);
      S.profile.watchlist = [...cur].slice(0, 30);
      await saveProfile();
      await loadBrief();
      renderInfo();
    };
  });
}

function renderProfile() {
  if (!S.info || !S.profile) return;
  $('profile-form').innerHTML = S.info.onboarding.map(q => `<label>${esc(q.label)}
    <select id="pf-${esc(q.id)}">${q.options.map(o =>
      `<option value="${esc(o)}" ${o === S.profile[q.id] ? 'selected' : ''}>${esc(o)}</option>`).join('')}
    </select></label>`).join('');
}

async function saveProfile() {
  const patch = {};
  (S.info?.onboarding || []).forEach(q => {
    patch[q.id] = $('pf-' + q.id)?.value || S.profile[q.id];
  });
  patch.watchlist = S.profile.watchlist || [];
  const r = await get('/api/product/profile', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
  S.profile = r.profile;
  S.info.profile = r.profile;
  return r;
}

document.querySelectorAll('[data-plan]').forEach(b => {
  b.onclick = () => {
    const el = $('plan-msg');
    el.style.display = 'block';
    el.textContent = 'نسخهٔ «' + b.textContent.trim() + '» در این نسخهٔ نمایشی است. '
      + 'برای فعال کردن اشتراک، باید ارائهدهندهٔ پرداخت و حساب کاربری متصل شود.';
  };
});

document.querySelectorAll('[data-scroll]').forEach(b => {
  b.onclick = () => $(b.dataset.scroll)?.scrollIntoView({ behavior: 'smooth' });
});
$('save-profile').onclick = async () => {
  try {
    await saveProfile();
    $('profile-msg').textContent = 'هدف شما ذخیره شد.';
    setTimeout(() => { $('profile-msg').textContent = ''; }, 4000);
  } catch (e) { $('profile-msg').textContent = 'خطا: ' + e.message; }
};

async function loadBrief() {
  S.brief = await get('/api/product/brief');
  renderBrief();
}

async function load() {
  const [info, brief] = await Promise.all([
    get('/api/product'), get('/api/product/brief')]);
  S.info = info; S.brief = brief; S.symbols = brief.symbols || []; S.profile = info.profile;
  renderInfo(); renderProfile(); renderBrief();
}
load().catch(e => { $('hero-sub').textContent = 'خطا در بارگذاری: ' + e.message; });
