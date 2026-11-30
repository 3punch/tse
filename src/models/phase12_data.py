"""phase12_data.py — multi-asset data fusion layer (Phase 12 iteration 1)."""
import logging
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET = REPO_ROOT / ".cache" / "phase8" / "dataset_1d.parquet"

SECTOR_MAP = {
    "Petro": ["تاپیکو", "شبندر", "شتران", "شستا", "شپنا", "فارس",
              "پارس", "پارسان", "مارون"],
    "Felez": ["فملی", "فولاد", "میدکو", "وغدیر", "کگل", "کگهر", "کچاد"],
    "FinAuto": ["وامید", "وبملت", "بپاس", "خودرو"],
}

IRAN_CPI = {2021: 43.39, 2022: 43.49, 2023: 44.58, 2024: 32.46,
            2025: 42.17, 2026: 38.0}

logger = logging.getLogger("phase12_data")


def try_fetch_tgju_gold(cal: pd.DatetimeIndex) -> Optional[pd.Series]:
    """Attempt a live TGJU gold history fetch; fail loudly -> None."""
    import urllib.request
    for url in ("https://api.tgju.org/v1/market/history/gold",
                "https://www.tgju.org/history/geram18"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tse/12"})
            with urllib.request.urlopen(req, timeout=4) as r:
                if r.status == 200 and "geram" in r.read(200).decode(
                        "utf8", "ignore").lower():
                    pass
        except Exception as exc:  # noqa: BLE001 - stub must never crash
            logger.warning("gold fetch %s failed: %s", url, exc)
            continue
    logger.warning("TGJU exposes no history endpoint -> synthetic fallback")
    return None


def try_fetch_usd(cal: pd.DatetimeIndex) -> Optional[pd.Series]:
    """Attempt a live free-market USD fetch; fail loudly -> None."""
    import urllib.request
    for url in ("https://brsapi.ir/FreeTsetmcBourseApi/Api/v1/Dollar",
                "https://nerkh.ir/usd/history"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tse/12"})
            with urllib.request.urlopen(req, timeout=4) as r:
                if r.status == 200:
                    pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("usd fetch %s failed: %s", url, exc)
            continue
    logger.warning("no USD history endpoint -> synthetic fallback")
    return None


def _cpi_daily_rate(dates: pd.DatetimeIndex) -> pd.Series:
    rates = dates.year.map(lambda y: IRAN_CPI.get(int(y), 38.0) / 100.0)
    return pd.Series(np.power(1.0 + np.asarray(rates, float), 1.0 / 252.0)
                     - 1.0, index=dates)


def synthetic_leg(cal: pd.DatetimeIndex, kind: str, seed: int) -> pd.Series:
    """CPI-anchored random-walk proxy. NEVER presented as measured data."""
    rng = np.random.default_rng(seed)
    drift = _cpi_daily_rate(cal)
    vol = 0.011  # same vol for gold/usd plumbing; no leg gets a free edge
    shocks = rng.normal(0, 1, len(cal))
    rets = drift.values + vol * shocks
    px = 100.0 * np.cumprod(1.0 + rets)
    return pd.Series(px, index=cal, name=kind)


def load_csv_leg(path, cal: pd.DatetimeIndex,
                 name: str) -> Tuple[pd.Series, bool]:
    """Load a real date,close CSV aligned to cal; (series, is_synthetic)."""
    if path:
        df = pd.read_csv(path)
        col = "close" if "close" in df.columns else df.columns[1]
        s = pd.Series(pd.to_numeric(df[col], errors="coerce").values,
                      index=pd.to_datetime(df[df.columns[0]])).sort_index()
        s = s.reindex(cal).ffill().bfill()
        logger.info("loaded REAL %s leg from %s (%d bars)", name, path,
                    int(s.notna().sum()))
        return s.rename(name), False
    live = (try_fetch_tgju_gold(cal) if name == "GOLD"
            else try_fetch_usd(cal))
    if live is not None:
        return live.reindex(cal).ffill().bfill().rename(name), False
    seed = 7 if name == "GOLD" else 11
    logger.warning("SYNTHETIC %s fallback in use (seed %d)", name, seed)

    return synthetic_leg(cal, name.lower(), seed), True


def build_matrix(dataset: Path = DATASET, gold_csv=None,
                 usd_csv=None) -> Tuple[pd.DataFrame, Dict]:
    """Build the unified daily multi-asset matrix on the TSE calendar."""
    d = pd.read_parquet(dataset)
    d["DateTime"] = pd.to_datetime(d["DateTime"])
    px = (d.pivot(index="DateTime", columns="Symbol", values="Close")
           .sort_index())
    cal = px.index
    pxf = px.ffill(limit=5)
    cov = pxf.notna().mean(axis=1)
    cal_use = cal[cov >= 0.7]
    pxf = pxf.loc[cal_use]
    tse_ew = pxf.mean(axis=1, skipna=True).rename("TSE_EW")
    legs = {"TSE_EW": tse_ew}
    for sec, syms in SECTOR_MAP.items():
        have = [s for s in syms if s in pxf.columns]
        if have:
            legs["SEC_" + sec] = pxf[have].mean(axis=1, skipna=True)
    tse_ret = tse_ew.pct_change()
    locked = (tse_ret.abs() >= 0.065).fillna(False)
    breadth = (pxf.gt(pxf.rolling(20).mean())).mean(axis=1, skipna=True)
    m = pd.DataFrame({"TSE_EW": tse_ew})
    for k, v in legs.items():
        if k != "TSE_EW":
            m[k] = v
    gold, gold_synth = load_csv_leg(gold_csv, m.index, "GOLD")
    usd, usd_synth = load_csv_leg(usd_csv, m.index, "USD")
    m["GOLD"], m["USD"], m["CASH"] = gold, usd, 1.0
    m["locked"] = locked.reindex(m.index).fillna(False).astype(bool)
    m["breadth"] = breadth.reindex(m.index).ffill().bfill()
    meta = {"sessions": int(len(m)),
            "span": [str(m.index.min().date()), str(m.index.max().date())],
            "gold_is_synthetic": bool(gold_synth),
            "usd_is_synthetic": bool(usd_synth),
            "lockup_sessions": int(locked.sum()),
            "tse_ann_vol": float(tse_ret.std() * np.sqrt(252)),
            "assets": [c for c in m.columns
                       if c not in ("locked", "breadth")]}
    logger.info("matrix %d sessions %s..%s lockups=%d gold_synth=%s "
                "usd_synth=%s", meta["sessions"], *meta["span"],
                meta["lockup_sessions"], gold_synth, usd_synth)
    return m, meta
