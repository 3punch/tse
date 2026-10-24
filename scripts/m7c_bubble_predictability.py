"""M7c — is the coin bubble predictable? Gross only, no cost model.

bubble_t = coin_price_t / intrinsic_t - 1, intrinsic = ounce_usd x usd_irr x fine_g/31.1035

Design 2022-2024, 2025 evaluated once as OOS, 2026 descriptive only.
Output: reports/M7c_bubble_predictability.md, fund_premium/coin_bubble/m7c_*.csv
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from statsmodels.tsa.stattools import adfuller, kpss

OUT = Path("fund_premium/coin_bubble")
OUT.mkdir(parents=True, exist_ok=True)
FINE_G = 8.133 * 0.900
OZ_G = 31.1035
WARMUP = 250
BLOCK = 5
NBOOT = 2000


def load():
    m = pd.read_parquet("data/raw/iran_market_daily.parquet")
    m["d"] = pd.to_datetime(m["timestamp_tehran"]).dt.tz_localize(None).dt.normalize()
    m = m.sort_values("d").drop_duplicates("d").set_index("d")
    df = m[["coin_emami_irr_close", "coin_bahar_irr_close", "gold_ounce_usd_close",
            "usd_irr_close"]].rename(columns={
        "coin_emami_irr_close": "emami", "coin_bahar_irr_close": "bahar",
        "gold_ounce_usd_close": "ounce", "usd_irr_close": "usd"}).astype("float64")
    df = df.dropna(subset=["ounce", "usd"])
    df["intrinsic"] = df["ounce"] / OZ_G * df["usd"] * FINE_G
    for c in ("emami", "bahar"):
        df[f"b_{c}"] = df[c] / df["intrinsic"] - 1.0
    return df


def alt_usd_daily():
    """The 5-minute file carries an independent USD/toman series."""
    f = "data/raw/gold_dollar_5m.parquet"
    try:
        g = pd.read_parquet(f, columns=["timestamp_tehran", "usd_toman_close"])
    except Exception:
        return None
    g["d"] = pd.to_datetime(g["timestamp_tehran"]).dt.tz_localize(None).dt.normalize()
    s = g.dropna(subset=["usd_toman_close"]).groupby("d")["usd_toman_close"].last()
    return s.rename("usd_toman")


def block_boot(x, y, n=NBOOT, block=BLOCK, seed=42):
    """Block bootstrap CI for Spearman(x, y)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    if len(x) < 30:
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(x) / block))
    starts = np.arange(0, len(x) - block + 1)
    vals = []
    for _ in range(n):
        idx = rng.choice(starts, nb, replace=True)
        ii = np.concatenate([np.arange(i, i + block) for i in idx])[:len(x)]
        if len(np.unique(x[ii])) < 3:
            continue
        vals.append(spearmanr(x[ii], y[ii]).statistic)
    vals = np.array(vals)
    return float(spearmanr(x, y).statistic), float(np.quantile(vals, 0.05)), float(np.quantile(vals, 0.95))


def break_scan(s: pd.Series, min_frac=0.15):
    """Crude single-break search: maximise |mean difference| / pooled sd."""
    v = s.dropna().to_numpy()
    idx = s.dropna().index
    n = len(v)
    lo, hi = int(n * min_frac), int(n * (1 - min_frac))
    best = (0.0, None)
    for i in range(lo, hi, 5):
        a, b = v[:i], v[i:]
        pooled = np.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2)
        if pooled <= 0:
            continue
        stat = abs(b.mean() - a.mean()) / pooled
        if stat > best[0]:
            best = (stat, idx[i])
    return best


def main() -> None:
    df = load()
    alt = alt_usd_daily()

    # ---------------- item 1: series audit -------------------------------
    print("=== 1. USD series audit ===")
    u = df["usd"].dropna()
    print(f"usd_irr_close: n={len(u)} {u.index.min().date()}..{u.index.max().date()} "
          f"first={u.iloc[0]:,.0f} last={u.iloc[-1]:,.0f}")
    if alt is not None:
        a = alt.dropna()
        print(f"usd_toman_close (5m file, daily last): n={len(a)} "
              f"{a.index.min().date()}..{a.index.max().date()} "
              f"first={a.iloc[0]:,.0f} last={a.iloc[-1]:,.0f}")
        j = pd.concat([u.rename("irr"), a.rename("toman")], axis=1).dropna()
        if len(j) > 50:
            ratio = (j["irr"] / j["toman"]).median()
            print(f"  overlap {len(j)} days, median ratio irr/toman = {ratio:.3f} "
                  f"-> units are {'rial vs toman (x10)' if 8 < ratio < 12 else 'same unit or other'}")
            print(f"  corr of daily log returns: "
                  f"{np.log(j['irr']).diff().corr(np.log(j['toman']).diff()):+.3f}")
            br = break_scan(np.log(j["irr"] / j["toman"]))
            print(f"  break scan on log(irr/toman): max stat {br[0]:.2f} at {br[1]}")

    q = df["b_emami"].resample("QE").mean()
    print("\nmean bubble by quarter (Emami):")
    print((q * 100).round(1).to_string())

    # ---------------- item 2: stationarity -------------------------------
    print("\n=== 2. stationarity (dev 2021-2024) ===")
    dev = df[df.index <= "2024-12-31"]
    for coin in ("emami", "bahar"):
        s = dev[f"b_{coin}"].dropna()
        adf = adfuller(s, autolag="AIC")
        try:
            kp = kpss(s, regression="c", nlags="auto")
            kp_stat, kp_p = kp[0], kp[1]
        except Exception:
            kp_stat, kp_p = np.nan, np.nan
        br = break_scan(s)
        print(f"{coin}: ADF stat {adf[0]:+.2f} p={adf[1]:.3f} | "
              f"KPSS stat {kp_stat:.2f} p={kp_p:.3f} | "
              f"break stat {br[0]:.2f} at {br[1]}")
        # rolling-year AR(1) and half-life
        rows = []
        for yr, g in s.groupby(s.index.year):
            if len(g) < 60:
                continue
            phi = float(np.polyfit(g.iloc[:-1], g.iloc[1:], 1)[0])
            hl = float(np.log(0.5) / np.log(phi)) if 0 < phi < 1 else np.nan
            rows.append({"coin": coin, "year": yr, "n": len(g),
                         "mean_bubble": float(g.mean()), "phi": phi, "halflife": hl})
        print(pd.DataFrame(rows).round(3).to_string(index=False))

    # ---------------- item 3: predictability -----------------------------
    print("\n=== 3. predictability ===")
    res = []
    for coin in ("emami", "bahar"):
        b = df[f"b_{coin}"]
        em = b.expanding(min_periods=WARMUP).mean().shift(1)   # no look-ahead
        es = b.expanding(min_periods=WARMUP).std().shift(1)
        z = (b - em) / es
        # target: coin return minus (ounce x usd) return == intrinsic return
        coin_ret = df[coin].pct_change()
        intr_ret = df["intrinsic"].pct_change()
        excess = coin_ret - intr_ret
        for h in (5, 10):
            fwd_b = b.shift(-h) - b
            fwd_x = excess.rolling(h).sum().shift(-h)
            for tname, tgt in (("dbubble", fwd_b), ("excess_ret", fwd_x)):
                d = pd.DataFrame({"z": z, "t": tgt, "b": b}).dropna()
                for yr, g in d.groupby(d.index.year):
                    if len(g) < 60:
                        continue
                    r, lo, hi = block_boot(g["z"], g["t"])
                    slope = float(np.polyfit(g["z"], g["t"], 1)[0])
                    hit = float(((np.sign(-g["z"]) == np.sign(g["t"]))).mean())
                    sig = g[g["z"].abs() > 1.0]
                    hit1 = float((np.sign(-sig["z"]) == np.sign(sig["t"])).mean()) if len(sig) else np.nan
                    sig15 = g[g["z"].abs() > 1.5]
                    hit15 = float((np.sign(-sig15["z"]) == np.sign(sig15["t"])).mean()) if len(sig15) else np.nan
                    res.append({"coin": coin, "h": h, "target": tname, "year": int(yr),
                                "n": len(g), "ic": r, "ic_lo": lo, "ic_hi": hi,
                                "slope": slope, "hit_rate": hit,
                                "hit_abs_z_gt1": hit1, "n_z_gt1": len(sig),
                                "hit_abs_z_gt1.5": hit15, "n_z_gt1.5": len(sig15)})
    R = pd.DataFrame(res)
    R.to_csv(OUT / "m7c_predictability.csv", index=False)
    for (c, h, t), g in R.groupby(["coin", "h", "target"]):
        print(f"\n{c} h={h} target={t}")
        print(g[["year", "n", "ic", "ic_lo", "ic_hi", "slope", "hit_abs_z_gt1",
                 "n_z_gt1"]].round(3).to_string(index=False))

    # ---------------- item 4: alignment ---------------------------------
    print("\n=== 4. alignment ===")
    for coin in ("emami", "bahar"):
        db = df[f"b_{coin}"].diff().dropna()
        print(f"{coin}: lag-1 autocorr of daily bubble CHANGE = {db.autocorr(1):+.3f}, "
              f"lag-2 {db.autocorr(2):+.3f}, std {db.std():.4f}")

    # ---------------- item 5: gross expectation -------------------------
    print("\n=== 5. gross expectation per signal ===")
    g5 = []
    for coin in ("emami", "bahar"):
        b = df[f"b_{coin}"]
        em = b.expanding(min_periods=WARMUP).mean().shift(1)
        es = b.expanding(min_periods=WARMUP).std().shift(1)
        z = (b - em) / es
        fwd = (b.shift(-10) - b)
        d = pd.DataFrame({"z": z, "f": fwd}).dropna()
        d = d[d.index.year <= 2024]
        for thr in (1.0, 1.5):
            sig = d[d["z"].abs() > thr]
            gross = float((-np.sign(sig["z"]) * sig["f"]).mean()) if len(sig) else np.nan
            g5.append({"coin": coin, "threshold": thr, "n": len(sig),
                       "mean_gross_bubble_change_10d": gross,
                       "as_multiple_of_1pct_cost": gross / 0.01 if gross == gross else np.nan,
                       "as_multiple_of_2pct_cost": gross / 0.02 if gross == gross else np.nan})
    print(pd.DataFrame(g5).round(4).to_string(index=False))
    pd.DataFrame(g5).to_csv(OUT / "m7c_gross_expectation.csv", index=False)
    df.to_csv(OUT / "m7c_series.csv")


if __name__ == "__main__":
    main()
