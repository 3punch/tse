"""GOLD and USD reuse the symbol views without entering the trading universe."""

from __future__ import annotations

from live import benchmark_view
from live.config import BENCHMARKS


def test_benchmark_series_and_quotes():
    for sym in BENCHMARKS:
        rows = benchmark_view.candles(sym, 40)
        assert len(rows) == 40
        assert rows[-1]["date"] <= rows[-1]["date"]
        assert rows[-1]["close"] > 0
        q = benchmark_view.quote(sym)
        assert q["last"] > 0 and q["ref"] > 0


def test_benchmark_indicators_shape():
    for sym in BENCHMARKS:
        d = benchmark_view.indicators(sym, days=60)
        assert d["ok"] and d["symbol"] == sym
        assert 30 <= len(d["items"]) <= 60
        assert set(("close", "sma20", "rsi14", "macd")) <= set(d["summary"])


def test_benchmark_detail_is_display_only(monkeypatch):
    class Dummy:
        def __enter__(self): return object()
        def __exit__(self, *args): return False
    monkeypatch.setattr(benchmark_view.db, "connect", lambda: Dummy())
    monkeypatch.setattr(benchmark_view.symbols, "headlines_for", lambda *a, **k: [])
    d = benchmark_view.detail("GOLD", candles_n=30)
    assert d["is_benchmark"] is True
    assert d["tradability"] == "benchmark"
    assert d["exchange_events"] == [] and d["decisions"] == []
    assert d["profile"]["sector"] == "کالای سرمایه ای"


def test_gold_is_18k_gram_series():
    from live import profiles
    q = benchmark_view.quote("GOLD")
    assert q["last"] > 100_000_000  # rial per gram, not a normalized index
    assert profiles.get("GOLD")["name"] == "طلا"
    assert profiles.get("GOLD")["source_url"].endswith("geram18.parquet")
