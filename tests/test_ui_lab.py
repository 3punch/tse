"""Runtime smoke test for the dashboard, using a tiny DOM shim + Node.

The shim stubs every fetch so no server is contacted. It catches missing DOM
IDs, malformed template literals, and renderers that throw on valid payloads.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "live" / "static" / "app.js"

SHIM = r"""
const store = {};
globalThis.localStorage = { getItem:k=>k in store?store[k]:null,
                            setItem:(k,v)=>{store[k]=v;} };
const DEFAULTS = {
  goal:'balanced', horizon:'medium', risk:'medium',
  'score-strictness':'normal', 'complete-data-only':'true',
  'show-halted':'false', 'max-candidates':'5', 'liquidity-importance':'medium',
  watchlist:'', 'codal-days':'7', 'chart-symbol':'',
  'league-window':'all', 'league-preset':'settings',
  'sens-param':'sleeve', 'sens-window':'all',
  'hold-symbol':'فولاد', 'hold-shares':'10', 'hold-avg':'1000',
  'hold-date':'2026-12-07', 'alert-symbol':'فولاد', 'alert-kind':'above',
  'alert-value':'1100', 'market-symbol':'فولاد', 'screener-preset':'gainers', 'screener-limit':'10',
  'min-liquidity':'0', 'cost-scenario':'main', 'as-of':'',
  'overlay-sma':'on', 'overlay-bb':'',
  'min-liquidity':'0', 'cost-scenario':'main', 'as-of':'',
  'overlay-sma':'on', 'overlay-bb':'',
  'lab-kind':'dsl', 'lab-fmt':'json', 'lab-window':'all',
  'lab-id':'', 'lab-name':'', 'lab-editor':'',
  'lab-example-json':'', 'lab-example-python':'',
  'vis-goal':'balanced', 'vis-risk':'medium', 'vis-score':'normal',
  'vis-limit':'5', 'vis-liquidity':'medium', 'vis-min-liquidity':'0',
  'vis-cost':'main'
};
const els = new Map();
const mk = id => ({
  id, innerHTML:'', textContent:'', title:'', className:'', value:DEFAULTS[id] ?? '',
  checked:false, style:{}, dataset:{},
  classList:{toggle(){},add(){},remove(){}},
  addEventListener(){}, setAttribute(){}, getAttribute(){return null;},
  querySelectorAll(){return [];}, insertAdjacentHTML(_pos, html){this.innerHTML += html;},
  getBoundingClientRect:()=>({left:0,width:900,top:0,height:320}),
  getScreenCTM(){return null;}
});
globalThis.document = {
  getElementById: id => { if(!els.has(id)) els.set(id, mk(id)); return els.get(id); },
  querySelectorAll: sel => {
    if (sel === '#dash-nav button') return ['analysis','charts','market','sandbox','news'].map(v=>{
      const e = mk('nav-'+v); e.dataset.view = v; return e;
    });
    if (sel === '.dash-view') return ['analysis','charts','market','sandbox','news'].map(v=>{
      const e = mk('section-'+v); e.id = 'section-'+v; return e;
    });
    if (sel === '#chart-ranges button') return ['20','60','120','240','1500'].map(r=>{
      const e = mk('range-'+r); e.dataset.range = r; return e;
    });
    return [];
  },
  documentElement: { setAttribute(){} }
};
globalThis.window = globalThis;
globalThis.setInterval = () => 0;
globalThis.chartLines = [];
globalThis.LightweightCharts = {
  createChart: () => {
    const series = () => ({setData(d){ globalThis.chartLines.push(d || []); },
      setMarkers(){}, createPriceLine(){},
      priceScale: () => ({applyOptions(){}})});
    return {addCandlestickSeries: series, addHistogramSeries: series,
      addLineSeries: series, addAreaSeries: series,
      timeScale: () => ({fitContent(){}}), subscribeCrosshairMove(){}, remove(){}};
  }
};
globalThis.getComputedStyle = () => ({getPropertyValue:()=>'#6f92f5'});
window.getComputedStyle = globalThis.getComputedStyle;
const errors = [];
process.on('unhandledRejection', e => errors.push('unhandled: '+e));

const ANALYSIS = {
  ok:true, view:'review', notice:'فقط رصد', as_of:'20261205',
  symbols:[{symbol:'فولاد', reason:'روند قیمتی قابل توجه است.',
            warnings:['توجه: اطلاعات روزانه روزآمد نیست؛ فقط رصد.']}],
  empty_message:'', disclaimer:'پژوهش گذشته',
  what_if:{setting:'risk', alternative:'low', entered:['فولاد'],
           left:['وبملت'], note:'ادعای سودآوری نیست.'}
};
const OVERVIEW = {meta:{market:'closed', trading_enabled:false,
  counts:{news_raw:10,news_symbols:4,events:2},
  data_freshness:{ok:true,expected_session:20261205,latest_quote:20261205,
    covered_symbols:['فولاد'],expected_symbols:33,reason:'fresh'}}};
const SYMBOLS = {symbols:[{symbol:'فولاد'},{symbol:'وبملت'}]};
const DETAIL = {symbol:'فولاد', name:'فولاد', ins_code:'x',
  quote:{last:100,close:99,change_pct:0.01},
  profile:{name:'فولاد مبارکه اصفهان',sector:'فلزات اساسی',
    summary:'بزرگترین فولادساز کشور است.'},
  news:[{text:'خبر تست مرتبط با فولاد',source:'company',confidence:0.9,phrase:'فولاد مبارکه',posted_at:'2026-12-05'}],
  news_strict:1, news_weak:0,
  score:{rank:1,score:0.9,threshold:0.8,gate_passed:true,scorer:'h3'},
  coverage:{candles:60},
  candles:Array.from({length:60},(_,i)=>({date:'2026-01-'+String(i+1).padStart(2,'0'),
    open:100+i,high:102+i,low:98+i,px:101+i,volume:1000+i}))};
const curve = Array.from({length:12},(_,i)=>({date:'2026-01-'+String(i+1).padStart(2,'0'),w:1+i*0.01}));
const LEAGUE = {verdict:{message:'هیچ استراتژی از طلا جلو نزد'},
  arms:[{id:'gold',name:'طلا',plain:'خط مبنا',cagr_vs_gold:0,max_drawdown:-0.1,curve},
        {id:'momentum_top1',name:'مومنتوم',plain:'پژوهش',cagr_vs_gold:-0.02,max_drawdown:-0.2,curve}]};
const SENS = {label:'سهم سهام',plain:'توضیح ساده',disclosure:['پژوهشی'],
  points:[{value:0.25,arms:[{id:'gold',cagr_vs_gold:0},{id:'momentum_top1',cagr_vs_gold:-0.01}]},
          {value:0.5,arms:[{id:'gold',cagr_vs_gold:0},{id:'momentum_top1',cagr_vs_gold:0.01}]}]};
const STATE = {meta:{counts:{events:1,news_symbols:2}},
  events:[{event_type:'news',symbol:'فولاد',channel:'rss',posted_at:'2026-12-05',text:'یک خبر'}]};
const SCRIPTS = {items:[{id:'r1',name:'قاعده',kind:'dsl',verdict:'پژوهش'}],audit_count:1};
const AUDIT = {items:[{timestamp:'2026-12-05T10:00:00',artifact_id:'r1',ok:true}]};
const EXPLAIN = {dsl:{example_spec:{version:1,id:'example_rule'}}};
const PORTFOLIO = {ok:true,view:'portfolio',as_of:20261207,error:'',total_value:310000,total_cost:280000,pnl:30000,pnl_pct:10.7,items:[{symbol:'فولاد',shares:100,avg_cost:2800,last:3100,value:310000,pnl:30000,pnl_pct:10.7,weight_pct:100}]};
const ALERTS = {ok:true,view:'alerts',triggered_count:1,error:'',items:[{symbol:'فولاد',kind:'above',value:3000,last:3100,triggered:true,note:''}]};
const FLOW = {ok:true,view:'flow',symbol:'فولاد',notice:'فقط نمایش',error:'',
  items:[{date:'2026-12-05',real_net_volume:600,real_net_value:60000,real_net_value_estimated:false}]};
const BOOK = {ok:true,view:'order_book',symbol:'فولاد',notice:'فقط نمایش',error:'',
  queue:'صف خرید',queue_volume:5000,note:'',
  bids:[{price:110,volume:5000,orders:12}],asks:[]};
const HOLDERS = {ok:true,view:'shareholders',symbol:'فولاد',notice:'',error:'',
  top5_percent:8.7,items:[{name:'الف',percent:7.2,change:10}]};
const INDICATORS = {ok:true,view:'indicators',symbol:'فولاد',error:'',
  summary:{close:100,sma20:98,rsi14:55,macd:1.2},
  items:[{date:'2026-12-04',close:99,sma20:97,rsi14:54,macd:1.1},
         {date:'2026-12-05',close:100,sma20:98,rsi14:55,macd:1.2}]};
const IDX = {ok:true,view:'index_history',name:'شاخص کل بورس',error:'',
  items:[{date:'2026-12-04',close:100},{date:'2026-12-05',close:102}]};
const SUPERVISOR = {ok:true,view:'supervisor',symbol:'فولاد',error:'',
  messages:[{date:'2026-12-05',title:'اطلاعیهٔ تست'}],
  states:[{date:'2026-12-04',state:'مجاز',code:'A'}]};
const BSTATUS = {ok:true,view:'market_status',traded_symbols:2,gainers:1,
  losers:1,at_upper_limit:1,at_lower_limit:0};
const SCREENER = {ok:true,view:'screener',preset:'gainers',notice:'فقط نمایش',
  items:[{symbol:'فولاد',last:100,change_pct:3,value:10000}]};
const WATCHFLOW = {ok:true,view:'watchlist_flow',items:[{symbol:'فولاد',real_net_volume:600}]};
const CODAL = {ok:true,view:'codal_news',notice:'فقط نمایش',items:[{
  tracing_no:'1',symbol:'فولاد',title:'اطلاعیهٔ تست',
  published_at_jalali:'1405/09/14 15:23:08',published_at:'2026-12-05',
  url:'/Reports/Decision.aspx?LetterSerial=x'}],total:1,truncated:false,
  degraded:false,empty_message:'',error:''};

globalThis.fetch = async path => {
  const p = String(path);
  let data = null;
  if (p.startsWith('/api/analysis')) data = ANALYSIS;
  else if (p.startsWith('/api/overview')) data = OVERVIEW;
  else if (p === '/api/symbols') data = SYMBOLS;
  else if (p.startsWith('/api/symbols/')) data = DETAIL;
  else if (p.startsWith('/api/benchmark')) data = LEAGUE;
  else if (p.startsWith('/api/sensitivity')) data = SENS;
  else if (p.startsWith('/api/state')) data = STATE;
  else if (p.startsWith('/api/scripts/audit')) data = AUDIT;
  else if (p.startsWith('/api/scripts')) data = SCRIPTS;
  else if (p.startsWith('/api/explain')) data = EXPLAIN;
  else if (p.startsWith('/api/bourse/flow')) data = FLOW;
  else if (p.startsWith('/api/bourse/book')) data = BOOK;
  else if (p.startsWith('/api/bourse/shareholders')) data = HOLDERS;
  else if (p.startsWith('/api/portfolio')) data = PORTFOLIO;
  else if (p.startsWith('/api/alerts/check')) data = ALERTS;
  else if (p.startsWith('/api/profile')) data = {ok:true,watchlist:[],controls:{},portfolio:[],alerts:[]};
  else if (p.startsWith('/api/bourse/indicators')) data = INDICATORS;
  else if (p.startsWith('/api/bourse/index')) data = IDX;
  else if (p.startsWith('/api/bourse/supervisor')) data = SUPERVISOR;
  else if (p.startsWith('/api/bourse/status')) data = BSTATUS;
  else if (p.startsWith('/api/bourse/screener')) data = SCREENER;
  else if (p.startsWith('/api/bourse/watch-flow')) data = WATCHFLOW;
  else if (p.startsWith('/api/codal/news')) data = CODAL;
  return {ok:data!==null,status:data!==null?200:404,json:async()=>data||{}};
};
"""

TAIL = r"""
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  await wait(200);
  const analysis = document.getElementById('review-list').innerHTML;
  openView('charts');
  await wait(300);
  const profile = document.getElementById('symbol-profile').innerHTML;
  const symbolNews = document.getElementById('symbol-news').innerHTML;
  const price = document.getElementById('symbol-chart').innerHTML;
  const league = document.getElementById('league-chart').innerHTML;
  const sens = document.getElementById('sens-chart').innerHTML;
  openView('market');
  await wait(200);
  await loadMarketDetails();
  await wait(200);
  const flow = document.getElementById('market-flow').innerHTML;
  const book = document.getElementById('market-book').innerHTML;
  const screener = document.getElementById('screener-list').innerHTML;
  const indicators = document.getElementById('indicators-summary').innerHTML;
  const supervisor = document.getElementById('supervisor-list').innerHTML;
  openView('sandbox');
  await wait(200);
  const visual = document.getElementById('vis-result').innerHTML;
  openView('news');
  await wait(200);
  const news = document.getElementById('global-news').innerHTML;
  await loadCodalNews();
  await wait(100);
  const codal = document.getElementById('codal-list').innerHTML;
  const num = fmt(1234);
  const clipped = sentenceCut('جملهٔ اول تمام شد. جملهٔ دوم ناتمام ماند');
  const typo = faTypography('نماد ها,فولاد پیش تنظیم');
  const typo2 = faTypography('رصداند؛هیچ ۱۴۰۵سال نقل قول');
  const typo3 = faTypography('نماد های پوشش شده ذخیره شده');
  const zwnj = String.fromCharCode(0x200c);
  const typo4 = faTypography('میشود نمادها بازارهای خبرهای');
  console.log('DASHSMIM analysis=' + analysis.length + ' profile=' + profile.length + ' symnews=' + symbolNews.length + ' price=' + price.length +
              ' league=' + league.length + ' sens=' + sens.length +
              ' flow=' + flow.length + ' book=' + book.length +
              ' screener=' + screener.length + ' indicators=' + indicators.length +
              ' supervisor=' + supervisor.length + ' visual=' + visual.length +
              ' news=' + news.length + ' codal=' + codal.length +
              ' num=' + (num.startsWith(LRI) && num.endsWith(PDI) ? 'ok' : 'bad') +
              ' typo=' + ((typo.includes('پیش تنظیم') && typo.includes('، ') &&
                typo2.includes('؛ ') && typo2.includes('۱۴۰۵ سال') &&
                typo2.includes('نقل قول') &&
                typo3.includes('پوشش شده') && typo3.includes('ذخیره شده') &&
                typo4.includes('می' + zwnj + 'شود') && typo4.includes('نماد' + zwnj + 'ها') &&
                typo4.includes('بازار' + zwnj + 'های'))
                ? 'ok' : 'bad') +
              ' clip=' + (clipped.endsWith('.') ? 'ok' : 'bad') +
              ' errors=' + errors.length);
  const asc = chartLines.filter(d => d.length && d.every(p => p && p.time !== undefined && p.value !== undefined))
    .every(d => d.every((p, i) => i === 0 || String(d[i-1].time) <= String(p.time)));
  console.log('CHARTSCENT lines=' + chartLines.length + ' asc=' + (asc ? 'ok' : 'bad'));
  process.exit(errors.length ? 1 : 0);
})();
"""


@pytest.mark.skipif(subprocess.run(
    ["node", "--version"], check=False, capture_output=True).returncode != 0,
    reason="node is not installed")
def test_dashboard_renders_all_sections_without_js_errors(tmp_path):
    combined = tmp_path / "dashboard_smoke.js"
    combined.write_text(SHIM + APP.read_text(encoding="utf-8") + TAIL,
                        encoding="utf-8")
    r = subprocess.run(["node", str(combined)], check=False,
                       capture_output=True, text=True, timeout=40)
    assert r.returncode == 0, r.stdout + r.stderr
    line = next(x for x in r.stdout.splitlines() if x.startswith("DASHSMIM"))
    chart_line = next(x for x in r.stdout.splitlines() if x.startswith("CHARTSCENT"))
    # Lightweight Charts renders into canvas, so #symbol-chart innerHTML stays
    # empty by design; errors=0 proves the chart code ran without throwing.
    assert "clip=ok" in line, line
    assert "typo=ok" in line, line
    assert "num=ok" in line, line
    assert "asc=ok" in chart_line, chart_line
    for key in ("analysis", "flow", "book",
                "screener", "indicators", "supervisor", "news", "codal"):
        assert key + "=0" not in line, line


def test_dashboard_markup_and_ids_are_present():
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = APP.read_text(encoding="utf-8")
    assert 'data-panel="' not in html
    assert 'id="panel-' not in html
    assert 'vendor/lightweight-charts.umd.min.js' in html
    vendor = ROOT / "live" / "static" / "vendor" / "lightweight-charts.umd.min.js"
    assert vendor.is_file() and vendor.stat().st_size > 100_000
    css_text = (ROOT / "live" / "static" / "dashboard.css").read_text(encoding="utf-8")
    assert "@font-face" in css_text and "Vazirmatn" in css_text
    for weight in (400, 600, 700):
        for subset in ("arabic", "latin"):
            font = (ROOT / "live" / "static" / "fonts" /
                    f"vazirmatn-{subset}-{weight}.woff2")
            assert font.is_file() and font.stat().st_size > 10_000
    assert "\u200c" not in html and "\u200c" not in js   # no half-space in UI text
    for view in ("analysis", "charts", "market", "notify", "news"):
        assert 'id="section-' + view + '"' in html
        assert 'data-view="' + view + '"' in html
    for ident in ("goal", "horizon", "risk", "score-strictness",
                  "complete-data-only", "show-halted", "max-candidates",
                  "liquidity-importance", "watchlist", "analyze-btn",
                  "analysis-msg", "review-list", "review-empty", "whatif-box",
                  "whatif-entered", "whatif-left", "whatif-note",
                  "chart-symbol", "symbol-chart", "symbol-profile",
                  "symbol-news", "symbol-news-note", "freshness-panel",
                  "market-symbol", "market-load", "market-status",
                  "market-flow", "market-book", "market-holders",
                  "screener-preset", "screener-limit", "screener-run",
                  "screener-list", "watch-flow-run", "watch-flow-list",
                  "indicators-chart", "indicators-summary", "index-chart",
                  "supervisor-list", "rsi-chart", "macd-chart",
                  "drawdown-chart", "relative-chart", "market-depth",
                  "breadth-chart", "heatmap", "min-liquidity", "cost-scenario",
                  "as-of", "save-watchlist", "export-analysis", "export-codal",
                  "print-btn",
                  "vis-goal", "vis-risk", "vis-score", "vis-limit",
                  "vis-liquidity", "vis-min-liquidity", "vis-cost",
                  "vis-run", "vis-note", "vis-count", "vis-result",
                  "lab-notice", "lab-count", "lab-kind", "lab-fmt", "lab-id",
                  "lab-name", "lab-editor", "lab-example-json", "lab-example-python", "lab-validate",
                  "lab-example-json", "lab-example-python",
                  "lab-save", "lab-run", "lab-window", "lab-msg", "lab-errors",
                  "lab-result", "lab-list", "lab-audit", "lab-help",
                  "news-modal", "news-modal-title",
                  "news-modal-meta", "news-modal-body", "news-modal-link",
                  "news-modal-close", "logout-btn", "rsi-chart", "macd-chart",
                  "drawdown-chart", "relative-chart", "market-depth",
                  "breadth-chart", "heatmap", "min-liquidity", "cost-scenario",
                  "as-of", "save-watchlist", "export-analysis", "export-codal",
                  "print-btn",
                  "vis-goal", "vis-risk", "vis-score", "vis-limit",
                  "vis-liquidity", "vis-min-liquidity", "vis-cost",
                  "vis-run", "vis-note", "vis-count", "vis-result",
                  "lab-notice", "lab-count", "lab-kind", "lab-fmt", "lab-id",
                  "lab-name", "lab-editor", "lab-example-json", "lab-example-python", "lab-validate",
                  "lab-example-json", "lab-example-python",
                  "lab-save", "lab-run", "lab-window", "lab-msg", "lab-errors",
                  "lab-result", "lab-list", "lab-audit", "lab-help",
                  "news-modal", "news-modal-title",
                  "news-modal-meta", "news-modal-body", "news-modal-link",
                  "news-modal-close", "logout-btn",
                  "global-news", "codal-news", "codal-days", "codal-load",
                  "codal-list", "codal-empty", "checklist", "disclaimer"):
        assert f'id="{ident}"' in html
    for fn in ("openView", "applyGoalPreset", "loadAnalysis", "drawSymbolChart",
               "loadLeague", "loadSensitivity", "loadLab", "runLab",
               "loadGlobalNews", "loadCodalNews"):
        assert f"function {fn}" in js or f"async function {fn}" in js
    # The sandbox legitimately shows audit hashes; the analytical view never
    # surfaces research verdict tokens or the old workbench controls.
    for token in ("UNVALIDATED", "ac-universe", "trading-toggle"):
        assert token not in js
