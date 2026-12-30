"""Contract tests for the self-contained static demo builder."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "build_static_demo", ROOT / "scripts" / "build_static_demo.py")
assert SPEC and SPEC.loader
BD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BD)


def test_inline_page_is_self_contained():
    data = {"ok": True, "generated_at": "2026-12-30", "symbols": [{"symbol": "فولاد"}],
            "news": [], "forecasts": [{"symbol": "فولاد", "expected_pct": 3.5}]}
    html = BD.inline_page(data)
    assert "window.TSE_SNAPSHOT=" in html
    assert '"فولاد"' in html
    assert "<style>" in html
    assert "analytics.global.js" not in html
    assert '<script src="/config.js"></script>' not in html
    assert '<script src="/app.js"></script>' not in html
    assert '<link rel="stylesheet" href="/style.css"' not in html


def test_safe_json_escapes_script_close():
    payload = BD._safe_json_for_script({"text": "</script><img onerror=1>"})
    assert "</script>" not in payload
    assert "<\\/script>" in payload


def test_forecast_panel_present_in_template():
    tpl = (ROOT / "demo_deploy" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "demo_deploy" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="forecasts"' in tpl
    assert "d.forecasts" in js
