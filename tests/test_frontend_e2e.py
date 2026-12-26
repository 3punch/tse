"""Frontend bundle sync check + Node DOM runtime E2E verification."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_frontend_bundle_matches_modules():
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_frontend.py"), "--check"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_frontend_runtime_flows_in_node_dom():
    """Execute real live/static/app.js in Node against elements extracted from index.html."""
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js_path = ROOT / "live" / "static" / "app.js"

    script = r"""
const fs = require('fs');
const vm = require('vm');

const html = fs.readFileSync(process.argv[1], 'utf8');
const appJs = fs.readFileSync(process.argv[2], 'utf8');

// Extract all element ids and basic tags from index.html
const elems = new Map();
function makeEl(id, tag, attrs) {
  const classes = new Set((attrs.class || '').split(/\s+/).filter(Boolean));
  const listeners = new Map();
  const el = {
    id, tagName: tag.toUpperCase(), value: attrs.value || '',
    innerHTML: '', textContent: '', style: {}, hidden: false,
    disabled: false, checked: attrs.checked || false,
    dataset: {},
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: (c, f) => { const on = f === undefined ? !classes.has(c) : !!f; on ? classes.add(c) : classes.delete(c); return on; },
      contains: c => classes.has(c),
    },
    setAttribute: (k, v) => { el['attr_' + k] = v; },
    getAttribute: k => el['attr_' + k] || null,
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    dispatch: (ev, extra) => {
      for (const fn of (listeners.get(ev) || [])) fn(Object.assign({ target: el, preventDefault() {} }, extra || {}));
    },
    querySelectorAll: () => [],
    querySelector: () => null,
    closest: () => null,
    focus: () => {},
  };
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('data-')) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      el.dataset[camel] = v;
    }
  }
  return el;
}

const tagRe = /<([a-zA-Z0-9]+)([^>]*)\bid="([^"]+)"([^>]*)>/g;
let m;
while ((m = tagRe.exec(html)) !== null) {
  const tag = m[1];
  const rawAttrs = m[2] + ' ' + m[4];
  const id = m[3];
  const attrs = {};
  const attrRe = /([a-zA-Z0-9\-]+)="([^"]*)"/g;
  let am;
  while ((am = attrRe.exec(rawAttrs)) !== null) attrs[am[1]] = am[2];
  elems.set(id, makeEl(id, tag, attrs));
}

// Track nav buttons and dash views
const navButtons = [];
const navRe = /<button[^>]*data-view="([^"]+)"[^>]*>/g;
while ((m = navRe.exec(html)) !== null) {
  navButtons.push(makeEl('', 'button', { 'data-view': m[1] }));
}
const dashViews = [...elems.values()].filter(e => e.classList.contains('dash-view'));
const subBtns = [];
const subRe = /<button[^>]*data-notify-sub="([^"]+)"[^>]*>/g;
while ((m = subRe.exec(html)) !== null) subBtns.push(makeEl('', 'button', { 'data-notify-sub': m[1] }));

const fetched = [];
const fixtures = {
  '/api/auth/status': { ok: true, enabled: false, authenticated: true },
  '/api/config': { universes: { stored: ['فولاد', 'وبملت'], live: ['فولاد', 'وبملت'] }, defaults: { cost_scenario: 'main', min_liquidity: 0 } },
  '/api/profile': { ok: true, watchlist: ['فولاد'], controls: { goal: 'balanced', horizon: 'medium', risk: 'medium', score: 'normal', limit: 5, liquidity: 'medium', min_liquidity: 0, cost: 'main' }, portfolio: [], alerts: [] },
  '/api/overview': { ok: true, freshness: { expected_session: '2026-12-08', latest_quote: '2026-12-08', covered_symbols: ['فولاد'], expected_symbols: 33, reason: 'ok' }, counts: { news_raw: 10, news_symbols: 5 } },
  '/api/analysis': { ok: true, candidates: [], warnings: [], choices: {} },
  '/api/lab/visual': { ok: true, items: [], excluded_count: 0, as_of: '2026-12-08' },
  '/api/symbols': { ok: true, symbols: [{ symbol: 'فولاد', is_benchmark: false }] },
  '/api/symbols/فولاد': { ok: true, symbol: 'فولاد', candles: [{ date: '2026-12-08', open: 5000, high: 5100, low: 4950, close: 5050, volume: 1000 }], news: [] },
  '/api/market/snapshot/فولاد': { ok: true, symbol: 'فولاد', sector: 'فلزات اساسی', as_of: '2026-12-08', axes: [{ key: 'liquidity', label: 'نقدشوندگی', score: 82, detail: 'خوب' }, { key: 'data_health', label: 'سلامت داده', score: 95, detail: 'سالم' }, { key: 'valuation', label: 'ارزش گذاری', score: 65, detail: 'P/E 6' }, { key: 'momentum_breadth', label: 'روند', score: 70, detail: 'متعادل' }, { key: 'stability', label: 'ثبات', score: 75, detail: 'عادی' }], notice: 'فقط رصد' },
  '/api/market/cross-asset': { ok: true, from: '2026-08-01', to: '2026-12-08', dates: ['2026-08-01', '2026-12-08'], series: [{ key: 'composite', label: 'شاخص', color: '#6f92f5', values: [100, 112], return_pct: 12.0, max_drawdown_pct: -3.0, last_norm: 112 }], coin_premium: { date: '2026-10-20', premium_pct: 14.5 }, notice: 'فقط مقایسه' },
  '/api/fundamentals': { ok: true, as_of: '2026-12-08', items: [{ symbol: 'فولاد', sector: 'فلزات اساسی', eps: 1000, pe: 6.0, sector_median_pe: 7.5, vs_sector_pe_pct: -20.0, pe_hist_rank_pct: 30.0, pe_hist_min: 4.5, pe_hist_max: 9.0, close: 6000, session: '2026-12-08', letter: { title: 'گزارش', url: '/1' } }], notice: 'فقط نمایش' },
  '/api/journal': { ok: true, actions: { buy_paper: 'خرید کاغذی' }, discipline_tags: { planned: 'طبق برنامه', fomo: 'هیجانی / FOMO' }, summary: { entries: 1, resolved: 1, open: 0, mean_return_pct: 10, mean_excess_pct: 5, beat_gold: 1, lost_to_gold: 0, conditions_broken: 0, verdict: 'ahead_of_gold', conclusive: false, min_for_conclusion: 10, notice: 'تست' }, items: [{ id: 'j1', decided_at: '2026-12-01', symbol: 'فولاد', action: 'buy_paper', discipline_tag: 'planned', reason: 'حمایت', entry_price: 5000, exit_price: 5500, return_pct: 10, excess_pct: 5, mae_pct: -2, mfe_pct: 12, status: 'resolved' }], notice: 'تست' },
  '/api/journal/analytics': { ok: true, tiltmeter: { score: 100, label: 'منضبط', by_tag: [{ label: 'طبق برنامه', count: 1, mean_return_pct: 10, mean_excess_pct: 5 }] }, excursion: { mean_mae_pct: -2, mean_mfe_pct: 12 }, what_if: { disciplined_mean_excess_pct: 5, delta_excess_pct: 0 }, coin_flip: { ready: true, random_mean_excess_pct: 1.5, percentile: 75, message: 'نمونه کم' }, notice: 'فقط تحلیل' },
  '/api/journal/replay/j1': { ok: true, entry: { symbol: 'فولاد', entry_session: '2026-12-01', exit_session: '2026-12-08', exit_condition: 4800, reason: 'حمایت', discipline_label: 'طبق برنامه', mae_pct: -2, mfe_pct: 12 }, bars: [{ session: '2026-12-01', close: 5000 }, { session: '2026-12-08', close: 5500 }], events: [] },
  '/api/journal/qa': { ok: true, engine: 'deterministic', answer: 'میانگین بازده ۱۰٪ بوده است.' },
  '/api/alert-studio/notifications': { ok: true, items: [], summary: { unread: 0 } },
  '/api/alert-studio/rules': { ok: true, rules: [], summary: { rules: 0, unread: 0 } },
  '/api/alerts/rules': { ok: true, rules: [], kinds: {} },
  '/api/scripts': { ok: true, items: [] },
  '/api/scripts/audit': { ok: true, items: [] },
};

const document = {
  documentElement: { setAttribute() {}, dataset: {} },
  body: { appendChild() {}, classList: { add() {}, remove() {}, toggle() {} } },
  getElementById: id => elems.get(id) || null,
  querySelectorAll: sel => {
    if (sel === '#dash-nav button') return navButtons;
    if (sel === '.dash-view') return dashViews;
    if (sel === '[data-notify-sub]') return subBtns;
    return [];
  },
  querySelector: () => null,
  createElement: tag => makeEl('', tag, {}),
};

const ctx = {
  window: {}, document,
  localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) || null; }, setItem(k, v) { this._m.set(k, String(v)); } },
  navigator: {},
  URLSearchParams,
  encodeURIComponent,
  setTimeout: () => 1,
  clearTimeout: () => {},
  setInterval: () => 1,
  fetch: async (url) => {
    const clean = String(url).split('?')[0];
    fetched.push(clean);
    const data = fixtures[clean] || { ok: true, items: [], symbols: [], rules: [] };
    return { ok: true, status: 200, json: async () => data, text: async () => JSON.stringify(data) };
  },
  console, Number, String, Array, Object, Math, JSON, Date, Promise, Error, Map, Set, RegExp,
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(appJs, ctx);

(async () => {
  ctx.openView('market');
  await new Promise(r => setImmediate(r));
  await ctx.loadSnapshot('فولاد');
  await ctx.loadCrossAsset();
  await ctx.loadFundamentals();

  ctx.openView('notify');
  await new Promise(r => setImmediate(r));
  ctx.notifyShowSub('lab');
  ctx.notifyShowSub('alerts');

  ctx.openView('journal');
  await new Promise(r => setImmediate(r));
  await ctx.journalReplay('j1');
  elems.get('journal-qa-input').value = 'خلاصه بده';
  await ctx.journalQaAsk();

  const snapshotHtml = elems.get('snapshot-panel').innerHTML;
  const crossHtml = elems.get('cross-asset-stats').innerHTML;
  const fundHtml = elems.get('fund-table').innerHTML;
  const analyticsHtml = elems.get('journal-analytics-box').innerHTML;
  const replayHtml = elems.get('journal-replay-box').innerHTML;
  const qaHtml = elems.get('journal-qa-answer').innerHTML;

  for (const [name, content] of [
    ['snapshot', snapshotHtml], ['cross', crossHtml], ['fund', fundHtml],
    ['analytics', analyticsHtml], ['replay', replayHtml], ['qa', qaHtml]
  ]) {
    if (!content || content.includes('undefined') || content.includes('NaN')) {
      throw new Error('Bad rendered content in ' + name + ': ' + content);
    }
  }
  console.log(JSON.stringify({ ok: true, fetchedCount: fetched.length }));
})().catch(err => { console.error(err); process.exit(1); });
"""

    res = subprocess.run(
        ["node", "-e", script, str(ROOT / "live" / "static" / "index.html"), str(js_path)],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stdout + "\n" + res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["ok"] is True and out["fetchedCount"] >= 8


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_network_failure_shows_persian_message_not_failed_to_fetch():
    """A down API must never leak the browser's raw 'Failed to fetch' text."""
    js_path = ROOT / "live" / "static" / "app.js"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const appJs = fs.readFileSync(process.argv[1], 'utf8');
function makeEl() {
  return {
    value: '', innerHTML: '', textContent: '', style: {}, hidden: false,
    disabled: false, checked: false, dataset: {},
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    setAttribute() {}, getAttribute: () => null, addEventListener() {},
    querySelectorAll: () => [], querySelector: () => null,
    closest: () => null, focus() {}, appendChild() {}, remove() {},
  };
}
const els = new Map();
const ctx = {
  window: {}, document: {
    documentElement: { dataset: {}, setAttribute() {}, style: {} },
    body: { appendChild() {}, classList: { add() {}, remove() {}, toggle() {} } },
    getElementById: id => { if (!els.has(id)) els.set(id, makeEl()); return els.get(id); },
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener() {},
  },
  localStorage: { getItem: () => null, setItem() {} },
  navigator: {}, URLSearchParams, encodeURIComponent,
  setTimeout: () => 1, clearTimeout: () => {}, setInterval: () => 1, clearInterval: () => {},
  fetch: async () => { throw new TypeError('Failed to fetch'); },
  console, Number, String, Array, Object, Math, JSON, Date, Promise, Error, Map, Set, RegExp,
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(appJs, ctx);
(async () => {
  const errors = [];
  for (const fn of [
    () => ctx.get('/api/overview'),
    () => ctx.postJson('/api/profile', {}),
  ]) {
    try { await fn(); errors.push('NO_ERROR'); }
    catch (e) { errors.push(String(e.message)); }
  }
  await ctx.loadSystemStatus();
  console.log(JSON.stringify({ errors, body: ctx.document.getElementById('system-status-body').innerHTML }));
})().catch(err => { console.error(err); process.exit(1); });
"""
    res = subprocess.run(
        ["node", "-e", script, str(js_path)],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stdout + "\n" + res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    for msg in out["errors"]:
        assert "Failed to fetch" not in msg
        assert "ارتباط با سرور برقرار نشد" in msg
    assert "Failed to fetch" not in out["body"]
    assert "ارتباط با سرور برقرار نشد" in out["body"]
