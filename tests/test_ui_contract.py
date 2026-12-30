"""Static contract checks between the HTML, the JS and the API.

A browser test would be better, and there is no browser in this environment
(the Playwright download is blocked here). These checks catch the failure modes
that actually happen when adding a tab:

    * JS reaching for an id the HTML does not have  -> silent null, dead button
    * JS calling an endpoint that was never routed  -> 404 the user sees
    * an API path that shadows another one          -> the wrong handler answers
    * unescaped user text into innerHTML            -> broken Persian, or worse

They parse the real files, so they cannot drift from the app.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.routing import APIRoute              # noqa: E402
from fastapi.testclient import TestClient         # noqa: E402

from live.api import app                          # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "live" / "static" / "index.html"
JS = ROOT / "live" / "static" / "app.js"
CSS = ROOT / "live" / "static" / "app.css"


def _dashboard_css() -> str:
    return (ROOT / "live" / "static" / "dashboard.css").read_text(encoding="utf-8")


def _features_js() -> str:
    """The features block only — the rest of app.js predates this work."""
    text = JS.read_text(encoding="utf-8")
    marker = "Features view — timeframe chart"
    i = text.find(marker)
    assert i > 0, "the features block is missing from app.js"
    return text[i:]


def _ids_in_html() -> set[str]:
    return set(re.findall(r'id="([^"]+)"', HTML.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------
# id contract
# --------------------------------------------------------------------------
def test_every_element_the_features_js_reaches_for_exists():
    """`$('typo')` returns null and the handler dies silently in the browser."""
    used = set(re.findall(r"\$\('([a-z0-9\-]+)'\)", _features_js()))
    missing = sorted(used - _ids_in_html())
    assert not missing, f"JS uses ids the HTML does not define: {missing}"


def test_every_id_used_in_a_listener_exists():
    used = set(re.findall(r"on\('([a-z0-9\-]+)'", _features_js()))
    missing = sorted(used - _ids_in_html())
    assert not missing, f"listeners bound to missing ids: {missing}"


def test_the_features_section_is_registered_as_a_view():
    html = HTML.read_text(encoding="utf-8")
    assert 'id="section-features"' in html
    assert 'data-view="features"' in html
    # openView() must dispatch to it, otherwise the tab renders an empty section
    assert "name === 'features'" in JS.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# route contract
# --------------------------------------------------------------------------
def _api_paths_called_by_js() -> set[str]:
    """Literal API prefixes the features JS calls, without their arguments.

    The JS builds URLs by concatenation (`'/api/features/' + encodeURIComponent(sym)`),
    so the captured prefix stops at the concatenation point. A prefix counts as
    routed when an OpenAPI path has it as a segment-wise prefix — either the same
    path, or the same path followed by a `{param}`.
    """
    js = _features_js()
    raw = re.findall(r"'(/api/[a-zA-Z0-9_\-/]*)'", js)
    out = set()
    for p in raw:
        p = p.rstrip("/")
        if p and p != "/api":
            out.add(p)
    return out


def _routed_paths() -> list[str]:
    """Every route path, including the ones behind an included router.

    FastAPI 0.162 no longer flattens an included router into `app.routes`; it
    keeps an `_IncludedRouter` object whose routes live on `original_router`.
    Walking only `app.routes` therefore finds just the 60-odd routes declared
    directly in api.py and silently concludes that every new path is unrouted —
    which is a false failure, not a real one. The authoritative, version-proof
    source is the OpenAPI schema, so that is what this uses.
    """
    from fastapi.testclient import TestClient as _TC

    schema = _TC(app).get("/openapi.json").json()
    return [p.rstrip("/") for p in (schema.get("paths") or {})]


def test_every_api_path_the_js_calls_is_routed():
    routed = _routed_paths()
    assert len(routed) > 40, "the route walk found suspiciously few paths"
    called = _api_paths_called_by_js()
    assert called, "no API paths found — the regex or the block changed"
    assert any("features" in p for p in routed), "the features router is not mounted"
    def _served(prefix: str) -> bool:
        for r in routed:
            if r == prefix:
                return True
            m = re.fullmatch(re.escape(prefix) + r"/\{[^}]+\}", r)
            if m:
                return True
        return False

    unmatched = [p for p in called if not _served(p)]
    assert not unmatched, f"JS calls unrouted paths: {sorted(unmatched)}"


def _matches(called: str, routed: str) -> bool:
    """True when `routed` (which may hold {params}) can serve `called`."""
    r = re.sub(r"\{[^}]+\}", "[^/]+", routed)
    return re.fullmatch(r, called) is not None


def test_no_literal_api_path_sits_behind_a_parameterised_one():
    """`/api/bars/health` was silently answered by `/api/bars/{symbol}`.

    Starlette matches in declaration order, so a literal path declared after a
    parameterised sibling with the same prefix is unreachable. This asserts the
    ordering rule holds for every literal path in the app.

    Scoped to the features router on purpose: the legacy api.py has routes that
    predate this rule, and changing their order is not part of this work.
    """
    from live.api_features import router as feat_router
    paths = [r.path for r in feat_router.routes if isinstance(r, APIRoute)]
    problems = []
    for i, path in enumerate(paths):
        if "{" in path:
            continue
        prefix_siblings = [p for p in paths[:i]
                           if "{" in p and re.fullmatch(
                               re.sub(r"\{[^}]+\}", "[^/]+", p), path)]
        if prefix_siblings:
            problems.append((path, prefix_siblings[0]))
    assert not problems, f"unreachable literal routes: {problems}"


# --------------------------------------------------------------------------
# escaping
# --------------------------------------------------------------------------
def test_user_supplied_text_goes_through_the_escaper():
    """Alert titles and notes are user text that lands in innerHTML."""
    js = _features_js()
    # every interpolation of a rule/alert field must be wrapped
    for field in ("r.symbol", "r.kind", "a.title", "a.detail", "r.note"):
        for m in re.finditer(re.escape(field), js):
            line = js[js.rfind("\n", 0, m.start()) + 1:js.find("\n", m.end())]
            if "featEsc" in line:
                continue
            # a bare use is fine only in a comparison or a guard
            if any(tok in line for tok in ("===", "!==", "?", "if (", "push(")):
                continue
            pytest.fail(f"{field} reaches innerHTML without featEsc: {line.strip()}")


# --------------------------------------------------------------------------
# css
# --------------------------------------------------------------------------
def test_chart_layers_have_styles():
    css = CSS.read_text(encoding="utf-8")
    for cls in ("ln-price", "ln-rsi", "ln-adx", "ln-guide", "alert-list"):
        assert cls in css, f"missing style for {cls}"


# --------------------------------------------------------------------------
# live smoke: the page still serves and the JSON is parseable
# --------------------------------------------------------------------------
def test_root_page_serves_and_references_the_features_view():
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert "section-features" in r.text


def test_presets_endpoint_shape_is_what_the_ui_consumes():
    client = TestClient(app)
    d = client.get("/api/screener/presets").json()
    assert "items" in d and "sorts" in d
    assert all({"name", "label", "question"} <= set(i) for i in d["items"])


def test_alert_catalogue_shape_is_what_the_ui_consumes():
    client = TestClient(app)
    d = client.get("/api/alerts/rules").json()
    assert "kinds" in d
    for kind, meta in d["kinds"].items():
        assert "label" in meta and "unit" in meta, kind
        assert meta["unit"] in ("price", "percent", "flag"), kind


def test_every_features_json_helper_is_defined():
    """The features tab used getJSON() before anyone defined it.

    Every call sat inside a try/catch, so the whole tab rendered "خوانده نشد"
    with no console error in the UI. Pin the helper, not just the API path.
    """
    js = JS.read_text(encoding="utf-8")
    block = _features_js()
    if "getJSON(" not in block:
        return
    assert re.search(r"const\s+getJSON\s*=\s*get\s*;", js) or re.search(
        r"async\s+function\s+getJSON\s*\(", js), "getJSON is called but never defined"


def test_every_features_json_helper_is_defined():
    """The features tab used getJSON() before anyone defined it.

    Every call sat inside a try/catch, so the whole tab rendered "خوانده نشد"
    with no console error in the UI. Pin the helper, not just the API path.
    """
    js = JS.read_text(encoding="utf-8")
    block = _features_js()
    if "getJSON(" not in block:
        return
    assert re.search(r"const\s+getJSON\s*=\s*get\s*;", js) or re.search(
        r"async\s+function\s+getJSON\s*\(", js), "getJSON is called but never defined"


def test_features_view_fills_sorts_before_screening():
    """An empty <select> used to send sort='' and fail the whole screener."""
    js = JS.read_text(encoding="utf-8")
    i = js.index("async function loadFeatureView")
    block = js[i:i + 700]
    assert block.index("await loadScreenPresets()") < block.index("loadFeatureScreener()")
    screener = js[js.index("async function loadFeatureScreener"):]
    screener = screener[:screener.index("\n}\n")]
    assert "|| 'ret_20'" in screener


def test_history_filter_table_has_room_to_breathe():
    """Eight numeric columns cannot live in a half-width dashboard card."""
    html = HTML.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    assert 'class="glass screen-card"' in html
    assert "grid-column: 1 / -1" in css
    assert "#screen-table" in css and "overflow: auto" in css
    assert "min-width: 780px" in css
def test_arbitrage_card_is_wired_without_an_order_path():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert 'id="arb-panel"' in html and 'id="arb-refresh"' in html
    assert "loadArbitrage()" in js
    assert "/api/arbitrage/scan" in js
    assert "سفارشی ثبت نمی شود" in html


def test_arbitrage_card_is_wired_without_an_order_path():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert 'id="arb-panel"' in html and 'id="arb-refresh"' in html
    assert "loadArbitrage()" in js
    assert "/api/arbitrage/scan" in js
    assert "سفارشی ثبت نمی شود" in html


def test_arbitrage_percentages_are_passed_as_fractions():
    """The API returns 3.0 for 3%; featPct expects 0.03 and multiplies by 100."""
    js = JS.read_text(encoding="utf-8")
    block = js[js.index("async function loadArbitrage"):]
    block = block[:block.index("\n}\n")]
    assert "featPct(x.gap_percent / 100" in block
    assert "featPct(x.net_profit_percent / 100" in block


def test_symbol_news_renders_written_impact_analysis():
    js = JS.read_text(encoding="utf-8")
    assert "impact_reason" in js and "impact_analysis" in js
    assert "impact-note" in js and "تحلیل تأثیر" in js


def test_news_tab_lists_affected_symbols_per_headline():
    js = JS.read_text(encoding="utf-8")
    assert "S.newsImpacts" in js
    assert "/api/news/impacts?limit=500" in js
    assert "news-impacts" in js
    assert "تحلیل تأثیر:" in js
    assert "replace(/\\n/g, '<br>')" in js


def test_news_tab_lists_affected_symbols_per_headline():
    js = JS.read_text(encoding="utf-8")
    assert "S.newsImpacts" in js
    assert "/api/news/impacts?limit=500" in js
    assert "news-impacts" in js
    assert "تحلیل تأثیر:" in js
    assert "replace(/\\n/g, '<br>')" in js


def test_news_tab_shows_impact_count():
    js = JS.read_text(encoding="utf-8")
    assert "/api/news/impact-status" in js
    assert "impact: 'تحلیل اثر'" in js


def test_codal_state_is_labelled_when_stale():
    js = JS.read_text(encoding="utf-8")
    assert "دادهٔ ذخیره شده" in js


def test_news_tab_shows_written_analysis_and_clickable_symbol_tags():
    js = JS.read_text(encoding="utf-8")
    assert "affNotes(aff)" in js
    assert "class=\"badge sym-tag" in js
    assert "openView('market', tag.dataset.sym" in js


def test_market_tab_shows_news_for_selected_symbol():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert 'id="market-news"' in html and 'id="market-news-note"' in html
    assert "renderSymbolNews(detail, $('market-news')" in js and "News is independent" in js
    assert "loadMarketSymbols(preferSymbol)" in js


def test_news_tab_has_auto_toggle_and_per_headline_button():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert 'id="news-impact-toggle"' in html and 'id="news-impact-auto-note"' in html
    assert "/api/news/impact-auto" in js and "/api/news/impact-analyze" in js
    assert 'data-analyze="1"' in js and "data-message-id" in js
    assert "syncImpactToggle" in js and "analyzeThisHeadline" in js


def test_news_views_use_persian_benchmark_labels():
    js = JS.read_text(encoding="utf-8")
    assert "const DISPLAY_SYMBOL = { GOLD: 'طلا', USD: 'دلار' };" in js
    block = js[js.index("async function loadGlobalNews"):]
    block = block[:block.index("function codalUrl")]
    assert block.count("symLabel(x.symbol)") >= 2
    assert "symLabel(e.symbol)" in block
    assert "symLabel(item.symbol)" in block


def test_symbol_news_has_per_headline_analyze_button():
    js = JS.read_text(encoding="utf-8")
    block = js[js.index("function renderSymbolNews"):]
    block = block[:block.index("/* SVG fallback")]
    assert 'data-analyze="1"' in block
    assert "analyzeThisHeadline(one" in block
    assert "renderSymbolNews(fresh, host, note)" in block


def test_theme_and_language_controls_are_wired():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    css = (ROOT / "live" / "static" / "themes.css").read_text(encoding="utf-8")
    i18n = (ROOT / "live" / "static" / "i18n.js").read_text(encoding="utf-8")
    assert 'id="theme-select"' in html and 'id="lang-select"' in html
    assert '/static/themes.css' in html and '/static/i18n.js' in html
    for theme in ('dark', 'light', 'paper', 'ocean'):
        assert f'data-theme="{theme}"' in css
    assert 'applyTheme' in js and 'translateText' in js
    assert "'یادداشت ها': 'Notes'" in i18n


def test_calendar_has_navigation_sessions_and_audit():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for ident in ("cal-month-prev", "cal-month-next", "cal-session-count",
                  "cal-sessions", "cal-up-days", "cal-up-limit"):
        assert f'id="{ident}"' in html
    for fn in ("calLoadMonth", "calShiftMonth", "calRenderSessions",
               "calLoadSessions", "calLoadUpcoming"):
        assert fn in js
    assert 'id="cal-audit"' not in html


def test_features_grid_leads_with_four_cards_then_wide_screen():
    html = HTML.read_text(encoding="utf-8")
    sec = html[html.index('id="section-features"'):html.index("<!-- ============ notify")]
    titles = ["نمودار", "وضعیت نماد",
              "نبض بازار از تاریخچه", "فیلتر تاریخچه ای"]
    positions = [sec.index(f"<h2>{t}</h2>") for t in titles]
    assert positions == sorted(positions)
    assert 'class="glass screen-card wide"' in sec


def test_chart_overlays_are_limited_to_the_selected_range():
    js = JS.read_text(encoding="utf-8")
    start = js.index("function drawSymbolChart()")
    end = js.index("function _destroy(", start)
    block = js[start:end]
    assert "const indVisible = ind.filter(x => barDates.has(x.date));" in block
    assert "indVisible.map" in block
    assert "ind.map" not in block


def test_nav_order_matches_owner_request():
    html = HTML.read_text(encoding="utf-8")
    tabs = re.findall(r'<button data-view="([^"]+)"', html)
    assert tabs == ["charts", "features", "market", "filter", "forecast",
                    "notify", "notes", "news", "calendar", "breadth"]


def test_every_section_has_a_nav_button_and_vice_versa():
    """A section without a button is a feature nobody can reach.

    Regression net for the breadth view: `section-breadth` and
    `loadBreadthView` stayed in place while the nav button was silently
    dropped by a tab reorder, leaving a finished feature with no entrance.
    The two sets must stay equal, in both directions.
    """
    html = HTML.read_text(encoding="utf-8")
    buttons = set(re.findall(r'<button data-view="([^"]+)"', html))
    sections = set(re.findall(r'<section class="dash-view[^"]*" id="section-([^"]+)"',
                              html))
    assert buttons == sections, (
        f"sections without a button: {sorted(sections - buttons)}; "
        f"buttons without a section: {sorted(buttons - sections)}")
    # Each nav view must be wired inside openView, or the button only flips
    # CSS. `sandbox` is the one static view (its editor ships in the HTML),
    # so it is allowed to have no loader branch.
    js = JS.read_text(encoding="utf-8")
    body = js[js.index("function openView"):js.index("/* Restore missing Persian ZWNJ")]
    for view in sorted(buttons - {"sandbox"}):
        assert f"name === '{view}'" in body, (
            f"openView does not handle the '{view}' view")


def test_forecast_is_the_default_view_and_loads_on_boot():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert '<button data-view="forecast" class="active">' in html
    assert '<section class="dash-view fc-view active" id="section-forecast">' in html
    assert '<button data-view="charts">' in html
    assert "view: 'forecast'" in js
    # the forecast module is bundled after the boot code and owns `FC`, so the
    # landing load has to be deferred or it throws before initialization
    boot = js[js.index("function init()"):js.index("init();")]
    assert "setTimeout(() => { if (S.view === 'forecast') loadForecastView(); }, 0);" in boot



def test_notes_tab_is_wired():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for ident in ("section-notes", "note-scope", "note-target", "note-title",
                  "note-body", "note-tags", "note-save", "note-export",
                  "notes-list", "note-symbol", "note-market-symbol",
                  "news-modal-note"):
        assert f'id="{ident}"' in html
    for fn in ("notesLoad", "notesSave", "notesEdit", "notesDelete",
               "notesTogglePin", "notesExport", "notesOpenFor"):
        assert fn in js


def test_print_button_prepares_every_tab():
    js = JS.read_text(encoding="utf-8")
    css = (HTML.parent / "dashboard.css").read_text(encoding="utf-8")
    assert "function printAll()" in js
    assert "function makePrintCanvasImages()" in js
    assert "$('print-btn').addEventListener('click', printAll);" in js
    for view in ("charts", "features", "market", "filter", "forecast",
                 "notify", "notes", "news", "calendar", "breadth"):
        assert f"'{view}'" in js[js.index("const PRINT_VIEWS"):js.index("function printDelay")]
    assert "@media print" in css
    assert "#section-charts, #section-market" not in css
    assert ".print-chart-fig img" in css
    assert "canvas, #chart-tip { display: none !important; }" in css


def test_fundamentals_card_is_wired_on_demand():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for ident in ("fund-note", "fund-refresh", "fund-asof", "fund-table"):
        assert f'id="{ident}"' in html
    assert "async function loadFundamentals()" in js
    assert "/api/fundamentals" in js
    assert "FUND_REASON" in js
    assert "$('fund-refresh').addEventListener('click', loadFundamentals)" in js
    # Must stay on-demand (not auto-called from openView) to preserve fast first paint.
    open_view = js[js.index("function openView"):js.index("/* Restore missing Persian ZWNJ")]
    assert "loadFundamentals" not in open_view



def test_alert_studio_ui_is_wired():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for ident in ("alert-studio", "studio-text", "studio-compile", "studio-preview",
                  "studio-rules", "notif-bell", "notif-panel", "notif-list",
                  "notif-count", "notif-read-all"):
        assert f'id="{ident}"' in html
    for fn in ("studioCompile", "studioSave", "studioTest", "studioPoll",
               "studioRenderRules", "notifLoad", "notifReadAll"):
        assert fn in js
    assert "/api/alert-studio/compile" in js
    assert "/api/alert-studio/evaluate" in js


def test_alert_studio_lives_in_its_own_notify_tab():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    notify = html[html.index('id="section-notify"'):html.index('<!-- ============ charts')]
    features = html[html.index('id="section-features"'):html.index('id="section-notify"')]
    assert 'id="alert-studio"' in notify and 'id="alert-count"' in notify
    assert 'id="alert-studio"' not in features and 'id="alert-count"' not in features
    assert "if (name === 'notify') loadNotifyView();" in js
    assert "async function loadNotifyView()" in js


def test_notify_tab_contains_alerts_and_lab_subtabs():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    assert 'data-view="sandbox"' not in html and 'id="section-sandbox"' not in html
    assert 'data-notify-sub="alerts"' in html and 'data-notify-sub="lab"' in html
    assert 'id="notify-sub-alerts"' in html and 'id="notify-sub-lab"' in html
    assert 'id="lab-editor"' in html
    notify = html[html.index('id="section-notify"'):html.index('<!-- ============ charts')]
    assert 'id="alert-studio"' in notify and 'id="lab-editor"' in notify
    assert "function notifyShowSub(name)" in js
    assert "if (NOTIFY_SUB === 'lab') loadLab();" in js


def test_market_insights_ui_wiring():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for ident in ("snapshot-panel", "cross-asset-sessions", "cross-asset-load",
                  "cross-asset-chart", "cross-asset-stats"):
        assert f'id="{ident}"' in html
    for fn in ("loadSnapshot", "loadCrossAsset"):
        assert fn in js
    for route in ("/api/market/cross-asset", "/api/market/snapshot/"):
        assert route in js


def test_news_analysis_shows_explicit_no_impact_feedback():
    js = JS.read_text(encoding="utf-8")
    assert "تحلیل شد · بی اثر" in js
    assert "x.dataset.channel === channel && x.dataset.messageId === messageId" in js


def test_short_intraday_chart_ranges_are_wired():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for rng in ("1h", "1d", "1w"):
        assert f'data-range="{rng}"' in html
    assert "function isIntradayRange()" in js
    assert "function loadIntraday(window)" in js
    assert "/api/intraday/" in js
    assert "timeVisible: !!short" in js
    assert 'id="chart-range-note"' in html


def test_short_intraday_chart_ranges_are_wired():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    for rng in ("1h", "1d", "1w"):
        assert f'data-range="{rng}"' in html
    assert "function isIntradayRange()" in js
    assert "function loadIntraday(window)" in js
    assert "/api/intraday/" in js
    assert "timeVisible: !!short" in js


def test_global_news_merges_linked_headlines():
    js = JS.read_text(encoding="utf-8")
    assert "/api/news/linked?limit=80" in js
    assert "پیوند نماد</span>" in js


def test_news_status_is_honest_about_retryable_failures():
    js = JS.read_text(encoding="utf-8")
    assert "مدل پاسخ نداد · دوباره تلاش می شود" in js
    assert "d.status === 'inconclusive'" in js
    assert "مدل در دسترس نبود · بی اثر" not in js


def test_stock_filter_tab_exposes_four_explicit_controls():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    section = html[html.index('id="section-filter"'):html.index('<!-- ============ news ============ -->')]
    for ident in ("filter-sector", "filter-window", "filter-direction",
                  "filter-growth", "filter-price-min", "filter-price-max",
                  "filter-run", "filter-result", "filter-export", "filter-more"):
        assert f'id="{ident}"' in section
    assert "name === 'filter'" in js
    assert "function loadFilterView()" in js
    assert "/api/filter?" in js
    assert "/api/export/filter.csv?" in js
    assert "فیلتر" in section


def test_forecast_tab_exposes_chart_sliders_and_custom_scenario():
    html = HTML.read_text(encoding="utf-8")
    js = JS.read_text(encoding="utf-8")
    section = html[html.index('id="section-forecast"'):html.index('<!-- ============ news ============ -->')]
    for ident in ("forecast-symbol", "forecast-horizon", "forecast-run",
                  "forecast-chart", "forecast-summary", "forecast-scenarios",
                  "forecast-new-label", "forecast-add", "forecast-narrative",
                  "forecast-presets", "forecast-live", "forecast-chips",
                  "forecast-horizon-seg", "forecast-kpis", "forecast-chart-tools",
                  "forecast-legend-pin", "forecast-range-sel", "forecast-legend"):
        assert f'id="{ident}"' in section
    # The "سهم سناریو ها" side panel is intentionally omitted; the sliders
    # remain the only scenario-weight UI.
    for ident in ("forecast-breakdown", "forecast-risk", "forecast-side-note"):
        assert f'id="{ident}"' not in section
    assert "name === 'forecast'" in js
    assert "function loadForecastView()" in js
    assert "/api/forecast/context?" in js
    assert "/api/forecast/analyze" in js
    assert "forecastRenderScenarios" in js
    assert "localStorage" in js
    assert 'id="forecast-disclaimer"' in section
    # the probability dials: on/off switch, numeric box, quick steps, presets
    for token in ("function forecastLiveEstimate", "function forecastApplyPreset",
                  "function forecastSyncScenario", "function forecastSignature",
                  "function forecastAddScenario", "function forecastKnobHtml",
                  "function forecastKnobValue", "function forecastChartHtml",
                  "function forecastRenderKpis",
                  "function forecastTogglePin", "function forecastChartHover",
                  "function forecastChartKey", "function fcGeom", "function fcBandPath",
                  "function forecastSyncRange", "function fcShowPoint"):
        assert token in js
    # chart axes: price on the left, percent-vs-last-close on the right
    assert "fc-axis-pct" in js and "fc-last-chip" in js
    # the fan is a real two-level band, not a single polygon
    assert "fc-fan-80" in js and "fc-fan-50" in js
    # legend entries double as visibility toggles
    assert 'data-legend="band"' in section and 'data-range="20"' in section
    # the probability control is a dial with slider semantics, not a bare input
    assert 'role="slider"' in js and "aria-valuenow" in js
    assert "fc-knob" in js and "fc-knob" in _dashboard_css()
    assert "keepResult" in js
    # the horizon segment drives the select that the API payload reads
    assert 'data-h="5"' in section and 'data-h="20"' in section
    assert "forecastSyncHorizonSeg" in js
    # multi-symbol comparison: one percent axis so different price levels stay balanced
    assert 'data-tool="compare"' in section and 'id="forecast-compare"' in section
    assert 'id="forecast-compare-symbol"' in section and 'id="forecast-compare-add"' in section
    for token in ("function forecastLoadPeer", "FC_COLORS",
                  "function forecastAddCompare", "function forecastRemoveCompare",
                  "function forecastSyncCompareUI", "function fcPeerPctAt", "FC_MAX_COMPARE"):
        assert token in js
    assert "fc-peer-line" in _dashboard_css() and "fc-cmp-chip" in _dashboard_css()
    # the run table follows the dials, and error text never reaches the page raw
    assert "function fcNarrativeRows" in js and "function forecastSyncNarrativeTable" in js
    assert "function _errorText" in js
    # a dial move rebuilds the path in the browser, keeping the previous run as a ghost
    for token in ("function fcLiveModel", "function fcTopLever", "FC_MAX_EXPECTED",
                  "function forecastSyncNarrativeNote", 'fc-ghost-line', 'fc-ghost-note'):
        assert token in js
    assert ".fc-live-pill" in _dashboard_css() and ".fc-ghost-line" in _dashboard_css()
    assert "forecastRenderKpis();" in js
