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


def _price_history(con: sqlite3.Connection, lookback: int = LOOKBACK,
                   as_of: int | None = None) -> pd.DataFrame:
    """Close series from daily bars, with the latest quote as today's close.

    The collector writes `quotes` every poll; `bars_daily` is only refreshed by
    an explicit backfill. Reading only `bars_daily` made a "live" score silently
    stale. The newest quote per symbol is therefore appended as its own session
    row (or replaces the bar row for the same date), using `last` first because
    it matches the research panel's pDrCotVal field.
    """
    rows = con.execute(
        "SELECT i.symbol, b.d_even, b.close, b.last_price "
        "FROM bars_daily b JOIN instruments i USING(ins_code) "
        " WHERE (? IS NULL OR b.d_even <= ?)"
        " ORDER BY i.symbol, b.d_even", (as_of, as_of)).fetchall()
    quotes = con.execute(
        "SELECT i.symbol, q.d_even, q.h_even, q.last, q.close,"
        " q.ref, q.volume, q.state, q.ins_code"
        " FROM quotes q JOIN instruments i USING(ins_code)"
        " WHERE q.id = (SELECT q2.id FROM quotes q2"
        "               WHERE q2.ins_code = q.ins_code"
        "               ORDER BY q2.d_even DESC, q2.h_even DESC LIMIT 1)"
        " AND (? IS NULL OR q.d_even <= ?)", (as_of, as_of)).fetchall()
    if not rows and not quotes:
        return pd.DataFrame()

    frames = []
    if rows:
        df = pd.DataFrame([dict(r) for r in rows])
        df["px"] = df["last_price"].fillna(df["close"])
        frames.append(df[["symbol", "d_even", "px"]])

    if quotes:
        qd = pd.DataFrame([dict(r) for r in quotes])
        # A quote with no usable price is not a new daily close.
        qd["px"] = pd.to_numeric(qd["last"], errors="coerce").fillna(
            pd.to_numeric(qd["close"], errors="coerce"))
        qd = qd[qd["px"].notna()]
        frames.append(qd[["symbol", "d_even", "px"]])

    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    # Quote rows come after bars, so a same-date quote wins on duplicate.
    df = df.sort_values(["symbol", "d_even"]).drop_duplicates(
        ["symbol", "d_even"], keep="last")
    wide = df.pivot_table(index="d_even", columns="symbol", values="px",
                          aggfunc="last")
    return wide.sort_index().tail(lookback + 2)


def price_freshness(con: sqlite3.Connection, at=None) -> dict:
    """Describe whether today's quote data is present and usable.

    `at` is an optional aware datetime, primarily for hermetic tests. The
    expected session date is computed in Asia/Tehran; Thu/Fri fall back to the
    previous Wednesday. Exchange holidays are not modelled, so a holiday can
    look stale — which is deliberately conservative for a paper engine.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Tehran")
    now = (at or datetime.now(tz)).astimezone(tz)
    expected = now.date()
    if now.hour < 9:
        expected -= timedelta(days=1)
    while expected.weekday() in (3, 4):          # Thu, Fri
        expected -= timedelta(days=1)
    expected_int = int(expected.strftime("%Y%m%d"))

    row = con.execute(
        "SELECT MAX(d_even) latest, COUNT(DISTINCT ins_code) n,"
        " SUM(CASE WHEN COALESCE(last, close) IS NULL"
        "          OR COALESCE(last, close) <= 0 THEN 1 ELSE 0 END) bad"
        " FROM quotes WHERE d_even = ?", (expected_int,)).fetchone()
    latest = con.execute("SELECT MAX(d_even) FROM quotes").fetchone()[0]
    n = int(row["n"] or 0)
    bad = int(row["bad"] or 0)
    ok = (n > 0 and bad == 0 and latest is not None
          and int(latest) == expected_int)
    return {
        "ok": ok,
        "expected_session": expected_int,
        "latest_quote": int(latest) if latest is not None else None,
        "quotes_for_expected_session": n,
        "bad_price_quotes": bad,
        "reason": ("fresh" if ok else
                   f"expected session {expected_int}, latest quote {latest},"
                   f" usable quotes {n}"),
    }


def score_momentum(con: sqlite3.Connection, as_of: int | None = None) -> pd.DataFrame:
    """Rank the universe by short-horizon relative momentum."""
    wide = _price_history(con, as_of=as_of)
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


def score_h3(con: sqlite3.Connection, as_of: int | None = None) -> pd.DataFrame:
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

    df = F.build(as_of=as_of)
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


def score(con: sqlite3.Connection, prefer: str | None = None,
          as_of: int | None = None) -> tuple[pd.DataFrame, str]:
    """Returns (scores, scorer_name). Never raises on the baseline path.

    `prefer` comes from the user's saved settings. A preference for h3 is not a
    guarantee: if catboost or the feature build is unavailable, the baseline
    runs and is reported as such. `rule_hash(name)` must then use the returned
    name, not the preference.
    """
    target = prefer or usable()
    if target == "h3" and usable() == "h3":
        try:
            return score_h3(con, as_of=as_of), "h3"
        except Exception:                                    # noqa: BLE001
            pass
    return score_momentum(con, as_of=as_of), "momentum"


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
