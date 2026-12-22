"""Macro Scenario Simulator (Monte Carlo), Political Risk Index, and Market Regime Classifier.

Uses strictly stored local history:
- `data/raw/usd_daily.csv` & `data/raw/gold_daily.csv`
- `paper.db` (`bars_daily`, `instruments`, `news_raw`)

No buy/sell verdicts; outputs empirical sensitivities, Monte Carlo distributions
(P10/P25/P50/P75/P90), political tension series, and 4 market regime states.
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from live import config as cfg
from live import db as db_mod
from live import profiles

_POLITICAL_KEYWORDS = (
    "تحریم", "مذاکره", "مذاکرات", "توافق", "جنگ", "تنش", "حمله", "موشک",
    "اسنپ بک", "قطعنامه", "آتش بس", "هسته ای", "تهدید", "دیپلماسی", "ترامپ",
)


def _load_macro_series(raw_dir: Path | str | None = None) -> pd.DataFrame:
    rdir = Path(raw_dir) if raw_dir else (cfg.ROOT / "data" / "raw")
    frames = []
    for name, fname, col_candidates in (
        ("usd", "usd_daily.csv", ("usd_irr", "close", "usd", "price", "value")),
        ("gold", "gold_daily.csv", ("gold_irr", "close", "gold", "price", "value")),
    ):
        p = rdir / fname
        if not p.exists():
            continue
        try:
            df = pd.read_csv(p)
        except Exception:                                          # noqa: BLE001, S112
            continue
        date_col = next((c for c in df.columns if "date" in c.lower() or c.lower() in ("dt", "d_even")), None)
        val_col = next((c for c in col_candidates if c in df.columns), None)
        if not date_col or not val_col:
            continue
        s = pd.DataFrame({
            "date": pd.to_datetime(df[date_col], errors="coerce").dt.strftime("%Y-%m-%d"),
            name: pd.to_numeric(df[val_col], errors="coerce"),
        }).dropna()
        s = s.drop_duplicates("date").set_index("date")
        frames.append(s)

    if not frames:
        return pd.DataFrame(columns=["usd", "gold"])
    out = pd.concat(frames, axis=1).sort_index().ffill().dropna(how="all")
    return out


def _load_daily_returns(
    symbols: list[str] | None = None,
    *,
    db_path: Path | str | None = None,
    limit_days: int = 360,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (close_df, volume_df) indexed by YYYY-MM-DD."""
    wanted = list(symbols) if symbols else list(cfg.product_universe())
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        inst = {
            r["ins_code"]: r["symbol"]
            for r in con.execute("SELECT ins_code, symbol FROM instruments").fetchall()
            if r["symbol"] in set(wanted)
        }
        if not inst:
            return pd.DataFrame(), pd.DataFrame()
        ph = ",".join("?" for _ in inst)
        rows = con.execute(
            f"SELECT ins_code, d_even, close, volume FROM bars_daily"
            f" WHERE ins_code IN ({ph}) ORDER BY d_even ASC",
            tuple(inst.keys()),
        ).fetchall()
    finally:
        con.close()

    if not rows:
        return pd.DataFrame(), pd.DataFrame()
    recs = []
    for r in rows:
        d = str(r["d_even"])
        if len(d) == 8:
            d_iso = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        else:
            continue
        recs.append({
            "date": d_iso,
            "symbol": inst[r["ins_code"]],
            "close": float(r["close"] or 0),
            "volume": float(r["volume"] or 0),
        })
    if not recs:
        return pd.DataFrame(), pd.DataFrame()
    df = pd.DataFrame(recs)
    closes = df.pivot_table(index="date", columns="symbol", values="close", aggfunc="last").sort_index()
    vols = df.pivot_table(index="date", columns="symbol", values="volume", aggfunc="last").sort_index()
    if len(closes) > limit_days:
        closes = closes.iloc[-limit_days:]
        vols = vols.iloc[-limit_days:]
    return closes, vols


def political_risk_index(*, db_path: Path | str | None = None,
                         days: int = 90) -> dict[str, Any]:
    """Build daily 0..100 Political Tension Index from news_raw and link to market returns."""
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        rows = con.execute(
            "SELECT substr(COALESCE(posted_at, fetched_at, ''), 1, 10) AS d, text"
            " FROM news_raw WHERE COALESCE(posted_at, fetched_at, '') != ''"
            " ORDER BY d DESC LIMIT 6000"
        ).fetchall()
    finally:
        con.close()

    by_day: dict[str, dict[str, int]] = {}
    for r in rows:
        d = str(r["d"] or "")
        if len(d) != 10:
            continue
        bucket = by_day.setdefault(d, {"total": 0, "pol": 0})
        bucket["total"] += 1
        txt = str(r["text"] or "")
        if any(kw in txt for kw in _POLITICAL_KEYWORDS):
            bucket["pol"] += 1

    series = []
    for d in sorted(by_day.keys())[-days:]:
        tot = max(1, by_day[d]["total"])
        ratio = by_day[d]["pol"] / tot
        idx = round(min(100.0, ratio * 250.0), 1)
        series.append({"date": d, "index": idx, "political_msgs": by_day[d]["pol"], "total_msgs": tot})

    closes, _ = _load_daily_returns(db_path=db_path, limit_days=max(days, 180))
    corr: float | None = None
    high_tension_avg_5d: float | None = None
    calm_avg_5d: float | None = None
    if not closes.empty and series:
        ew_idx = closes.pct_change(fill_method=None).mean(axis=1).dropna()
        fwd_5d = (closes.shift(-5) / closes - 1.0).mean(axis=1).dropna() * 100.0
        pol_s = pd.Series({x["date"]: x["index"] for x in series})
        aligned = pd.DataFrame({"pol": pol_s, "ret1": ew_idx * 100.0, "fwd5": fwd_5d}).dropna()
        if len(aligned) >= 8 and aligned["pol"].std() > 0:
            corr = round(float(aligned["pol"].corr(aligned["ret1"])), 3)
            hi = aligned[aligned["pol"] >= 40.0]["fwd5"]
            lo = aligned[aligned["pol"] < 20.0]["fwd5"]
            if len(hi) >= 2:
                high_tension_avg_5d = round(float(hi.mean()), 2)
            if len(lo) >= 2:
                calm_avg_5d = round(float(lo.mean()), 2)

    cur_idx = series[-1]["index"] if series else 0.0
    level = "بالا" if cur_idx >= 55 else ("متوسط" if cur_idx >= 25 else "آرام")
    return {
        "ok": True,
        "current_index": cur_idx,
        "level": level,
        "corr_with_market": corr,
        "high_tension_avg_5d_pct": high_tension_avg_5d,
        "calm_avg_5d_pct": calm_avg_5d,
        "series": series[-45:],
        "note": "شاخص تنش سیاسی از فراوانی خبر های ژئوپلیتیکی/تحریمی در اخبار ذخیره شده ساخته می شود.",
    }


def detect_market_regime(*, db_path: Path | str | None = None,
                         lookback_days: int = 240) -> dict[str, Any]:
    """Classify market sessions into 4 regimes + compute sector stats per regime."""
    closes, vols = _load_daily_returns(db_path=db_path, limit_days=lookback_days)
    if closes.empty or len(closes) < 10:
        return {
            "ok": True,
            "current": {"regime": "نامشخص", "label": "داده تاریخچه ای کافی نیست"},
            "regimes": [],
            "history": [],
        }

    rets = closes.pct_change(fill_method=None)
    breadth_pos = (rets > 0).mean(axis=1)
    ew_ret = rets.mean(axis=1)
    vol_20 = ew_ret.rolling(20, min_periods=5).std() * math.sqrt(252)
    tot_vol = vols.sum(axis=1)
    vol_ratio = tot_vol / tot_vol.rolling(20, min_periods=5).mean().replace(0, np.nan)

    rows = []
    for dt in closes.index[5:]:
        b = float(breadth_pos.get(dt) or 0.5)
        v_ann = float(vol_20.get(dt) or 0.25)
        vr = float(vol_ratio.get(dt) or 1.0)
        mr = float(ew_ret.get(dt) or 0.0) * 100.0
        if math.isnan(vr):
            vr = 1.0
        if math.isnan(v_ann):
            v_ann = 0.25

        if b < 0.35 and (mr < -0.7 or v_ann > 0.35):
            reg = "panic"
            label = "وحشت و فشار فروش"
        elif vr >= 1.35 and (v_ann >= 0.30 or abs(mr) >= 1.2):
            reg = "euphoria"
            label = "هیجانی / پرحجم"
        elif vr < 0.85 and abs(mr) < 0.7:
            reg = "stagnation"
            label = "رکود کم حجم"
        else:
            reg = "bull_balanced"
            label = "رونق متعادل"

        rows.append({
            "date": str(dt),
            "regime": reg,
            "label": label,
            "breadth_pct": round(b * 100.0, 1),
            "market_ret_pct": round(mr, 2),
            "volume_ratio": round(vr, 2),
            "ann_vol_pct": round(v_ann * 100.0, 1),
        })

    # Per-regime stats (forward 5-day return & top sectors in that regime)
    fwd5_df = (closes.shift(-5) / closes - 1.0) * 100.0
    reg_df = pd.DataFrame(rows).set_index("date")
    sector_map = {sym: (profiles.get(sym).get("sector") or "سایر") for sym in closes.columns}

    summary = []
    for code, fa in (
        ("stagnation", "رکود کم حجم"),
        ("bull_balanced", "رونق متعادل"),
        ("euphoria", "هیجانی / پرحجم"),
        ("panic", "وحشت و فشار فروش"),
    ):
        dates = reg_df[reg_df["regime"] == code].index.tolist()
        if not dates:
            summary.append({"regime": code, "label": fa, "sessions": 0,
                            "avg_next_5d_pct": None, "top_sectors": []})
            continue
        sub_f5 = fwd5_df.loc[fwd5_df.index.isin(dates)]
        avg_5d = round(float(sub_f5.mean(axis=1).mean()), 2) if not sub_f5.dropna(how="all").empty else None

        sec_avgs: dict[str, list[float]] = {}
        for sym in sub_f5.columns:
            val = sub_f5[sym].dropna()
            if not val.empty:
                sec_avgs.setdefault(sector_map.get(sym, "سایر"), []).append(float(val.mean()))
        top_secs = sorted(
            ({"sector": sec, "avg_5d_pct": round(sum(vs) / len(vs), 2)}
             for sec, vs in sec_avgs.items()),
            key=lambda x: -x["avg_5d_pct"],
        )[:3]
        summary.append({
            "regime": code,
            "label": fa,
            "sessions": len(dates),
            "share_pct": round(100.0 * len(dates) / max(1, len(rows)), 1),
            "avg_next_5d_pct": avg_5d,
            "top_sectors": top_secs,
        })

    cur = rows[-1] if rows else {"regime": "stagnation", "label": "نامشخص"}
    return {
        "ok": True,
        "current": cur,
        "regimes": summary,
        "history": rows[-40:],
        "note": "تشخیص فاز بازار توصیفی و آماری است و جهت مقایسهٔ شرایط تاریخی ارائه می شود.",
    }


def simulate_macro_scenario(
    *,
    usd_pct: float = 0.0,
    gold_pct: float = 0.0,
    index_pct: float = 0.0,
    political_shock: float = 0.0,
    horizon_days: int = 20,
    n_sims: int = 600,
    symbols: list[str] | None = None,
    db_path: Path | str | None = None,
    raw_dir: Path | str | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    """Monte Carlo scenario simulator based on historical USD/Gold/Index betas."""
    closes, _ = _load_daily_returns(symbols=symbols, db_path=db_path, limit_days=300)
    macro = _load_macro_series(raw_dir=raw_dir)
    if closes.empty or len(closes) < 20:
        return {"ok": False, "error": "داده تاریخچه ای کافی برای شبیه سازی کلان موجود نیست"}

    sym_rets = closes.pct_change(fill_method=None).dropna(how="all")
    ew_mkt = sym_rets.mean(axis=1)

    m_rets = macro.pct_change(fill_method=None).dropna(how="all") if not macro.empty else pd.DataFrame(index=sym_rets.index)
    factors = pd.DataFrame({"mkt": ew_mkt})
    if "usd" in m_rets.columns:
        factors["usd"] = m_rets["usd"]
    if "gold" in m_rets.columns:
        factors["gold"] = m_rets["gold"]
    factors = factors.dropna(how="all").fillna(0.0)

    shock_usd = float(usd_pct) / 100.0
    shock_gold = float(gold_pct) / 100.0
    shock_mkt = float(index_pct) / 100.0
    pol_adj = -float(political_shock) * 0.002  # e.g., +10 political tension ~ -2% stress drift
    h_days = max(1, min(90, int(horizon_days)))
    sims = max(100, min(2000, int(n_sims)))

    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)

    results: list[dict[str, Any]] = []
    sector_buckets: dict[str, list[float]] = {}

    for sym in closes.columns:
        s = sym_rets[sym].dropna()
        common = s.index.intersection(factors.index)
        if len(common) < 20:
            continue
        y = s.loc[common].values
        X_cols = [np.ones(len(common)), factors.loc[common, "mkt"].values]
        factor_names = ["const", "mkt"]
        if "usd" in factors.columns:
            X_cols.append(factors.loc[common, "usd"].values)
            factor_names.append("usd")
        if "gold" in factors.columns:
            X_cols.append(factors.loc[common, "gold"].values)
            factor_names.append("gold")
        X = np.column_stack(X_cols)
        betas, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
        resid = y - X @ betas
        resid_std = float(np.std(resid)) if len(resid) > 2 else 0.02
        beta_map = dict(zip(factor_names, betas))

        expected_shift = (
            beta_map.get("mkt", 0.0) * shock_mkt
            + beta_map.get("usd", 0.0) * shock_usd
            + beta_map.get("gold", 0.0) * shock_gold
            + pol_adj
        )
        # Monte Carlo paths over horizon_days
        noise = np_rng.normal(0.0, max(0.002, resid_std), size=(sims, h_days))
        daily_drift = expected_shift / h_days
        path_rets = (np.prod(1.0 + daily_drift + noise, axis=1) - 1.0) * 100.0
        p10, p25, p50, p75, p90 = [round(float(v), 2) for v in np.percentile(path_rets, [10, 25, 50, 75, 90])]

        sector = profiles.get(sym).get("sector") or ("صندوق طلا" if sym == "عیار" else "بورس تهران")
        sector_buckets.setdefault(sector, []).append(p50)
        results.append({
            "symbol": sym,
            "sector": sector,
            "beta_usd": round(float(beta_map.get("usd", 0.0)), 3),
            "beta_gold": round(float(beta_map.get("gold", 0.0)), 3),
            "beta_market": round(float(beta_map.get("mkt", 0.0)), 3),
            "p10": p10,
            "p25": p25,
            "p50": p50,
            "p75": p75,
            "p90": p90,
        })

    results.sort(key=lambda x: -x["p50"])
    sector_summary = sorted(
        ({"sector": sec, "median_p50_pct": round(sum(vs) / len(vs), 2), "count": len(vs)}
         for sec, vs in sector_buckets.items()),
        key=lambda x: -x["median_p50_pct"],
    )
    _ = rng  # deterministic seed preserved
    return {
        "ok": True,
        "inputs": {
            "usd_pct": usd_pct,
            "gold_pct": gold_pct,
            "index_pct": index_pct,
            "political_shock": political_shock,
            "horizon_days": h_days,
            "n_sims": sims,
        },
        "symbols": results,
        "sectors": sector_summary,
        "note": "خروجی، توزیع آماری مونت کارلو بر اساس همبستگی تاریخی است و پیش بینی قطعی یا توصیه معامله نیست.",
    }
