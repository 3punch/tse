/* ======================================================================
   Stock filter view — explicit conditions over stored quotes and bars.
   Paper only. No composite score, no ranking, no buy or sell advice.
   ====================================================================== */

const FILTER = { sectors: [], loaded: false, sortTouched: false };

function _filterPct(v) {
  const n = Number(v);
  return Number.isFinite(n) ? (n > 0 ? '+' : '') + n.toFixed(2) + '٪' : '—';
}

function _filterNum(v) {
  const n = Number(v);
  return Number.isFinite(n) ? fmt(n) : '—';
}

function filterParams() {
  const p = new URLSearchParams();
  const sector = $('filter-sector') ? $('filter-sector').value : '';
  if (sector) p.set('sector', sector);
  p.set('window', ($('filter-window') && $('filter-window').value) || '1d');
  p.set('direction', ($('filter-direction') && $('filter-direction').value) || 'above');
  const growth = $('filter-growth') ? String($('filter-growth').value).trim() : '';
  if (growth) p.set('growth_pct', growth);
  const pmin = $('filter-price-min') ? String($('filter-price-min').value).trim() : '';
  const pmax = $('filter-price-max') ? String($('filter-price-max').value).trim() : '';
  if (pmin) p.set('price_min', pmin);
  if (pmax) p.set('price_max', pmax);
  if ($('filter-only-watchlist') && $('filter-only-watchlist').checked) {
    p.set('watchlist', ($('watchlist') && $('watchlist').value.trim()) || '');
  }
  if ($('filter-hide-halted') && $('filter-hide-halted').checked) p.set('exclude_halted', 'true');
  p.set('sort', ($('filter-sort') && $('filter-sort').value) || 'change_pct');
  p.set('descending', $('filter-desc') && $('filter-desc').checked ? 'true' : 'false');
  return p;
}

function filterRender(d) {
  const items = d.items || [];
  const counts = d.counts || {};
  $('filter-notice-text').textContent = d.notice || '';
  $('filter-count').textContent = counts.matched != null
    ? counts.matched + ' از ' + counts.universe + ' نماد' : '';
  const notes = [];
  if (counts.excluded_no_growth) notes.push(counts.excluded_no_growth + ' بدون رشد ثبت شده');
  if (counts.excluded_halted) notes.push(counts.excluded_halted + ' متوقف');
  if (counts.no_quote) notes.push(counts.no_quote + ' بدون نقل قول');
  $('filter-msg').textContent = notes.length ? 'کنار گذاشته شده: ' + notes.join(' · ') : '';

  if (!items.length) {
    $('filter-result').innerHTML = '<div class="empty">هیچ نمادی با این شرط ها یافت نشد. حد رشد یا محدودهٔ قیمت را شل تر کنید.</div>';
    return;
  }
  const head = '<div class="filter-head"><span>نماد</span><span>صنعت</span><span>قیمت</span>' +
    '<span>رشد امروز</span><span>رشد ۵ جلسه</span><span>رشد ۲۰ جلسه</span>' +
    '<span>ارزش معاملات</span></div>';
  const body = items.map(x => {
    const badges = [];
    if (x.halted) badges.push('متوقف');
    if (x.data_stale) badges.push('داده کهنه');
    return '<div class="filter-row" data-symbol="' + esc(x.symbol) + '" role="button" tabindex="0">' +
      '<span class="filter-sym">' + esc(x.symbol) + '</span>' +
      '<span class="filter-sec" title="' + esc(x.sector || '') + '">' + esc(x.sector || '—') + '</span>' +
      '<span>' + _filterNum(x.price) + '</span>' +
      '<span class="' + cls(x.change_pct == null ? null : x.change_pct / 100) + '">' + _filterPct(x.change_pct) + '</span>' +
      '<span class="' + cls(x.ret_5 == null ? null : x.ret_5 / 100) + '">' + _filterPct(x.ret_5) + '</span>' +
      '<span class="' + cls(x.ret_20 == null ? null : x.ret_20 / 100) + '">' + _filterPct(x.ret_20) + '</span>' +
      '<span>' + _filterNum(x.value == null ? null : x.value / 1e9) + ' میلیارد</span>' +
      '</div>';
  }).join('');
  const tags = badgesOf(items);
  $('filter-result').innerHTML = head + body + tags;
}

function badgesOf(items) {
  const flagged = items.filter(x => x.halted || x.data_stale).length;
  if (!flagged) return '';
  return '<div class="filter-tags">' + flagged + ' نماد با نشان هشدار نمایش داده شده است؛ ' +
    'برای حذف نماد های متوقف از «گزینه های بیشتر» استفاده کنید.</div>';
}

async function filterLoad() {
  const msg = $('filter-msg');
  if (msg) msg.textContent = 'در حال فیلتر کردن…';
  try {
    const d = await get('/api/filter?' + filterParams().toString());
    if (!FILTER.loaded && Array.isArray(d.sectors)) {
      const sel = $('filter-sector');
      if (sel) {
        sel.innerHTML = '<option value="">همه صنعت ها</option>' + d.sectors.map(s =>
          '<option value="' + esc(s) + '">' + esc(s) + '</option>').join('');
      }
      FILTER.loaded = true;
    }
    filterRender(d);
  } catch (e) {
    if ($('filter-result')) $('filter-result').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    if (msg) msg.textContent = '';
  }
}

function loadFilterView() {
  return filterLoad();
}

if ($('filter-run')) $('filter-run').addEventListener('click', filterLoad);
if ($('filter-clear')) $('filter-clear').addEventListener('click', () => {
  ['filter-sector', 'filter-growth', 'filter-price-min', 'filter-price-max'].forEach(id => {
    if ($(id)) $(id).value = '';
  });
  if ($('filter-window')) $('filter-window').value = '1d';
  if ($('filter-direction')) $('filter-direction').value = 'above';
  if ($('filter-only-watchlist')) $('filter-only-watchlist').checked = false;
  if ($('filter-hide-halted')) $('filter-hide-halted').checked = false;
  FILTER.sortTouched = false;
  if ($('filter-sort')) $('filter-sort').value = 'change_pct';
  if ($('filter-desc')) $('filter-desc').checked = true;
  filterLoad();
});
if ($('filter-more')) $('filter-more').addEventListener('click', () => {
  const box = $('filter-extra');
  if (!box) return;
  const show = box.hidden;
  box.hidden = !show;
  $('filter-more').textContent = show ? 'گزینه های کمتر' : 'گزینه های بیشتر';
});
if ($('filter-window')) $('filter-window').addEventListener('change', () => {
  if (FILTER.sortTouched || !$('filter-sort')) return;
  $('filter-sort').value = ({ '1d': 'change_pct', '5d': 'ret_5', '20d': 'ret_20' })[$('filter-window').value] || 'change_pct';
});
if ($('filter-sort')) $('filter-sort').addEventListener('change', () => { FILTER.sortTouched = true; });
if ($('filter-export')) $('filter-export').addEventListener('click', () => {
  download('/api/export/filter.csv?' + filterParams().toString());
});
if ($('filter-result')) $('filter-result').addEventListener('click', e => {
  const row = e.target && e.target.closest ? e.target.closest('.filter-row') : null;
  if (row && row.dataset.symbol) openView('charts', row.dataset.symbol);
});
