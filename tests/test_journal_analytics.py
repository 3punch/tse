"""Tests for Journal MAE/MFE, Tiltmeter, What-If, Coin-Flip, Replay, and Q&A."""

from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from live import api
from live import api_features as F
from live import journal as J
from live import journal_analytics as JA


def _store(dirpath, symbol: str, prices: list[float], start: str = "2024-01-01"):
    rows = []
    for i, px in enumerate(prices):
        day = pd.Timestamp(start) + pd.Timedelta(days=i)
        rows.append({"DateTime": day.replace(hour=6, minute=10),
                     "Open": px, "High": px, "Low": px, "Close": px,
                     "Volume": 0, "TradeCount": 1, "Symbol": symbol})
        rows.append({"DateTime": day.replace(hour=9, minute=0),
                     "Open": px, "High": px + 1, "Low": px - 1, "Close": px,
                     "Volume": 1000, "TradeCount": 5, "Symbol": symbol})
    pd.DataFrame(rows).sort_values("DateTime").to_parquet(
        dirpath / f"{symbol}.parquet", index=False)


@pytest.fixture
def bars(tmp_path):
    d = tmp_path / "bars"
    d.mkdir()
    _store(d, "عیار", [1000.0] * 30)
    # Drops -10% (100 -> 90), rallies +20% (120), ends at 110 (+10%)
    prices = [100.0, 100.0, 90.0, 120.0, 110.0] + [110.0 + i for i in range(25)]
    _store(d, "فولاد", prices)
    return d


@pytest.fixture(autouse=True)
def _iso_journal(tmp_path, monkeypatch):
    p = tmp_path / "journal.json"
    monkeypatch.setattr(J, "JOURNAL_PATH", p)
    monkeypatch.setattr(F, "JOURNAL_PATH", p)
    return p


def test_mae_mfe_and_discipline_tag_on_resolve(bars):
    entry = J.validate({
        "symbol": "فولاد",
        "action": "buy_paper",
        "reason": "شکست مقاومت با حجم بالای میانگین",
        "exit_condition": 85.0,
        "horizon_sessions": 3,
        "discipline_tag": "planned",
    }, universe=["فولاد", "عیار"])
    from datetime import datetime
    data, row = J.add(J.load(), entry, now=datetime(2024, 1, 1, 12, 0))
    data, counts = J.resolve(data, bars_dir=bars)
    assert counts["resolved"] == 1
    done = data["entries"][0]
    assert done["discipline_tag"] == "planned"
    assert done["entry_price"] == 100.0
    assert done["exit_price"] == 110.0
    assert done["mae_pct"] == -10.0
    assert done["mfe_pct"] == 20.0
    assert done["return_pct"] == 10.0


def test_tiltmeter_and_what_if_counterfactual():
    entries = [
        {"id": "1", "symbol": "فولاد", "action": "buy_paper",
         "discipline_tag": "planned", "condition_broken": False,
         "return_pct": 12.0, "status": "resolved"},
        {"id": "2", "symbol": "فولاد", "action": "buy_paper",
         "discipline_tag": "fomo", "condition_broken": True,
         "return_pct": -8.0, "status": "resolved"},
        {"id": "3", "symbol": "وبملت", "action": "buy_paper",
         "discipline_tag": "revenge", "condition_broken": False,
         "return_pct": -4.0, "status": "resolved"},
    ]
    tilt = JA.tiltmeter(entries)
    assert tilt["score"] == 33.3
    assert tilt["state"] == "tilted"
    assert tilt["planned_count"] == 1 and tilt["unplanned_count"] == 2

    wi = JA.what_if_discipline(entries)
    assert wi["removed_count"] == 2
    assert wi["actual_mean_return_pct"] == 0.0
    assert wi["disciplined_mean_return_pct"] == 12.0
    assert wi["delta_return_pct"] == 12.0
    assert wi["enough"] is True
    assert "excess" not in str(wi), "the what-if no longer scores against gold"
    planned_tag = next(t for t in tilt["by_tag"] if t["tag"] == "planned")
    assert planned_tag["mean_return_pct"] == 12.0
    assert planned_tag["positive_count"] == 1


def test_coin_flip_and_replay_and_qa(bars):
    from datetime import datetime
    e = J.validate({
        "symbol": "فولاد", "action": "buy_paper",
        "reason": "بررسی الگوی بازگشت از کف",
        "exit_condition": 85.0, "horizon_sessions": 3,
        "discipline_tag": "planned",
    }, universe=["فولاد", "عیار"])
    data, row = J.add(J.load(), e, now=datetime(2024, 1, 1, 12, 0))
    data, _ = J.resolve(data, bars_dir=bars)

    cf = JA.coin_flip_baseline(data["entries"], bars_dir=bars, trials=40, seed=7)
    assert cf["ready"] is True
    assert cf["trials"] == 40
    assert cf["conclusive"] is False
    assert cf["random_mean_return_pct"] is not None
    assert cf["actual_mean_return_pct"] == 10.0

    rep = JA.replay_entry(data["entries"][0], bars_dir=bars)
    assert rep["ok"] is True
    assert len(rep["bars"]) >= 4
    assert rep["entry"]["mae_pct"] == -10.0
    assert rep["entry"]["mfe_pct"] == 20.0
    assert rep["entry"]["symbol_return_pct"] == 10.0
    assert "excess_pct" not in rep["entry"]

    qa_det = JA.journal_qa("عملکردم چطور بوده؟", data, use_llm=False)
    assert qa_det["ok"] is True and qa_det["engine"] == "deterministic"
    assert "MAE" in qa_det["answer"]

    qa_llm = JA.journal_qa(
        "کدام تگ بهتر بود؟", data, use_llm=True,
        client=lambda p, s: {"answer": "تصمیم طبق برنامه بهتر بوده است."})
    assert qa_llm["engine"] == "llm" and "برنامه" in qa_llm["answer"]


def test_journal_analytics_routes(bars, monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(F, "BARS_DIR", bars)
    e = J.validate({
        "symbol": "فولاد", "action": "buy_paper",
        "reason": "بررسی ورود روی حمایت معتبر",
        "exit_condition": 85.0, "horizon_sessions": 3,
    }, universe=["فولاد", "عیار"])
    data, row = J.add(J.load(), e, now=datetime(2024, 1, 1, 12, 0))
    data, _ = J.resolve(data, bars_dir=bars)
    J.save(data)

    c = TestClient(api.app)
    r_an = c.get("/api/journal/analytics")
    assert r_an.status_code == 200 and r_an.json()["tiltmeter"]["total"] == 1

    r_rep = c.get(f"/api/journal/replay/{row['id']}")
    assert r_rep.status_code == 200 and r_rep.json()["ok"] is True

    r_qa = c.post("/api/journal/qa", json={"question": "خلاصه بده", "use_llm": False})
    assert r_qa.status_code == 200 and r_qa.json()["ok"] is True
