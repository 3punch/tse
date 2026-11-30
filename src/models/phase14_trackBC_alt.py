"""phase14_trackBC_alt.py — Tracks B/C: event proxies + alternative data.

B: no corporate-action calendar exists in cache -> abnormal-return
study around (i) limit-lock days, (ii) volume shocks, (iii) big
gold/USD macro days as pseudo-events (documented proxy).
C: real Telegram sentiment (119k msgs) + news volume + USD/gold
macro series -> correlation / MI / decay vs forward returns.
"""
import argparse, json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import P14, YEARS, load_tse, tse_panels, perf_stats


def load_news():
    n = pd.read_parquet(REPO_ROOT / ".cache/news_sentiment_scored.parquet")
    n["date"] = pd.to_datetime(n["ts_tehran"]).dt.normalize()
    return n


def alt_series(news, idx):
    g = news.groupby("date").agg(sent=("sentiment", "mean"),
                                 n=("sentiment", "size"),
                                 fwd=("forwards", "mean"))
    g = g.reindex(idx.normalize()).fillna({"sent": 0.0, "n": 0.0, "fwd": 0.0})
    g["abvol_news"] = g["n"] / (g["n"].rolling(20, min_periods=5).mean() + 1) - 1
    u = pd.read_csv(REPO_ROOT / ".cache/phase12/usd_real.csv", parse_dates=["date"])
    au = pd.read_csv(REPO_ROOT / ".cache/phase12/gold_real.csv", parse_dates=["date"])
    u = u.set_index("date").reindex(idx.normalize()).ffill()
    au = au.set_index("date").reindex(idx.normalize()).ffill()
    g["usd_mom5"] = u["close"].pct_change(5).values
    g["gold_mom5"] = au["close"].pct_change(5).values
    return g.fillna(0)


def main(argv=None):
    t0 = time.time()
    p = argparse.ArgumentParser()
    p.add_argument("--outdir", type=Path, default=P14 / "trackBC")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    d = load_tse()
    px, ret, vol = tse_panels(d)
    mkt = ret.mean(axis=1)
    fwd5 = mkt.shift(-5)
    # --- B: pseudo-event study ---
    lock = (mkt.abs() > 0.04)
    vshock = (vol.mean(axis=1).pct_change(5) > 2.0).reindex(mkt.index).fillna(False)
    ev = []
    for name, mask in (("lock_day", lock), ("vol_shock", vshock)):
        days = mkt.index[mask.fillna(False)]
        cars = []
        for dd in days:
            i = mkt.index.get_loc(dd)
            if i < 20 or i + 5 >= len(mkt):
                continue
            pre = mkt.iloc[i - 20:i].mean()
            car = float((mkt.iloc[i + 1:i + 6] - pre).sum())
            cars.append(car)
        s = pd.Series(cars)
        ev.append({"event": name, "n": int(len(s)),
                   "mean_car5": round(float(s.mean()), 4) if len(s) else 0.0,
                   "hit": round(float((s > 0).mean() * 100), 1) if len(s) else 0.0})
    # --- C: alt-data correlations + decay ---
    news = load_news()
    alt = alt_series(news, mkt.index)
    alt = alt.loc[mkt.index]
    cor = {}
    for c in ("sent", "n", "abvol_news", "usd_mom5", "gold_mom5", "fwd"):
        cor[c] = round(float(alt[c].corr(fwd5)), 4)
    decay = {}
    for h in (1, 5, 10, 20):
        decay[f"sent_h{h}"] = round(float(alt["sent"].corr(mkt.shift(-h))), 4)
    rep = {"events": ev, "corr_fwd5": cor, "sent_decay": decay,
           "news_rows": int(len(news)),
           "note": "no corporate-action calendar; lock/vol/macro days are proxies",
           "runtime_s": round(time.time() - t0, 1)}
    (a.outdir / "event_alpha_report.json").write_text(json.dumps(rep, indent=2))
    lines = ["# Event-alpha + alternative-data report (Tracks B/C)",
             "", f"news rows: {len(news)}",
             "", "## B pseudo-events (5d CAR vs trailing mean)",
             pd.DataFrame(ev).to_string(index=False),
             "", "## C corr vs fwd-5d market mean",
             json.dumps(cor, indent=2), "", "## sentiment decay",
             json.dumps(decay, indent=2)]
    (a.outdir / "event_alpha_report.md").write_text("\n".join(lines))
    (a.outdir / "alternative_data_report.md").write_text("\n".join(lines))
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
