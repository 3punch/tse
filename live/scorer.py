"""Scoring layer for the paper engine.

Two scorers, one interface:

  h3        the research model (CatBoost triple-barrier on 3-session excess
            return). Loaded only if models/h3.cbm exists.
  momentum  a transparent baseline used until h3 is retrained.

Why a baseline exists at all: the research model was never persisted — only its
predictions were. Without a scorer the engine has nothing to rank, and the whole
platform sits idle. So the engine runs `momentum` and **labels every decision
with the scorer name**, so nobody can mistake baseline output for validated
research output. `decisions.rule_hash` carries it.

The baseline is deliberately simple and disclosed:
    score = 5-session relative return (symbol minus equal-weight universe),
            tilted by whether price sits above its own 5-session mean.
It is a momentum rule, nothing more. It is NOT the validated model, and the
research's own conclusion — that nothing beat gold — is not overturned by it.
"""

from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from live import db
from live.config import ROOT

LOOKBACK = 5
MODEL_PATH = ROOT / "models" / "h3.cbm"
# The rule hash must follow the scorer, otherwise a decision row cannot tell you
# which rule produced it. h3 and the momentum baseline are different rules with
# different evidence behind them.
_HASHES = {"h3": "h3_triple_barrier_v1", "momentum": "baseline_momentum_v1"}


def rule_hash(name: str | None = None) -> str:
    """Hash of the rule that ACTUALLY produced a decision.

    `name` must be the scorer returned by `score()`, not `available()`.
    `available()` only reports intent (the .cbm file exists); `score()` can
    silently fall back to momentum when catboost is missing or the feature build
    fails. Writing the intent into `decisions.rule_hash` labels a momentum
    decision as research output — the exact drift this column exists to catch.
    """
    return _HASHES.get(name or available(), "unknown")


def live_rule_hash(name: str | None = None) -> str:
    """Hash written into paper decisions — includes the live universe drift.

    Expanding the live watch universe changes the cross-sectional features and
    the rank pool. It is NOT the frozen research rule, even when the same model
    file is loaded. The suffix makes that visible instead of pretending the
    20-name verdict still applies.
    """
    from live.config import RESEARCH_UNIVERSE, UNIVERSE
    base = rule_hash(name)
    if base == "unknown" or set(UNIVERSE) == set(RESEARCH_UNIVERSE):
        return base
    return f"{base}__expanded{len(UNIVERSE)}_UNVALIDATED"


def available() -> str:
    """Declared/intended scorer, from the presence of the model artifact."""
    return "h3" if MODEL_PATH.exists() else "momentum"


def usable() -> str:
    """Which scorer can actually execute right now (catboost import included)."""
    if not MODEL_PATH.exists():
        return "momentum"
    try:
        import catboost  # noqa: F401
        from live import features  # noqa: F401
    except Exception:                                            # noqa: BLE001
        return "momentum"
    return "h3"


def _price_history(con: sqlite3.Connection, lookback: int = LOOKBACK) -> pd.DataFrame:
    """Close series per symbol from bars_daily, plus today's live quote."""
    rows = con.execute(
        "SELECT i.symbol, b.d_even, b.close, b.last_price "
        "FROM bars_daily b JOIN instruments i USING(ins_code) "
        "ORDER BY i.symbol, b.d_even").fetchall()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame([dict(r) for r in rows])
    # last_price is the last traded price and matches the research panel exactly
    # (pDrCotVal, verified 100% on 80 overlapping days); fall back to close.
    df["px"] = df["last_price"].fillna(df["close"])
    wide = df.pivot_table(index="d_even", columns="symbol", values="px", aggfunc="last")
    return wide.sort_index().tail(lookback + 2)


def score_momentum(con: sqlite3.Connection) -> pd.DataFrame:
    """Rank the universe by short-horizon relative momentum."""
    wide = _price_history(con)
    if wide.empty or len(wide) < 3:
        return pd.DataFrame(columns=["symbol", "score", "detail"])

    ret = wide.pct_change().iloc[-1]                     # 1-session return
    # 5-session cumulative return per symbol
    mom = (wide.iloc[-1] / wide.iloc[max(0, len(wide) - LOOKBACK - 1)] - 1)
    universe = mom.mean()                                # equal-weight benchmark
    excess = mom - universe
    # trend confirmation: above the short mean?
    above = (wide.iloc[-1] > wide.mean()).astype(float)

    raw = excess.rank(pct=True) * 0.75 + above.rank(pct=True) * 0.25
    # A fresh DB can be missing the last bars for some names. Ranking keeps
    # those as NaN; JSON cannot serialise NaN, so exclude them from the
    # ranking entirely instead of shipping a broken score to the UI.
    raw = raw.dropna()
    out = pd.DataFrame({
        "symbol": raw.index,
        "score": raw.values,
        "detail": [
            f"mom5={mom[s]:+.2%} excess={excess[s]:+.2%} "
            f"above_mean={'yes' if above[s] else 'no'} d1={ret.get(s, 0):+.2%}"
            for s in raw.index
        ],
    })
    return out.sort_values("score", ascending=False).reset_index(drop=True)


def score_h3(con: sqlite3.Connection) -> pd.DataFrame:
    """Research model: CatBoost triple-barrier on 3-session excess return.

    Features come from live/features.py, which reuses phase1_features'
    `daily_from_bars` and the identical expressions, and is verified against
    features_stage1 on two sessions (20/20 symbols, all 22 features, rtol 1e-5).

    The gate stays a *cross-sectional rank*, not the raw probability. The frozen
    rule's 0.90 quantile means "the top name of twenty"; if we compared a raw
    probability against 0.90 instead, the gate would almost never open because
    the model is calibrated to a 0.33 base rate. Ranking keeps the gate's meaning
    identical to the momentum scorer, so the two are comparable.
    """
    from catboost import CatBoostClassifier

    from live import features as F

    if not MODEL_PATH.exists():
        raise FileNotFoundError(MODEL_PATH)

    df = F.build()
    if df.empty:
        return pd.DataFrame(columns=["symbol", "score", "detail"])

    model = CatBoostClassifier()
    model.load_model(str(MODEL_PATH))
    X = df[F.FEATURES].to_numpy(dtype=np.float32)
    proba = model.predict_proba(X)[:, 1]

    out = pd.DataFrame({"symbol": df["symbol"].to_numpy(), "proba": proba})
    out["score"] = out["proba"].rank(pct=True)
    out["detail"] = [
        f"p={p:.3f} rank={r:.2f}" for p, r in zip(out["proba"], out["score"])]
    return out[["symbol", "score", "proba", "detail"]].sort_values(
        "score", ascending=False).reset_index(drop=True)


def score(con: sqlite3.Connection, prefer: str | None = None
          ) -> tuple[pd.DataFrame, str]:
    """Returns (scores, scorer_name). Never raises on the baseline path.

    `prefer` comes from the user's saved settings. A preference for h3 is not a
    guarantee: if catboost or the feature build is unavailable, the baseline
    runs and is reported as such. `rule_hash(name)` must then use the returned
    name, not the preference.
    """
    target = prefer or usable()
    if target == "h3" and usable() == "h3":
        try:
            return score_h3(con), "h3"
        except Exception:                                    # noqa: BLE001
            pass
    return score_momentum(con), "momentum"


def threshold(scores: pd.DataFrame, q: float = 0.90) -> float:
    """Top-quantile cut, matching the frozen rule's structure."""
    if scores.empty:
        return 1.1
    return float(scores["score"].quantile(q))


if __name__ == "__main__":
    db.init()
    with db.connect() as con:
        s, name = score(con)
    print(f"scorer: {name}  (rule {RULE_HASH})")
    print(s.to_string(index=False) if not s.empty else "no data")
