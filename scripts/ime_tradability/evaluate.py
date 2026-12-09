"""Trade construction and inference for the IME fund premium test.

Three things here are easy to get wrong and are therefore explicit:

1. **The signal must be ex-ante.** `primary` is the share of changed closes over
   the *previous* 20 sessions, shifted by one, so nothing at `t` is used to
   decide `t`. Entry is at `t+1`, not at `t` — the old `ime_crosssection.py`
   credited the signal day's own return to the position (its line 131), which is
   a one-session look-ahead.

2. **Cost is charged on both legs.** The old script charged half a round trip at
   entry and nothing at exit (its line 138). Here the full round trip is
   subtracted from the gold-neutral excess.

3. **Inference clusters by entry date.** Many funds fire on the same day, so raw
   trade counts overstate independence. The clustered t-stat is the one that
   counts; the naive one is reported only as a design-effect diagnostic.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import premium as prem_mod
from . import sessions as sess
from . import tradability as trad

COST_BASE = 0.0023475      # 0.116% buy + 0.11875% sell
COST_STRESS = 0.010
HORIZON = 5
THRESHOLDS = (0.01, 0.02, 0.03)
MAX_EXIT_DELAY = 10


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

def build_panel(root: str = ".", ref_lag: int = 1) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Per-fund session frames with premium, flags and marks.

    Returns (panel_by_fund, calendar_verdicts).
    """
    raw = sess.load_raw(root)
    verdicts = sess.verify_calendar(raw)
    d = sess.apply_calendar(raw, verdicts)
    d = sess.attach_reference(d, root)

    panel: dict[str, pd.DataFrame] = {}
    for f, g in d.groupby("fund", sort=True):
        g = g.sort_values("date").reset_index(drop=True)
        p, seg = prem_mod.premium_by_segment(
            g.set_index("date")["close"], g.set_index("date")["gold18"],
            forced=sess.forced_splits(f), ref_lag=ref_lag)
        g["premium"] = p.to_numpy()
        g["segment"] = seg.to_numpy()
        g["primary"] = trad.primary_flag(g["close"]).to_numpy()
        g["fill_day"] = trad.fill_day_flag(g["close"]).to_numpy()
        panel[f] = g
    return panel, verdicts


# ---------------------------------------------------------------------------
# Trades
# ---------------------------------------------------------------------------

def trades_for_fund(g: pd.DataFrame, thresh: float, variant: str) -> list[dict]:
    """One fund's trade list. `variant` in {"primary","sensitivity"}."""
    n = len(g)
    close = g["close"].to_numpy(float)
    gold = g["gold18"].to_numpy(float)
    prem = g["premium"].to_numpy(float)
    prim = g["primary"].to_numpy(bool)
    fill = g["fill_day"].to_numpy(bool)
    seg = g["segment"].to_numpy()
    dates = g["date"].to_numpy()

    out: list[dict] = []
    busy_until = -1
    for t in range(n):
        if t <= busy_until:
            continue
        if not np.isfinite(prem[t]) or prem[t] > -thresh:
            continue
        if variant == "primary" and not prim[t]:
            continue
        i, j = t + 1, t + 1 + HORIZON
        if j >= n or seg[i] != seg[t] or seg[j] != seg[t]:
            continue                                   # crosses a segment boundary
        if variant == "sensitivity":
            if not fill[i]:
                continue                               # entry day did not trade
            if not fill[j]:                            # roll the exit forward
                k = j
                while k < n and not fill[k] and k - j <= MAX_EXIT_DELAY and seg[k] == seg[t]:
                    k += 1
                if k >= n or not fill[k] or seg[k] != seg[t]:
                    continue
                j = k
        if not (np.isfinite(close[i]) and np.isfinite(close[j])
                and np.isfinite(gold[i]) and np.isfinite(gold[j])
                and close[i] > 0 and gold[i] > 0):
            continue
        r_fund = close[j] / close[i] - 1.0
        r_gold = gold[j] / gold[i] - 1.0
        excess = (1.0 + r_fund) / (1.0 + r_gold) - 1.0
        out.append({"fund": None, "entry_idx": int(i), "exit_idx": int(j),
                    "entry_date": dates[i], "exit_date": dates[j],
                    "signal_date": dates[t], "premium": float(prem[t]),
                    "r_fund": float(r_fund), "r_gold": float(r_gold),
                    "excess": float(excess), "held": int(j - i)})
        busy_until = j
    return out


def collect_trades(panel: dict[str, pd.DataFrame], thresh: float,
                   variant: str) -> pd.DataFrame:
    rows: list[dict] = []
    for f, g in panel.items():
        for t in trades_for_fund(g, thresh, variant):
            t["fund"] = f
            rows.append(t)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def date_clustered(x: np.ndarray, clusters: np.ndarray) -> dict:
    """Cluster-robust SE of a mean, clustered on `clusters` (entry date).

    SE = sqrt( sum_g (sum_{i in g} (x_i - mean))^2 ) / N, with a G/(G-1)
    small-sample correction. With one trade per cluster this collapses to the
    usual iid standard error, which is the correct behaviour.
    """
    x = np.asarray(x, float)
    n = len(x)
    if n < 2:
        return {"mean": float(x.mean()) if n else np.nan, "se": np.nan,
                "t": np.nan, "lo": np.nan, "hi": np.nan, "n": n, "clusters": 0}
    mean = float(x.mean())
    resid = x - mean
    df = pd.DataFrame({"r": resid, "g": np.asarray(clusters)})
    sums = df.groupby("g")["r"].sum().to_numpy()
    g_n = len(sums)
    se = float(np.sqrt((sums ** 2).sum())) / n
    if g_n > 1:
        se *= np.sqrt(g_n / (g_n - 1))
    t = mean / se if se > 0 else np.nan
    return {"mean": mean, "se": se, "t": float(t),
            "lo": mean - 1.96 * se, "hi": mean + 1.96 * se,
            "n": n, "clusters": g_n}


def naive_t(x: np.ndarray) -> float:
    x = np.asarray(x, float)
    if len(x) < 2 or x.std(ddof=1) == 0:
        return np.nan
    return float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x))))


def random_baseline(panel: dict[str, pd.DataFrame], variant: str, n_trades: int,
                    hold: int = HORIZON, n_perm: int = 2000, seed: int = 42) -> np.ndarray:
    """Sample entry points from days that satisfy the SAME tradability variant."""
    rng = np.random.default_rng(seed)
    pools = []
    for f, g in panel.items():
        close = g["close"].to_numpy(float)
        gold = g["gold18"].to_numpy(float)
        seg = g["segment"].to_numpy()
        prim = g["primary"].to_numpy(bool)
        fill = g["fill_day"].to_numpy(bool)
        n = len(g)
        for t in range(n - 1 - hold):
            i, j = t + 1, t + 1 + hold
            if j >= n or seg[i] != seg[t] or seg[j] != seg[t]:
                continue
            if variant == "primary" and not prim[t]:
                continue
            if variant == "sensitivity" and not (fill[i] and fill[j]):
                continue
            if not (close[i] > 0 and gold[i] > 0):
                continue
            r = (close[j] / close[i]) / (gold[j] / gold[i]) - 1.0
            pools.append(r)
    pools = np.asarray(pools, float)
    if len(pools) == 0:
        return np.array([])
    k = min(n_trades, len(pools))
    return np.array([rng.choice(pools, size=k, replace=False).mean()
                     for _ in range(n_perm)])


def p_value(obs: float, null: np.ndarray) -> float:
    if null.size == 0:
        return np.nan
    return float((1 + (null >= obs).sum()) / (1 + null.size))


# ---------------------------------------------------------------------------
# Main table
# ---------------------------------------------------------------------------

def evaluate(root: str = ".") -> tuple[pd.DataFrame, dict, pd.DataFrame, pd.DataFrame]:
    panel, verdicts = build_panel(root)
    rows = []
    for variant in ("primary", "sensitivity"):
        for thresh in THRESHOLDS:
            tr = collect_trades(panel, thresh, variant)
            for cost_name, cost in (("base", COST_BASE), ("stress", COST_STRESS)):
                if len(tr) == 0:
                    rows.append({"variant": variant, "thresh": thresh, "cost": cost_name,
                                 "n": 0, "mean_net": np.nan, "lo": np.nan, "hi": np.nan,
                                 "t_clustered": np.nan, "p_random": np.nan,
                                 "clusters": 0, "primary_cell": False})
                    continue
                net = tr["excess"].to_numpy() - cost
                st = date_clustered(net, tr["entry_date"].to_numpy())
                null = random_baseline(panel, variant, len(tr))
                rows.append({
                    "variant": variant, "thresh": thresh, "cost": cost_name,
                    "n": st["n"], "mean_net": st["mean"], "lo": st["lo"], "hi": st["hi"],
                    "t_clustered": st["t"], "t_naive": naive_t(net),
                    "p_random": p_value(st["mean"], null),
                    "clusters": st["clusters"],
                    "primary_cell": bool(variant == "primary" and thresh == 0.02
                                         and cost_name == "base"),
                })
    table = pd.DataFrame(rows)
    return table, {"panel": panel, "verdicts": verdicts}, panel_to_frame(panel), collect_trades(panel, 0.02, "primary")


def panel_to_frame(panel: dict[str, pd.DataFrame]) -> pd.DataFrame:
    frames = []
    for f, g in panel.items():
        g = g.copy()
        g["fund"] = f
        frames.append(g)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def halves(tr: pd.DataFrame, cost: float = COST_BASE) -> pd.DataFrame:
    """First half versus second half, split on the median entry date."""
    if tr.empty:
        return pd.DataFrame()
    cut = tr["entry_date"].sort_values().iloc[len(tr) // 2]
    out = []
    for name, m in (("first", tr["entry_date"] <= cut), ("second", tr["entry_date"] > cut)):
        sub = tr[m]
        net = sub["excess"].to_numpy() - cost
        st = date_clustered(net, sub["entry_date"].to_numpy())
        out.append({"half": name, "cut": cut, "n": st["n"], "mean_net": st["mean"],
                    "lo": st["lo"], "hi": st["hi"], "t": st["t"]})
    return pd.DataFrame(out)


def per_fund(tr: pd.DataFrame, cost: float = COST_BASE) -> pd.DataFrame:
    if tr.empty:
        return pd.DataFrame()
    out = []
    for f, g in tr.groupby("fund"):
        net = g["excess"].to_numpy() - cost
        out.append({"fund": f, "n": len(g), "mean_net": net.mean(),
                    "median_net": float(np.median(net)),
                    "win_rate": float((net > 0).mean())})
    return pd.DataFrame(out).sort_values("mean_net", ascending=False).reset_index(drop=True)
