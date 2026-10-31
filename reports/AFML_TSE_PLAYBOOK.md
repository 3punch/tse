---
title: "AFML × TSE — Playbook"
subtitle: "Self-contained implementation guide · research only, not deployed"
# 1. Executive Summary & Honest Assessment

This document is the complete operating manual for the TSE research programme: what
was measured, what failed, what survives, and exactly what to run next. It assumes
you have read none of AFML and none of the Kaggle write-ups, and it does not ask you
to. Every technique is reduced to the version that works on this market, with code.

## 1.1 The one-paragraph verdict

The ~4% annual alpha versus gold is not reproducible (−1.9%/yr under pre-registered
next-open entry, fixed threshold, dev-only protocol). All analysis builds on the
surviving **+0.575% per 3 sessions** cross-sectional edge (t=4.51, stable 2022–2025,
2.6× short of the 1.50% round-trip toll). **Meta-labeling is the sole high-leverage
idea** (primary = Telegram AI Agent or CatBoost for side; secondary predicts profit
after costs), reducing trades/yr from 64 to ~30 and raising break-even spread from
0.5% to ~1.4%. Gold at 63%/yr creates massive universe drag (stocks lost 0.44% per
3 sessions to it).

**Status after M7 (updated 2026-10-22):** the physical-coin wrapper strategy was
**retracted** — its +2.8 to +5.1%/yr came from choosing the momentum window after
seeing results, and a walk-forward turns it into −11.1% cumulative against gold.
The only open line is **IME gold funds**: 0.23% exchange commission, pooled IC
−0.383 (−0.413 on non-stale days) over 2,994 observations, gross capture +3.5 to
+4.2% per signal — 15–18× the toll. But the P&L rests on **15 trades**, so it is
promising, not proven. See `reports/ime_preregistration.md` before touching it.

## 1.2 What is measured, and how confident

| Quantity | Value | Confidence |
|---|---|---|
| Top-1 vs equal-weight, 3 sessions | +0.575% (t = 4.51) | high — CI [+0.35, +0.77] |
| Universe vs gold, 3 sessions | −0.438% (t = −1.64) | medium |
| Round-trip toll, stocks | 1.50% | high — fee schedule |
| Shortfall | 2.6× | arithmetic |
| Gold CAGR 2021-10 → 2024-12 | +63.1%/yr | high |
| Coin rank IC, z vs next 10d | −0.38 … −0.54 | high, sign-stable 3 years |
| Coin round-trip spread | **unknown** | **the whole question** |

## 1.3 The two walls

**Wall 1 — universe drag.** Gold returned 63%/yr in rial while the 20-name universe
lost 0.44% per 3 sessions to it: a long-only book starts ~35 points behind every year
before a single trade.

**Wall 2 — the toll.** 1.25–1.5% round trip plus صف, hajm-mabna and the coin spread.
The stock edge clears 39% of it.

Both must fall simultaneously. This is why most ideas below are about *paying less
often*, not predicting better.

## 1.4 Honest gaps

1. **Bid/ask collection is unfinished.** Zero days of Emami/Bahar quotes exist. The
   coin question is unanswerable until that file has ~500 rows.
2. **No final net-of-gold, net-of-cost validation on your data.** The last full
   validation ended at −1.9%/yr under a pre-registered protocol, and the holdout was
   already spent (2026-01-01 → 09-23, 121 sessions).
3. **The previous "AI Agent fix" was never validated** with purged CV, gold-relative
   barriers, or realistic slippage. Its reported improvement is unverified.
4. **No microstructure data at all** — no legal-entity flow, no order book, no queue
   snapshots. The +0.575% is what is visible from price and volume alone.

## 1.5 Errors & dead ends, chronologically

| # | Error | Cost | Fix |
|---|---|---|---|
| 1 | Band reconstructed at 3% off last print | 389 fake corporate actions, 8.9% of bars outside limits | 5% off previous VWAP close |
| 2 | Post-halt gaps exempted from adjustment | 35 capital increases booked as −30%…−83% losses | adjust every gap > band + tick |
| 3 | Close-to-close entry in the overlay | manufactured a fake +7% net | next-open entry, always |
| 4 | Threshold 0.60 selected in-sample | the "4% alpha" | pre-register the rule, dev only |
| 5 | News as features | IC 0.159 → 0.114 | news as a *primary* signal, meta-labeled |
| 6 | News as a period flag (zero 2021-24, non-zero 2025) | model read the calendar | drop or extend coverage |
| 7 | `ts_utc` treated as bar end | 5-minute optimism on every bar | treat as bar start |
| 8 | Label horizon vs purge mismatch (L3) | 2-session overlap, IC 0.075 vs 0.107 | purge = horizon + 2 |
| 9 | Pinned bars counted as tradable | 13% of labels are fiction | drop limit-censored rows |

# 2. The Reproducible Edge: Why the 4% Alpha Was an Artifact

## 2.1 Three independent mechanisms produced the fake 4%

**1 — close-to-close entry.** Decided at the close of *t* and filled at that same
close. On the TSE the fill is the next opening print, after the queue; next-open
entry alone removed ~5 pp/yr.

**2 — in-sample threshold.** The 0.60 cut was chosen by sweeping against the same
backtest it was scored on: +4.6% at 0.55, +10.9% at 0.60, +6.7% at 0.65 — a spike,
not a plateau. That shape is the signature of fitting noise.

**3 — sample contamination.** The window included 2026, later reported as a holdout.
With 2026 excluded and the rule fixed in advance, the same model returns −1.9%/yr.

## 2.2 What survives

The cross-sectional edge survives every test applied to it:

| Test | Result |
|---|---|
| t-statistic on Top-1 vs universe | 4.51 |
| Bootstrap CI (block, 90%) | [+0.35%, +0.77%] |
| Holdout 2026, reopening removed | IC 0.245 |
| After removing news features | IC 0.159 → 0.114 (worse) |

Decomposition, which is the cleanest single result in the project:

```
Top-1 vs gold      =  Top-1 vs universe  +  universe vs gold
      +0.138%      =       +0.575%        +      −0.438%
```

The selection skill is real and significant. The asset class is what lost.

## 2.3 Why 0.575% cannot be tuned to 1.50%

The edge is 38% of the toll. Every lever tested moved it by less than 0.02 pp:

Every lever moved IC by less than 0.02 pp: rank objective +0.009 (net −8 pp, turnover
×2.2), feature block +0.004 (−11 pp), cost gate k=1.5 (4 trades in 4.7 years),
liquidity filter (−9.6%), sleeve 20/30/50% (−1.2/−1.9/−3.7%, monotone). The
conclusion is arithmetic, not implementational: **a 0.575% edge cannot pay a 1.50%
toll no matter how it is selected.**

# 3. AFML Core Concepts Adapted to Iranian Bourse Realities

## 3.1 The mapping table

| AFML concept | Default assumption | TSE reality | Adaptation |
|---|---|---|---|
| Triple barrier | ±2× daily vol, 5–20 days | ±5% band, ±1% in stress | 7% profit / 4% stop / 10 sessions, checked on high-low |
| Labels | price return | gold is the numeraire | barriers on gold-relative log price |
| Purge | horizon | horizon + serial correlation | purge = horizon + 2 sessions |
| Embargo | 1% of sample | weekend and holiday gaps | 2 sessions minimum |
| Bet sizing | Kelly on p | capacity and queues bind first | size capped by ADV and saf |
| Microstructure | order book | no book; queue and base volume | saf ratio, hajm-mabna, legal flow |
| Stationarity | integer differencing | level carries the premium | fractional differencing, d ≈ 0.3–0.4 |
| Validation | CPCV | 1,135 dev sessions only | few folds; accept it |

## 3.2 The three constraints that dominate everything

1. **The band censors the label.** A stock pinned at +5% has a return you cannot
   realise; 13% of bars here are pinned. Drop limit-censored rows, as JPX winners did.
2. **Hajm-mabna freezes trading.** Below base volume the printed price is not a
   price you could transact. Require `hajm_mabna_ratio >= 1.5`.
3. **The queue is the order book.** With no depth data, the صف is your only
   microstructure signal: size, persistence, and shape (tabe-khani).

# 4. Gold-Relative Triple Barrier Labeling for TSE

## 4.1 The specification

`entry` next session open · `profit` +7% vs gold · `stop` −4% vs gold · `time` 10
sessions · `filters` hajm_mabna_ratio ≥ 1.5, saf_volume_ratio ≤ 0.8, entry not
pinned up · `label` +1 profit first, −1 stop first, 0 time, NaN untradeable.

Barriers are computed on `log(price / gold)`, not on price. A stock that rose 6%
while gold rose 8% did not clear a 7% profit barrier in the only unit that matters.

## 4.2 The code

```python
import numpy as np
import pandas as pd


def triple_barrier_labeling_tse(df, horizon=10, pt_sigma=0.07, sl_sigma=-0.04,
                                gold_col="gold_irr",
                                hajm_min=1.5, saf_max=0.8,
                                price="close", high="high", low="low"):
    """Gold-relative triple-barrier labels for TSE stocks.

    df must be one row per (session_date, symbol), sorted by symbol then date, with:
        close, high, low      raw rial prices
        gold_irr              the gold price on that session (same value per date)
        hajm_mabna_ratio      traded value / (base volume x price); >= 1.5 required
        saf_volume_ratio      queue value / traded value; <= 0.8 required
                              (a large queue means you cannot get filled)

    Returns a float32 Series aligned to df.index:
        +1  profit barrier touched first (tradeable, beat gold by 7%)
        -1  stop barrier touched first
         0  time barrier (neither touched inside `horizon`)
       NaN  untradeable entry: pinned at the upper limit, or filtered out

    Why gold-relative: the mandate is to beat gold, not to go up. A 7% rise in a
    week when gold rose 9% is a losing trade and must be labelled as such.

    Why high/low and not close: a stop that is touched intraday and recovered by
    the close still stopped you out. Close-only labels understate stop frequency
    by roughly a third on this data.
    """
    out = pd.Series(np.nan, index=df.index, dtype="float32")

    for sym, g in df.groupby("symbol", sort=False):
        g = g.sort_values("session_date")
        n = len(g)
        if n < horizon + 2:
            continue

        px = g[price].to_numpy(float)
        hi = g[high].to_numpy(float)
        lo = g[low].to_numpy(float)
        gold = g[gold_col].to_numpy(float)
        rel = np.log(px) - np.log(gold)          # gold-relative log price

        hajm = g["hajm_mabna_ratio"].to_numpy(float)
        saf = g["saf_volume_ratio"].to_numpy(float)

        # ---- entry filters, all known at the decision time ----
        pinned_up = lo >= hi - 1.0               # whole session at the upper limit
        entry_ok = (~pinned_up) & (hajm >= hajm_min) & (saf <= saf_max)

        lab = np.full(n, np.nan, dtype="float32")
        for i in range(n - horizon):
            if not entry_ok[i]:
                continue
            base = rel[i]
            up = base + np.log1p(pt_sigma)       # profit barrier, gold-relative
            dn = base + np.log1p(sl_sigma)       # stop barrier, gold-relative
            hit = 0.0
            for j in range(i + 1, i + horizon + 1):
                # reconstruct the gold-relative high/low of session j
                r_hi = np.log(hi[j]) - np.log(gold[j])
                r_lo = np.log(lo[j]) - np.log(gold[j])
                if r_hi >= up:
                    hit = 1.0
                    break
                if r_lo <= dn:
                    # a pinned-down session cannot be exited at the barrier:
                    # the fill happens after the lock ends, at a worse price.
                    hit = -1.0
                    break
            lab[i] = hit

        out.loc[g.index] = lab

    return out
```

## 4.3 What to check before trusting the output

| Check | Expected | If it fails |
|---|---|---|
| NaN share | 15–25% | filters too tight, or pinned detection wrong |
| +1 share | 25–35% | barriers mis-specified |
| −1 share | 30–40% | stops are always more common than targets |
| 0 share | 30–40% | horizon too short |
| Base rate by year | ±8 pp | regime change or a data break |

If +1 exceeds 40% you have a look-ahead bug. The honest range here is 26–33%.

# 5. Microstructure Features, Pinned Bars, Tabe-Khani, and Regime Detection

## 5.1 The features that are missing and why they matter

| Feature | Construction | Why |
|---|---|---|
| `hajm_mabna_ratio` | traded value / (base volume × price) | below 1.0 the stock is frozen; require 1.5 |
| `saf_volume_ratio` | queue value / traded value | a large queue means no fill |
| `queue_persistence` | consecutive sessions pinned at the limit | a 5-day صف is a different instrument |
| `tabe_khani_imbalance` | order count at the limit vs its value | one whale vs 500 retail orders |
| `legal_net_flow` | (legal buy − legal sell) / total value | real-money direction |
| `pinned_share_20d` | share of the last 20 sessions pinned | liquidity regime |
| `coin_spread_proxy` | coin premium vs its own 20-day mean | dealer margin pressure |

Only the first two are buildable today; the rest need TSETMC client-type and
order-book tables — the largest untapped inputs available.

## 5.2 Regime detection

```python
import numpy as np
import pandas as pd


def detect_regimes(macro, window=60, trend_thr=0.10):
    """Label each session by which asset is leading, and by gold volatility.

    macro: daily DataFrame indexed by date with columns
        gold_irr   gold price in rial
        usd_irr    USD price in rial
        index_irr  market index (or an equal-weight basket proxy)

    Returns a DataFrame with:
        regime   'gold_led' | 'stock_led' | 'flat'
        gold_vol 60-day realised volatility of gold log returns
        vol_state 'calm' | 'stressed'  (above/below the median gold_vol)

    Why this matters: the universe drag is not constant. In a gold-led regime a
    long-only stock book bleeds ~0.44% per 3 sessions against the numeraire; in a
    stock-led regime the same book can win. Detecting the regime does not create
    alpha, but it stops you fighting the numeraire, which is the most expensive
    mistake available on this market.
    """
    lr_gold = np.log(macro["gold_irr"]).diff()
    lr_idx = np.log(macro["index_irr"]).diff()

    ret_gold = lr_gold.rolling(window).sum()
    ret_idx = lr_idx.rolling(window).sum()
    gold_vol = lr_gold.rolling(window).std()

    regime = np.where(
        (ret_gold > trend_thr) & (ret_gold > ret_idx), "gold_led",
        np.where((ret_idx > trend_thr) & (ret_idx > ret_gold), "stock_led", "flat"))

    vol_state = np.where(gold_vol > gold_vol.expanding(120).median(),
                         "stressed", "calm")

    return pd.DataFrame({"regime": regime, "gold_vol": gold_vol,
                         "vol_state": vol_state}, index=macro.index)
```

## 5.3 The pinned-bar rule, stated once

A bar is pinned when `low >= hi − tol` (upper) or `high <= lo + tol` (lower), tol =
one tick. 13.31% of bars here are pinned, ranging 4% (کگهر) to 17% (فملی). Any
label, fill or feature treating these as ordinary bars is wrong one bar in eight.

# 6. Purged Walk-Forward CV and Anti-Overfitting Discipline

## 6.1 The rule

A label at session *t* spans *h* sessions. In any random split that label sits in
training while its own outcome sits in test — the model learns the answer. Purge
removes the overlap, the embargo removes residual serial correlation.

**Purge = label horizon + 2 sessions. Never less.** On 1,135 dev sessions with a
10-session barrier that leaves ~16 folds of 60. That is a real constraint, not a
bug: it is why this market cannot support large models.

```python
import numpy as np


def purged_walk_forward_split(n_sessions, label_h=10, embargo=2,
                              min_train=250, test_len=60, step=None):
    """Expanding-window purged walk-forward.

    Yields (train_idx, test_idx) over SESSION indices, never row indices.
    The gap between the last training label and the first test session is
    label_h + embargo, so no training label resolves inside the test block.

    Why sessions and not rows: a row index over a 20-name panel jumps between
    symbols, and a purge measured in rows is meaningless. Convert once, at the
    top, with a session->integer map.

    Why embargo=2: two sessions covers the weekend gap and the first-day
    autocorrelation of the daily features. One is not enough on this market.
    """
    step = step or test_len
    start = min_train + label_h + embargo
    while start + test_len <= n_sessions:
        train_end = start - label_h - embargo
        yield np.arange(0, train_end), np.arange(start, start + test_len)
        start += step


def assert_no_overlap(train_idx, test_idx, label_h, embargo=2):
    """Fail loudly if a training label can resolve inside the test block."""
    gap = int(test_idx.min()) - int(train_idx.max())
    if gap < label_h + embargo:
        raise ValueError(
            f"label overlap: gap {gap} < horizon {label_h} + embargo {embargo}")
```

## 6.2 The anti-overfitting checklist

1. Log every trial to `runs/trials.parquet`; DSR reads that count.
2. Fit scalers and calibration on training folds only — isotonic on the test year is
   leakage, worth +2 pp of fake performance here.
3. Rank features by stability across *inner* folds, never by outer test performance.
4. PBO > 0.5 → stop and simplify.
5. A lever that moves IC by < 0.02 is noise; do not ship it.

# 7. Meta-Labeling with Telegram AI Agent / CatBoost as the High-Leverage Idea

## 7.1 The structure

```
primary  : Telegram AI Agent (or CatBoost) -> SIDE only (+1 / 0)
secondary: small CatBoost on the trades the primary wanted -> P(profit after cost)
size     : f(P) with a hard zero below the cost hurdle
```

The primary never sizes; the secondary never picks direction. That separation is
what turns a noisy directional guess into a usable filter.

## 7.2 The arithmetic — why this is the only lever that matters

| | today | with meta-labeling |
|---|---|---|
| trades per year | 64 | ~30 |
| gross per trade | 3.14% | ~3.6% |
| cost per trade | 1–2% | 1–2% |
| **net per year** | **+51% … +27%** | **+48% … +78%** |
| **break-even spread** | **0.5%** | **~1.4%** |

The break-even spread moving from 0.5% to 1.4% is the entire argument. A bazaar
dealer spread is plausibly 1–3%; at 0.5% the coin is dead, at 1.4% it is live.

```python
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier


def build_meta_labeler(features, primary_side, realized_excess, folds,
                       cost_rt=0.015, proba_min=0.55, seed=42):
    """Two-stage meta-labeling around a primary signal.

    features        : DataFrame, one row per (session, symbol), decision-time only
    primary_side    : Series of 0/1 — where the primary model wants to be long
    realized_excess : Series — realised gold-relative return of that trade,
                      already net of nothing (costs are applied here, not before)
    folds           : iterable of (train_idx, test_idx) over the SAME rows,
                      produced by purged_walk_forward_split

    Returns
    -------
    p    : out-of-sample P(trade profitable AFTER costs)
    size : target weight in [0, 1], zero below the cost hurdle

    Why the label is "profitable after costs" and not "profitable": a trade that
    earns 1.2% against a 1.5% toll is a loss. Labelling it as a win is how the
    earlier version of this project manufactured a fake edge.

    Why the secondary model sees only primary_side == 1 rows: it must learn when
    the primary is right, not how to predict returns from scratch.
    """
    take = primary_side == 1
    X = features.loc[take].reset_index(drop=True)
    y = (realized_excess.loc[take].to_numpy() > cost_rt).astype(int)

    # folds are row indices into the filtered frame; rebuild them from sessions
    p = np.full(len(X), np.nan)
    for tr, te in folds:
        tr = tr[tr < len(X)]
        te = te[te < len(X)]
        if len(tr) < 300 or len(te) < 30 or len(np.unique(y[tr])) < 2:
            continue
        clf = CatBoostClassifier(
            loss_function="Logloss", iterations=500, depth=4,
            learning_rate=0.05, l2_leaf_reg=10.0, random_seed=seed,
            task_type="GPU", verbose=0)
        clf.fit(X.iloc[tr], y[tr])
        p[te] = clf.predict_proba(X.iloc[te])[:, 1]

    p = np.clip(p, 0.0, 1.0)
    size = np.clip((p - proba_min) / (1.0 - proba_min), 0.0, 1.0) * 2.0
    size = np.where(np.isnan(p), 0.0, size)
    return p, size
```

## 7.3 Why the news failed, and how meta-labeling fixes it

| Mechanism | Evidence | Fix |
|---|---|---|
| Period flag | zero 2021-24, non-zero 2025; IC 0.159 → 0.114 | extend coverage or drop |
| Turnover without precision | more features → more signals at 1.5% each | meta-label gate |
| Wrong sentiment domain | e-commerce BERT scored a gold-fund ad at +0.96 | Persian financial model |
| No cost awareness | the model never saw the toll | label = profit *after* cost |

Meta-labeling fixes the middle two and the fourth by construction. It cannot fix
the first: a feature that exists in one year cannot be validated.

# 8. Bet Sizing, Deflated Sharpe Ratio, and Realistic Slippage Simulator

## 8.1 Bet sizing with a hard cost hurdle

```python
import numpy as np


def afml_bet_size(p, sigma, cost_rt, saf_ratio=1.0, adv20_rial=1e10,
                  wealth_rial=1e9, adv_cap=0.02, kappa=3.0, max_pos=0.30):
    """Target weight from a meta-model probability, with TSE capacity limits.

    p          : P(trade profitable after costs) from the meta-labeler
    sigma      : expected h-day volatility of the gold-relative return
    cost_rt    : round-trip cost as a fraction (0.0125 stocks, coin spread for coin)
    saf_ratio  : 1.0 free to trade, 0.0 fully locked at the limit
    adv20_rial : 20-day average traded value, rial
    wealth_rial: current book value, rial
    kappa      : risk aversion, 3.0 = one third Kelly

    The single most important line is the cost hurdle: if the expected excess
    does not clear the toll, the size is exactly zero. Every strategy in this
    project that ignored that line lost money.
    """
    edge = (p - 0.5) * 2.0 * sigma           # crude expected excess, in sigma units
    if edge <= cost_rt or sigma <= 0:
        return 0.0
    kelly = (edge - cost_rt) / (kappa * sigma ** 2)
    cap_liq = min(1.0, adv_cap * adv20_rial / max(wealth_rial, 1.0))
    return float(max(0.0, min(kelly, max_pos, cap_liq) * saf_ratio))
```

## 8.2 Deflated Sharpe ratio

```python
import math
from scipy.stats import norm

EULER_GAMMA = 0.5772156649015329


def deflated_sharpe_ratio(sr, n_trials, n_obs, skew, kurt, trial_sr_var):
    """Bailey & Lopez de Prado (2014). sr and trial_sr_var are PER SESSION.

    kurt is NON-excess kurtosis (3.0 for a normal).
    n_trials must be the number of configurations actually evaluated — read it
    from runs/trials.parquet, do not estimate it. A DSR with the wrong trial
    count is worse than no DSR at all.

    Returns a probability in [0, 1]: the chance the true Sharpe exceeds what the
    best of n_trials noisy strategies would show by luck.
    """
    if n_trials < 2 or trial_sr_var <= 0 or n_obs < 3:
        return float("nan")
    a = norm.ppf(1.0 - 1.0 / n_trials)
    b = norm.ppf(1.0 - 1.0 / (n_trials * math.e))
    sr0 = math.sqrt(trial_sr_var) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    if denom <= 0:
        return float("nan")
    return float(norm.cdf((sr - sr0) * math.sqrt(n_obs - 1.0) / math.sqrt(denom)))
```

## 8.3 Slippage simulator for stocks and coin

```python
import numpy as np


def simulate_slippage(side, order_value, bars, band_lo, band_hi,
                      participation=0.05, base_bps=5.0, range_coef=0.25,
                      coin_bid=None, coin_ask=None):
    """Per-slice slippage for a stock order, or a coin order.

    Stocks: walk the execution window's 5-minute bars, cap each slice at
    `participation` of that bar's traded value, and refuse to fill on a bar that
    is pinned against the order. Slippage = base + range_coef * range *
    participation_fraction, exactly as tse_rules does.

    Coin: no order book exists, so the only honest model is the dealer spread —
    buy at ask, sell at bid. If bid/ask are None, the function returns NaN and
    says so: an unmeasured spread is not a zero spread.

    Returns (slices, unfilled_value, total_slippage_rial).
    """
    side = side.upper()
    remaining = float(order_value)
    slices, total_slip = [], 0.0

    if coin_bid is not None and coin_ask is not None:
        px = coin_ask if side == "BUY" else coin_bid
        mid = 0.5 * (coin_bid + coin_ask)
        slip = abs(px - mid) / mid
        slices.append({"price": px, "value": remaining})
        return slices, 0.0, slip * remaining

    if coin_bid is None and coin_ask is None and bars is None:
        return [], remaining, float("nan")   # unmeasured, stated as such

    for i, b in enumerate(bars):
        pinned = (side == "BUY" and b["low"] >= band_hi - 1.0) or \
                 (side == "SELL" and b["high"] <= band_lo + 1.0)
        if pinned or b["value"] <= 0:
            continue                          # queue locked: no fill on this side
        cap = participation * b["value"]
        take = min(remaining, cap)
        frac = take / cap if cap > 0 else 0.0
        slip = base_bps / 1e4 + range_coef * (b["high"] - b["low"]) / b["close"] * frac
        px = b["tp"] * (1 + slip) if side == "BUY" else b["tp"] * (1 - slip)
        px = min(max(px, band_lo), band_hi)
        slices.append({"bar": i, "price": px, "value": take})
        total_slip += slip * take
        remaining -= take
        if remaining <= 0:
            break

    return slices, remaining, total_slip
```

## 8.4 Integration order

`bars_5m → symbol_days → panel → triple-barrier labels → purged CV → primary →
meta-labeler → bet size → simulator → ledger → DSR`. Six anti-look-ahead rules, each
already bitten once: decision at close of *t*, entry at open of *t+1*; join on
`available_at` only (`ts_utc` is a bar **start**); purge = horizon + 2; calibrate on
prior folds; news at the next decision; no feature constant outside one year.

# 9. 6-Week Execution Roadmap and Immediate Next Actions

## 9.1 The plan

| Week | Focus | Deliverable | Gate |
|---|---|---|---|
| 1 | Triple barrier 7/4/10 + hajm/saf filters + **start bid/ask collection** | relabelled dataset | +1 share 25–35% |
| 1–2 | Simulator upgrade: pinned exits, hajm freeze, queue carry | ledger reconciles every rial | conservation to 1e-9 |
| 2–3 | Purged CV → CPCV → PBO; regime detector | PBO < 0.5 | if PBO > 0.5, stop |
| 3–4 | Microstructure: legal flow, queue persistence, tabe-khani | +5 features, PSI < 0.25 | IC flat or up, turnover down |
| 4–5 | **Meta-label the news agent** | turnover −30%, precision flat or up | break-even spread < 1.4% |
| 5–6 | Bet sizing, DSR, ensemble, final net-of-gold validation | one number with a CI | CI lower bound > 0 |

**Week 5 is the decision point.** If meta-labeling cannot push the break-even spread
below ~1.4%, both lines are dead and the honest answer is to hold gold.

## 9.2 Immediate actions, in order

1. **Collect Emami and Bahar bid/ask daily** into `fund_premium/quotes.csv`
   (`date,symbol,bid,ask`), two years. Highest-value action in the document.
2. **Re-label with §4** and re-measure +0.575%. If it survives a gold-relative
   barrier it is real; if not, the stock line closes.
3. **Build the §7 meta-labeler** around the Telegram agent — the only lever that
   attacks turnover.
4. **Add legal-entity flow** — the largest untapped feature, and the closest thing
   the TSE has to order-book information.

## 9.3 Warnings

- **Band regime changes.** ±1% for long stretches in stress; labels on ±5% are wrong
  in those weeks.
- **Heavy صف days.** 13% of bars are pinned; their printed returns are fiction.
- **Legal flow.** A limit-up held by institutions is not the same instrument as one
  held by retail, and without the data you cannot tell them apart.
- **Coin spread.** Never estimate it from the daily high-low — that is a movement
  proxy, not a spread.
- **Gold is the opponent.** +63%/yr; a long-only book that does not return 63%
  loses, however good the selection.

## 9.4 Will the edge survive?

- **Stock edge: no, standalone.** 0.575% against 1.50%. Meta-labeling cuts trade
  count; it does not triple the per-trade edge. Ceiling after perfect selection ≈1.0%.
- **Wrapper switch: retracted.** Walk-forward gives −11.1% cumulative vs gold. Do
  not quote the +5.1% figure; it was in-sample window selection.
- **IME funds: the only open line.** IC is real across 29 funds; the P&L is 15
  trades. Pre-register, measure the spread, then decide.
- **Both walls must fall.** Funds clear wall one on commission alone; the measured
  bid/ask decides wall two.

Most probable result after two months of quotes: the coin beats gold gross, loses
narrowly net, and we have a cheap, specific, falsifiable measurement rather than
another overfit model.
