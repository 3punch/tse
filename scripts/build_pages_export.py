"""Export the real dashboard UI as a self-contained static Cloudflare Pages site.

Captures GET responses from the authenticated local Docker web service, injects
a fetch shim that serves those responses (plus precomputed Kaggle qwen3:14b
forecast results), and writes a deployable ``pages_deploy/`` directory.

No credentials are embedded in the exported site.

Usage:
    python scripts/build_pages_export.py
    TSE_STATIC_ORIGIN=http://127.0.0.1:8000 python scripts/build_pages_export.py
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("TSE_DB_PATH", str(ROOT / "runtime_db" / "paper.db"))
ORIGIN = os.environ.get("TSE_STATIC_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
STATIC = ROOT / "live" / "static"
OUT = ROOT / "pages_deploy"

ENDPOINTS = (
    "/api/system/status", "/api/config", "/api/symbols", "/api/bourse/status",
    "/api/market/breadth/latest", "/api/bourse/heatmap",
    "/api/bourse/screener?preset=value&limit=35", "/api/news/impacts",
    "/api/news/linked", "/api/filter?", "/api/calendar/today",
    "/api/calendar/month", "/api/alerts/rules", "/api/market/composite?sessions=250",
    "/api/calendar/upcoming?days=14", "/api/calendar/sessions?count=10",
)
SYMBOL_ENDPOINTS = (
    "/api/forecast/context?symbol={sym}",
    "/api/bourse/indicators?symbol={sym}",
    "/api/bourse/book?symbol={sym}",
    "/api/bourse/flow?symbol={sym}",
)

SHIM = r"""/* Static read-only API shim: serves captured local responses offline. */
(function () {
  const B = window.TSE_API_BUNDLE || {};
  const R = B.responses || {};
  const F = B.forecast_results || {};
  const jsonResp = (data, status) => new Response(JSON.stringify(data), {
    status: status || 200,
    headers: { "Content-Type": "application/json; charset=utf-8" }
  });
  function find(path) {
    if (Object.prototype.hasOwnProperty.call(R, path)) return R[path];
    const base = path.split("?")[0];
    if (Object.prototype.hasOwnProperty.call(R, base)) return R[base];
    for (const k of Object.keys(R)) {
      if (k.split("?")[0] === base) return R[k];
    }
    return null;
  }
  const origFetch = window.fetch ? window.fetch.bind(window) : null;
  window.fetch = function (input, init) {
    let raw = typeof input === "string" ? input : (input && input.url) || "";
    if (raw.startsWith("/")) raw = location.origin + raw;
    let u;
    try { u = new URL(raw, location.origin); }
    catch (e) { return origFetch ? origFetch(input, init) : Promise.reject(e); }
    if (u.origin !== location.origin || !u.pathname.startsWith("/api/")) {
      return origFetch ? origFetch(input, init) : Promise.reject(new Error("fetch unavailable"));
    }
    const method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
    const p = u.pathname;
    if (p === "/api/auth/status") {
      return Promise.resolve(jsonResp({ ok: true, enabled: false, authenticated: true,
                                        username: null, static: true }));
    }
    if (p === "/api/auth/login") return Promise.resolve(jsonResp({ ok: true, static: true }));
    if (p === "/api/forecast/analyze" && method === "POST") {
      let sym = "فولاد";
      try { sym = (JSON.parse((init && init.body) || "{}").symbol) || sym; } catch (e) {}
      return Promise.resolve(jsonResp({ ok: true, status: "queued",
                                        job_id: "static-" + encodeURIComponent(sym) }));
    }
    const m = p.match(/^\/api\/forecast\/analyze\/(.+)$/);
    if (m) {
      const sym = decodeURIComponent(m[1].replace(/^static-/, ""));
      const res = F[sym];
      return Promise.resolve(jsonResp(res ? { ok: true, status: "done", result: res }
                                          : { ok: false, status: "error",
                                              error: "خروجی مدل برای این نماد ثبت نشده است" }));
    }
    const hit = find(p + u.search);
    if (hit !== null) return Promise.resolve(jsonResp(hit));
    if (method !== "GET") {
      return Promise.resolve(jsonResp({ ok: false, error: "نسخه استاتیک فقطخواندنی است" }, 405));
    }
    return Promise.resolve(jsonResp({ ok: true, static: true, items: [], data: [], rows: [] }));
  };
})();
"""


def safe_json(data: dict) -> str:
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            .replace("</", "<\\/")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def forecast_results() -> dict:
    """Full parsed forecast payloads from imported Kaggle results."""
    from live import forecast as FC

    db_path = Path(os.environ["TSE_DB_PATH"])
    if not db_path.exists():
        return {}
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT model, symbol, horizon, as_of, last_price, raw FROM kaggle_forecast"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        con.close()

    out: dict = {}
    for r in rows:
        try:
            req = FC.validate_request({
                "symbol": r["symbol"], "horizon": r["horizon"] or 20,
                "scenarios": FC.default_scenarios(),
            })
            ctx = FC.symbol_context(r["symbol"])
            if (str(ctx["as_of"]) != str(r["as_of"]) or
                    abs(float(ctx["last_price"]) - float(r["last_price"] or 0)) > 0.01):
                ctx = {"symbol": r["symbol"], "name": r["symbol"], "sector": "",
                       "as_of": r["as_of"], "last_price": float(r["last_price"] or 0),
                       "history": [], "_vol20": 0.02}
            parsed = FC.parse_model_output(str(r["raw"]), ctx, req)
            parsed["model"] = "kaggle/" + str(r["model"])
            parsed["source"] = "kaggle"
            out[r["symbol"]] = parsed
        except Exception:  # noqa: BLE001
            continue
    return out


def capture(session: requests.Session) -> dict:
    responses: dict = {}
    paths = list(ENDPOINTS)
    # Context for the symbols that have real Kaggle forecasts, plus the top defaults.
    syms = list(forecast_results().keys())[:10] or ["فولاد", "فملی", "خودرو"]
    for sym in syms:
        from urllib.parse import quote
        for tpl in SYMBOL_ENDPOINTS:
            paths.append(tpl.format(sym=quote(sym)))
    for p in dict.fromkeys(paths):
        try:
            r = session.get(ORIGIN + p, timeout=12)
            if r.ok:
                responses[p] = r.json()
        except (requests.RequestException, ValueError):
            continue
    return responses


def main() -> None:
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(("TSE_WEB_USER=", "TSE_WEB_PASSWORD=")):
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    session = requests.Session()
    login = session.post(ORIGIN + "/api/auth/login", json={
        "username": env.get("TSE_WEB_USER"), "password": env.get("TSE_WEB_PASSWORD"),
    }, timeout=10)
    if not login.ok:
        raise RuntimeError(f"local login failed: {login.status_code} {login.text[:120]}")

    responses = capture(session)
    bundle = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "static": True,
        "notice": "نسخهٔ استاتیک فقطخواندنی از داشبورد اصلی — داده ها آخرین باری است که روی کامپیوتر محلی جمعآوری شدهاند.",
        "responses": responses,
        "forecast_results": forecast_results(),
    }
    print(f"Captured {len(responses)} endpoints and {len(bundle['forecast_results'])} AI forecasts")

    if OUT.exists():
        shutil.rmtree(OUT)
    static_out = OUT / "static"
    shutil.copytree(STATIC, static_out, ignore=shutil.ignore_patterns(
        "modules", "*.bak-*", "sw.js"))
    (OUT / "api_shim.js").write_text(SHIM, encoding="utf-8")
    (OUT / "api_bundle.js").write_text("window.TSE_API_BUNDLE=" + safe_json(bundle) + ";\n",
                                       encoding="utf-8")

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    # Strip analytics / service worker registration for a clean static host.
    lines = []
    for line in html.splitlines(keepends=True):
        if "analytics.global.js" in line or "serviceWorker.register" in line:
            continue
        lines.append(line)
    html = "".join(lines)

    inject = ('<script src="/api_bundle.js"></script>\n'
              '<script src="/api_shim.js"></script>\n')
    marker = '<script src="/static/app.js'
    assert marker in html, "app.js script tag not found"
    html = html.replace(marker, inject + marker, 1)
    banner = ('<div id="tse-static-banner" style="background:#2a2315;color:#ffd591;'
              'border-bottom:1px solid #6b4f25;padding:6px 16px;font-size:12px;text-align:center">'
              'نسخهٔ استاتیک فقطخواندنی · آخرین بروزرسانی: ' +
              bundle["generated_at"] + ' · پیشبینی مدل: qwen3:14b (Kaggle)</div>')
    html = html.replace("<body>", "<body>\n" + banner, 1)
    (OUT / "index.html").write_text(html, encoding="utf-8")

    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"Built {OUT} ({total} bytes total, {len(list(OUT.rglob('*')))} files)")


if __name__ == "__main__":
    main()
