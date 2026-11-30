"""Runtime smoke test for the UI lab panel, using a tiny DOM shim + Node.

This catches real JavaScript errors that `node --check` cannot: a missing DOM
id, a malformed template literal, or a renderer that throws on a valid payload.
It is hermetic: fetch is stubbed, no server is contacted.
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
globalThis.matchMedia = () => ({matches:false});
const DEFAULTS = {
  'league-window':'all','league-preset':'settings','sens-param':'sleeve',
  'sens-window':'all','search':'','gloss-search':'',
  'lab-kind':'dsl','lab-fmt':'json','lab-window':'all',
  'lab-id':'','lab-name':'','lab-editor':''
};
const els = new Map();
const mk = id => ({
  id, innerHTML:'', textContent:'', className:'', value:DEFAULTS[id] ?? '',
  checked:false, style:{}, dataset:{},
  classList:{toggle(){},add(){},remove(){}},
  nextElementSibling:{textContent:''},
  parentElement:{getBoundingClientRect:()=>({left:0,width:900,top:0})},
  getBoundingClientRect:()=>({left:0,width:900,top:0}),
  setAttribute(){}, getAttribute(){return null;}, querySelectorAll(){return [];}
});
globalThis.document = {
  getElementById: id => { if(!els.has(id)) els.set(id, mk(id)); return els.get(id); },
  querySelectorAll: () => [],
  documentElement: { setAttribute(){} }
};
globalThis.window = globalThis;
globalThis.getComputedStyle = () => ({getPropertyValue:()=>'#8895a7'});
window.getComputedStyle = globalThis.getComputedStyle;
globalThis.setInterval = () => 0;
const errors = [];
process.on('unhandledRejection', e => errors.push('unhandled: '+e));
globalThis.fetch = async (path, opts) => {
  const method = (opts && opts.method) || 'GET';
  let data = null;
  if (method === 'POST') {
    if (String(path).includes('/validate'))
      data = {ok:true, errors:[], rule_hash:'user-dsl-abc'};
    else if (String(path).endsWith('/api/scripts'))
      data = {ok:true, artifact:{rule_hash:'user-dsl-abc'}};
    else if (String(path).endsWith('/run'))
      data = {ok:true, kind:'dsl', rule_hash:'user-dsl-abc', artifact_id:'r1',
              result:{verdict:'UNVALIDATED',
                      arm:{terminal_gold_wealth:0.9,cagr_vs_gold:-0.05,
                           max_drawdown:-0.3,trades:4},
                      window:{sessions:240,start:'2025-01-01',end:'2026-01-01'}},
              audit:{verdict:'UNVALIDATED'}};
  } else if (path === '/api/scripts') {
    data = {items:[{id:'r1',name:'n',kind:'dsl',rule_hash:'user-dsl-abc',
                    verdict:'UNVALIDATED'}], audit_count:1};
  } else if (path === '/api/scripts/audit') {
    data = {items:[{timestamp:'2026-01-01',artifact_id:'r1',kind:'dsl',
                    rule_hash:'user-dsl-abc',ok:true,verdict:'UNVALIDATED',
                    metrics_summary:{trades:4}}]};
  }
  if (data === null) return {ok:false, status:404, json:async()=>({})};
  return {ok:true, status:200, json:async()=>data};
};
"""

TAIL = r"""
const wait = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  await wait(300);
  S.explain = {dsl:{
    fields:[{field:'entry',plain:'condition',example:'x',why:'reason'}],
    supported_metrics:['rank'], supported_ops:['gte'],
    example_spec:{version:1,id:'example_rule'}
  }};
  showPanel('lab');
  await wait(200);
  loadExample();
  await validateLab();
  await saveLab();
  await runLab();
  await wait(200);
  const notice = document.getElementById('lab-notice').innerHTML;
  const help = document.getElementById('lab-help').innerHTML;
  const list = document.getElementById('lab-list').innerHTML;
  const audit = document.getElementById('lab-audit').innerHTML;
  const result = document.getElementById('lab-result').innerHTML;
  const editor = document.getElementById('lab-editor').value;
  console.log('LABSHIM notice=' + notice.length + ' help=' + help.length +
              ' list=' + list.length + ' audit=' + audit.length +
              ' result=' + result.length + ' editor=' + editor.length +
              ' errors=' + errors.length);
  console.log('UNVALIDATED=' + (result.includes('UNVALIDATED') ? 1 : 0) +
              ' auditLabel=' + (audit.includes('UNVALIDATED') ? 1 : 0) +
              ' example=' + (editor.includes('example_rule') ? 1 : 0));
  process.exit(errors.length ? 1 : 0);
})();
"""


@pytest.mark.skipif(subprocess.run(
    ["node", "--version"], check=False, capture_output=True).returncode != 0,
    reason="node is not installed")
def test_lab_panel_renders_and_reports_unvalidated(tmp_path):
    combined = tmp_path / "lab_smoke.js"
    combined.write_text(SHIM + APP.read_text(encoding="utf-8") + TAIL,
                        encoding="utf-8")
    r = subprocess.run(["node", str(combined)], check=False,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    line = next(x for x in r.stdout.splitlines() if x.startswith("LABSHIM"))
    assert "help=0" not in line and "list=0" not in line
    assert "audit=0" not in line and "result=0" not in line
    assert "UNVALIDATED=1" in r.stdout
    assert "auditLabel=1" in r.stdout
    assert "example=1" in r.stdout


def test_lab_markup_and_ids_are_present():
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = APP.read_text(encoding="utf-8")
    assert html.count('data-panel="') == 8
    assert 'id="panel-lab"' in html
    for ident in ("lab-kind", "lab-fmt", "lab-id", "lab-name", "lab-editor",
                  "lab-validate", "lab-save", "lab-run", "lab-errors",
                  "lab-result", "lab-list", "lab-audit", "lab-help"):
        assert f'id="{ident}"' in html
    for fn in ("loadLab", "renderLabList", "renderLabAudit", "renderLabHelp",
               "validateLab", "saveLab", "runLab", "loadAdvisorCore",
               "renderAdvisorCore", "previewAdvisorCore", "saveAdvisorCore"):
        assert f"function {fn}" in js or f"async function {fn}" in js



def test_advisor_ui_parameter_sensitivity_contract():
    html = (ROOT / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = APP.read_text(encoding="utf-8")
    for ident in ("ac-universe", "ac-horizon", "ac-scorer", "ac-max",
                  "ac-w-primary", "ac-w-liq", "ac-w-quality", "ac-risk",
                  "ac-min-liq", "ac-allow-halted", "ac-asof", "ac-preview",
                  "ac-candidates", "ac-preview-result"):
        assert f'id="{ident}"' in html
    assert "risk_tolerance: $('ac-risk').value" in js
    assert "min_liquidity: Number($('ac-min-liq').value)" in js
    assert "allow_halted: $('ac-allow-halted').value === 'true'" in js
    assert "postJson('/api/advisor/core/preview'" in js
    assert "postJson('/api/advisor/core/save'" in js
    assert "Qwen (shadow)" in js
    assert "Primary advisor score" in js
