"""Fetch every IME gold fund and run the cross-sectional premium test.

39 funds x 149 days (2026-02-22 .. 2026-10-21) is a cross-section, which is a
stronger test than the 3-fund time series: if the premium mean-reverts, the
cheapest fund each week should outperform the rest.

Also runs the stale-price check: a fund whose price did not change cannot be
traded at that print, so any signal computed on stale days is suspect.

Outputs
  data/raw/tgju/ime_funds_all.parquet
  reports/ime_crosssection.csv
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
LIST = "https://call1.tgju.org/ajax.json"
HIST = "https://api.tgju.org/v1/market/indicator/summary-table-data/"
OUT = Path("data/raw/tgju")
COST_RT = 0.0023          # 0.116% buy + 0.11875% sell


def clean(x) -> float:
    s = re.sub(r"<[^>]+>", "", str(x)).replace(",", "").replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return float("nan")


def get(url: str, tries: int = 3):
    for k in range(tries):
        try:
            return json.loads(urllib.request.urlopen(
                urllib.request.Request(url, headers=H), timeout=20).read())
        except Exception:                                     # noqa: BLE001
            time.sleep(2.0 * (k + 1))
    return None


def fetch_all() -> pd.DataFrame:
    cache = OUT / "ime_funds_all.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    cur = get(LIST)["current"]
    keys = sorted(k for k in cur if k.startswith("ime_fund_"))
    frames = []
    for k in keys:
        d = get(HIST + k)
        if not d or not d.get("data"):
            continue
        rows = [{"date": pd.to_datetime(r[6], errors="coerce"), "close": clean(r[3]),
                 "open": clean(r[0]), "high": clean(r[2]), "low": clean(r[1])}
                for r in d["data"]]
        f = pd.DataFrame(rows).dropna(subset=["date"]).drop_duplicates("date").set_index("date")
        f["fund"] = k
        frames.append(f)
        time.sleep(1.1)
    df = pd.concat(frames).reset_index().rename(columns={"index": "date"})
    df.to_parquet(cache, index=False)
    print(f"fetched {df.fund.nunique()} funds, {len(df)} rows")
    return df


def main() -> None:
    df = fetch_all()
    g = pd.read_parquet("data/raw/tgju/geram18.parquet")["close"].rename("gold")
    df = df[df["fund"] != "ime_fund_lotus"]        # dead + noisy, 20% CV
    df = df[df["date"] >= "2026-02-22"]            # the live cross-section
    wide = df.pivot(index="date", columns="fund", values="close").sort_index()
    gold = g.reindex(wide.index).ffill()

    # premium relative to gold, normalised by each fund's own 30-day median
    ratio = wide.div(gold, axis=0)
    prem = ratio.div(ratio.rolling(30, min_periods=20).median()) - 1.0

    print(f"\npanel: {wide.shape[0]} days x {wide.shape[1]} funds "
          f"({wide.index.min().date()} .. {wide.index.max().date()})")
    print(f"premium: mean {np.nanmean(prem.values)*100:+.2f}%  "
          f"std {np.nanstd(prem.values)*100:.2f}%")

    # ---- stale check: share of days with no price change, per fund
    stale = (wide.diff() == 0).mean()
    print(f"\nstale days: median {stale.median():.1%}, worst {stale.max():.1%}")

    # ---- pooled IC: z of premium vs forward 5-day premium change
    z = (prem - prem.rolling(30, min_periods=20).mean()) / prem.rolling(30, min_periods=20).std()
    fwd = prem.shift(-5) - prem
    zz, ff = z.stack(), fwd.stack()
    both = pd.concat([zz.rename("z"), ff.rename("f")], axis=1).dropna()
    ic_all = spearmanr(both.z, both.f).statistic

    # exclude days where the fund price was stale on the signal day
    traded = wide.diff().abs() > 0
    mask = traded.stack().reindex(both.index).fillna(False)
    ic_live = spearmanr(both[mask].z, both[mask].f).statistic

    sig = both[(both.z.abs() > 1)]
    sig_live = sig[mask.reindex(sig.index).fillna(False)]
    cap = (-np.sign(sig.z) * sig.f).mean()
    cap_live = (-np.sign(sig_live.z) * sig_live.f).mean()

    print(f"\nIC  pooled           {ic_all:+.3f}  (n={len(both)})")
    print(f"IC  non-stale only   {ic_live:+.3f}  (n={int(mask.sum())})")
    print(f"gross per signal     {cap:+.2%}  (n={len(sig)})  -> {cap/COST_RT:.1f}x cost")
    print(f"gross, non-stale     {cap_live:+.2%}  (n={len(sig_live)})  -> {cap_live/COST_RT:.1f}x cost")

    # ---- cross-sectional portfolio: long the cheapest fund each week
    zc = z.copy()
    px = wide.copy()
    ret = px.pct_change()
    gross_ret = gold.pct_change()

    rows = []
    wealth, held, until, trades = 1.0, None, -1, 0
    for i, d in enumerate(px.index):
        if i < 30:
            continue
        if held is not None and i >= until:      # fixed 5-session hold
            held = None
        if held is None:
            zi = zc.loc[d].dropna()
            zi = zi[zi < -1.0]
            if len(zi):
                held = zi.idxmin()
                until = i + 5
                trades += 1
                wealth *= (1 - COST_RT / 2)      # entry cost
        if held is not None and held in ret.columns and pd.notna(ret.loc[d, held]):
            r = float(ret.loc[d, held])
        else:
            r = float(gross_ret.loc[d]) if pd.notna(gross_ret.loc[d]) else 0.0
        wealth *= (1 + r)
        rows.append({"date": d, "wealth": wealth, "held": held})
    switches = trades

    eq = pd.DataFrame(rows).set_index("date")
    yrs = len(eq) / 240
    gold_w = (1 + gross_ret.loc[eq.index]).cumprod()
    strat_cagr = eq.wealth.iloc[-1] ** (1 / yrs) - 1
    gold_cagr = gold_w.iloc[-1] ** (1 / yrs) - 1
    print(f"\ncross-sectional portfolio ({yrs*12:.1f} months):")
    print(f"  strategy {strat_cagr:+.1%}/yr | gold {gold_cagr:+.1%}/yr | "
          f"excess {strat_cagr-gold_cagr:+.1%}/yr | switches {switches}")
    print(f"  terminal wealth {eq.wealth.iloc[-1]:.3f} vs gold {gold_w.iloc[-1]:.3f}")

    pd.DataFrame([{"ic_pooled": ic_all, "ic_nonstale": ic_live,
                   "gross_per_signal": cap, "gross_nonstale": cap_live,
                   "n": len(both), "n_nonstale": int(mask.sum()),
                   "cost_rt": COST_RT,
                   "strat_cagr": strat_cagr, "gold_cagr": gold_cagr,
                   "excess": strat_cagr - gold_cagr, "switches": switches,
                   "months": yrs * 12}]).to_csv("reports/ime_crosssection.csv", index=False)


if __name__ == "__main__":
    main()
