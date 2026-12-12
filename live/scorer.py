"""Scoring layer for the paper engine.

Two scorers, one interface:

  h3        the research model (CatBoost triple-barrier on 3-session excess
            return). Loaded only if models/h3.cbm exists AND passes the
            integrity contract in configs/frozen_rule.yaml.
  momentum  a transparent baseline used when h3 is absent or unverifiable.

Why a baseline exists at all: when the live platform was built the research
model had never been persisted — only its predictions were. Without a scorer the
engine has nothing to rank, and the whole platform sits idle. So the engine runs
`momentum` and **labels every decision with the scorer name**, so nobody can
mistake baseline output for validated research output. `decisions.rule_hash`
carries it.

`models/h3.cbm` now exists (produced by the frozen recipe after the rule was
frozen), so the artifact is no longer assumed — it is checked. `verify_model()`
compares the file's sha256 and its ordered feature list against the contract,
and every fallback records *why* it happened in `model_status()["runtime"]`.

The baseline is deliberately simple and disclosed:
    score = 5-session relative return (symbol minus equal-weight universe),
            tilted by whether price sits above its own 5-session mean.
It is a momentum rule, nothing more. It is NOT the validated model, and the
research's own conclusion — that nothing beat gold — is not overturned by it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from live import db
from live.config import ROOT, UNIVERSE

logger = logging.getLogger(__name__)

LOOKBACK = 5
MODEL_PATH = ROOT / "models" / "h3.cbm"
FEATURES_PATH = ROOT / "models" / "h3_features.json"
CONTRACT_PATH = ROOT / "configs" / "frozen_rule.yaml"

# Verification vocabulary. `verify_model()` returns exactly one of these; the
# runtime block adds the two states that only exist after a scoring attempt.
STATUS_VERIFIED = "verified"
STATUS_MISSING = "missing"
STATUS_HASH_MISMATCH = "hash_mismatch"
STATUS_SCHEMA_MISMATCH = "schema_mismatch"
STATUS_UNREADABLE = "unreadable"
STATUS_CONTRACT_MISSING = "contract_missing"
STATUS_LOAD_EXCEPTION = "load_exception"
STATUS_MOMENTUM_ACTIVE = "momentum_active"
STATUS_H3_USED = "h3_used"

_CHUNK = 1 << 20


def sha256_file(path: Path | str) -> str | None:
    """SHA-256 of a file, or None when it cannot be read. Never raises."""
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(_CHUNK), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _display(path: Path | str) -> str:
    """Repo-relative label, so status payloads never leak host paths."""
    p = Path(path)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except (ValueError, OSError):
        return p.name


def _check(name: str, ok: bool | None, detail: str = "") -> dict:
    return {"name": name, "ok": ok, "detail": detail}


def _fingerprint(*paths: Path | str) -> tuple:
    """Cheap change detector: path + size + mtime_ns, tolerant of absence."""
    out = []
    for p in paths:
        try:
            st = Path(p).stat()
            out.append((str(p), st.st_size, st.st_mtime_ns))
        except OSError:
            out.append((str(p), None, None))
    return tuple(out)


_contract_cache: dict = {"key": None, "value": None}
_verify_cache: dict = {"key": None, "value": None}
_runtime: dict = {"status": "unknown", "reason": "", "at": None}


def model_contract(contract_path: Path | str | None = None) -> dict:
    """Read the model/provenance contract out of configs/frozen_rule.yaml.

    Returns {} when the contract is absent or unreadable. Verification then
    reports `contract_missing` rather than inventing an expected hash: a
    missing contract must never be mistaken for a passing check.
    """
    p = Path(contract_path) if contract_path is not None else CONTRACT_PATH
    try:
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime_ns)
    except OSError:
        return {}
    if _contract_cache["key"] == key:
        return dict(_contract_cache["value"] or {})
    try:
        import yaml
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:                                             # noqa: BLE001
        return {}
    model = raw.get("model") or {}
    schema = model.get("feature_schema") or {}
    features = schema.get("features")
    value = {
        "sha256": str(model.get("artifact_sha256") or "").strip().lower(),
        "size_bytes": model.get("artifact_size_bytes"),
        "features_sha256": str(schema.get("artifact_sha256") or "").strip().lower(),
        "feature_count": schema.get("count"),
        "features": [str(f) for f in features] if isinstance(features, list) else [],
    }
    _contract_cache.update(key=key, value=value)
    return dict(value)


def verify_model(*, model_path: Path | str | None = None,
                 features_path: Path | str | None = None,
                 contract_path: Path | str | None = None,
                 use_cache: bool = True) -> dict:
    """Check artifact identity and the feature contract. Never raises.

    Checks, in order: existence, sha256, feature count, feature order, and —
    when `live.features` is importable — that the module's FEATURES list is
    byte-identical to the model's recorded list. The last check is what stops a
    reordered or re-meaning input matrix from passing as "verified".
    """
    mp = Path(model_path) if model_path is not None else MODEL_PATH
    fp = Path(features_path) if features_path is not None else FEATURES_PATH
    cp = Path(contract_path) if contract_path is not None else CONTRACT_PATH

    key = _fingerprint(mp, fp, cp)
    if use_cache and _verify_cache["key"] == key:
        return dict(_verify_cache["value"])

    contract = model_contract(cp)
    expected_sha = contract.get("sha256") or None
    expected_n = contract.get("feature_count")
    checks: list[dict] = []
    actual_sha: str | None = None
    actual_n: int | None = None

    def result(status: str, reason: str) -> dict:
        out = {
            "status": status,
            "reason": reason,
            "checks": checks,
            "artifact": _display(mp),
            "features_artifact": _display(fp),
            "expected_sha256": expected_sha,
            "actual_sha256": actual_sha,
            "expected_features": expected_n,
            "actual_features": actual_n,
            "features_sha256": sha256_file(fp),
            "size_bytes": mp.stat().st_size if mp.is_file() else None,
        }
        _verify_cache.update(key=key, value=dict(out))
        return out

    # 1. existence
    if not mp.is_file():
        checks.append(_check("exists", False, "artifact not found"))
        return result(STATUS_MISSING, f"{_display(mp)} not found")
    checks.append(_check("exists", True, _display(mp)))

    # 2. hash (size is reported alongside: a hash match implies the size)
    actual_sha = sha256_file(mp)
    if actual_sha is None:
        checks.append(_check("sha256", False, "artifact unreadable"))
        return result(STATUS_UNREADABLE, f"{_display(mp)} unreadable")
    if not expected_sha:
        checks.append(_check("sha256", False, "no artifact_sha256 in contract"))
        return result(STATUS_CONTRACT_MISSING,
                      "contract has no model.artifact_sha256")
    if actual_sha != expected_sha:
        checks.append(_check("sha256", False,
                             f"{actual_sha[:16]} != {expected_sha[:16]}"))
        return result(STATUS_HASH_MISMATCH,
                      f"artifact sha256 {actual_sha[:16]} does not match"
                      f" contract {expected_sha[:16]}")
    checks.append(_check("sha256", True, actual_sha[:16]))

    # 3. recorded feature list must exist and parse
    try:
        recorded = json.loads(fp.read_text(encoding="utf-8"))
        if not isinstance(recorded, list):
            raise TypeError("features artifact is not a list")
        recorded = [str(x) for x in recorded]
    except Exception as exc:                                      # noqa: BLE001
        checks.append(_check("features_artifact", False,
                             type(exc).__name__))
        return result(STATUS_SCHEMA_MISMATCH,
                      f"{_display(fp)} unreadable: {type(exc).__name__}")
    actual_n = len(recorded)
    checks.append(_check("features_artifact", True, f"{actual_n} features"))

    # 4. count
    if expected_n is not None and int(expected_n) != actual_n:
        checks.append(_check("feature_count", False,
                             f"{actual_n} != {expected_n}"))
        return result(STATUS_SCHEMA_MISMATCH,
                      f"feature count {actual_n} does not match contract"
                      f" {expected_n}")
    checks.append(_check("feature_count", True, str(actual_n)))

    # 5. ordering, against the contract
    contract_features = contract.get("features") or []
    if contract_features and recorded != contract_features:
        idx = next((i for i, (a, b) in enumerate(
            zip(recorded, contract_features)) if a != b), None)
        checks.append(_check("feature_order", False,
                             f"first difference at index {idx}"))
        return result(STATUS_SCHEMA_MISMATCH,
                      f"feature order differs from contract at index {idx}")
    checks.append(_check("feature_order", True, "exact"))

    # 6. ordering, against the implementation that builds the matrix
    try:
        from live import features as _features
        live_features = [str(f) for f in _features.FEATURES]
    except Exception:                                             # noqa: BLE001
        live_features = []
        checks.append(_check("features_module", None, "unavailable"))
    if live_features:
        if live_features != recorded:
            idx = next((i for i, (a, b) in enumerate(
                zip(live_features, recorded)) if a != b), None)
            checks.append(_check("features_module", False,
                                 f"first difference at index {idx}"))
            return result(STATUS_SCHEMA_MISMATCH,
                          "live/features.FEATURES differs from the model's"
                          f" recorded list at index {idx}")
        checks.append(_check("features_module", True, f"{len(live_features)} features"))

    return result(STATUS_VERIFIED, "artifact and feature schema verified")


def _record(status: str, reason: str = "") -> None:
    """Remember the last runtime outcome so a fallback is never silent."""
    _runtime.update(status=status, reason=reason,
                    at=datetime.now(UTC).isoformat(timespec="seconds"))


def model_status() -> dict:
    """Verification result plus the last runtime outcome. Never raises."""
    out = verify_model()
    out["runtime"] = dict(_runtime)
    out["declared_scorer"] = available()
    return out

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
    from live.config import RESEARCH_UNIVERSE, UNIVERSE, store_symbols
    base = rule_hash(name)
    if base == "unknown":
        return base
    # Key off the STORE, not off UNIVERSE. Growing the store from 33 to 51 names
    # changes the cross-section and the rank pool exactly as much as editing
    # UNIVERSE would, but leaves UNIVERSE untouched (deliberately — it is the
    # frozen panel). Hashing only UNIVERSE would have recorded 18 new symbols as
    # the same frozen rule, which is the opposite of what this suffix is for.
    live_count = max(len(UNIVERSE), len(store_symbols()))
    if live_count <= len(RESEARCH_UNIVERSE):
        return base
    return f"{base}__expanded{live_count}_UNVALIDATED"


def available() -> str:
    """Declared/intended scorer, from the presence of the model artifact."""
    return "h3" if MODEL_PATH.exists() else "momentum"


def usable() -> str:
    """Which scorer can actually execute right now.

    Requires three independent things: the artifact passes the integrity
    contract, catboost imports, and the feature builder imports. Any failure
    degrades to momentum — never to an exception, and never silently: the
    reason lands in `model_status()["runtime"]` and in the log.
    """
    if verify_model()["status"] != STATUS_VERIFIED:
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
    # Retired rows can remain in `instruments` after a symbol leaves the watch
    # list. Without an explicit universe filter they leak into the cross-
    # sectional rank (and shift every other symbol's percentile), so restrict
    # both sources to the configured universe.
    marks = ",".join("?" for _ in UNIVERSE)
    rows = con.execute(
        "SELECT i.symbol, b.d_even, b.close, b.last_price "
        "FROM bars_daily b JOIN instruments i USING(ins_code) "
        f" WHERE i.symbol IN ({marks}) AND (? IS NULL OR b.d_even <= ?)"
        " ORDER BY i.symbol, b.d_even", (*UNIVERSE, as_of, as_of)).fetchall()
    quotes = con.execute(
        "SELECT i.symbol, q.d_even, q.h_even, q.last, q.close,"
        " q.ref, q.volume, q.state, q.ins_code"
        " FROM quotes q JOIN instruments i USING(ins_code)"
        f" WHERE i.symbol IN ({marks}) AND q.id ="
        "   (SELECT q2.id FROM quotes q2"
        "    WHERE q2.ins_code = q.ins_code"
        "    ORDER BY q2.d_even DESC, q2.h_even DESC LIMIT 1)"
        " AND (? IS NULL OR q.d_even <= ?)",
        (*UNIVERSE, as_of, as_of)).fetchall()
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


def _calendar():
    """The layered market calendar, imported lazily to keep import cost off module load."""
    from live import calendar_ir as cal

    return cal.get_calendar()


def price_freshness(con: sqlite3.Connection, at=None) -> dict:
    """Describe whether the expected universe has usable current-session data.

    `at` is an optional aware datetime, primarily for hermetic tests. The
    expected session date is computed in Asia/Tehran from `live.calendar_ir`,
    which knows the holidays; before that this walked back past Thu/Fri only,
    so on a holiday it expected a session that never existed and every symbol
    looked stale. Weekends and holidays now both step back to the last real
    session, which is what "current" means for a paper engine.

    A symbol is covered only when it has at least one quote for the expected
    session with ``COALESCE(last, close) > 0``. Volume, trade count, OHLC
    inequalities and suspended state are not used to reject coverage.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Tehran")
    now = (at or datetime.now(tz)).astimezone(tz)
    expected = now.date()
    if now.hour < 9 or not _calendar().is_session(expected):
        # Before the bell the current session has not printed yet, and a
        # weekend/holiday has no session at all: both belong to the last one.
        expected -= timedelta(days=1)
    back = _calendar().prev_session(expected + timedelta(days=1))
    if back is not None:
        expected = back
    expected_int = int(expected.strftime("%Y%m%d"))

    marks = ",".join("?" for _ in UNIVERSE)
    rows = con.execute(
        "SELECT i.symbol,"
        " SUM(CASE WHEN COALESCE(q.last, q.close) > 0 THEN 1 ELSE 0 END) usable,"
        " SUM(CASE WHEN COALESCE(q.last, q.close) IS NULL"
        "          OR COALESCE(q.last, q.close) <= 0 THEN 1 ELSE 0 END) bad,"
        " MAX(CASE WHEN q.state LIKE '%ممنوع%' OR q.state LIKE '%توقف%'"
        "          THEN 1 ELSE 0 END) suspended"
        " FROM instruments i"
        " LEFT JOIN quotes q ON q.ins_code = i.ins_code AND q.d_even = ?"
        f" WHERE i.symbol IN ({marks})"
        " GROUP BY i.symbol",
        (expected_int, *UNIVERSE)).fetchall()
    covered = {r[0] for r in rows if int(r[1] or 0) > 0}
    missing = [s for s in UNIVERSE if s not in covered]
    bad = sum(int(r[2] or 0) for r in rows)
    suspended = sorted(r[0] for r in rows
                       if r[0] in covered and int(r[3] or 0) > 0)
    latest = con.execute("SELECT MAX(d_even) FROM quotes").fetchone()[0]
    n = len(covered)
    ok = (not missing and bad == 0 and latest is not None
          and int(latest) == expected_int)
    if ok:
        reason = "fresh"
    else:
        miss = ",".join(missing[:5])
        if len(missing) > 5:
            miss += f"...+{len(missing)-5}"
        reason = (f"expected session {expected_int}, latest quote {latest},"
                  f" covered {n}/{len(UNIVERSE)}, missing {len(missing)}"
                  f" [{miss}], bad prices {bad}")
    return {
        "ok": ok,
        "expected_session": expected_int,
        "latest_quote": int(latest) if latest is not None else None,
        "quotes_for_expected_session": n,
        "expected_symbols": len(UNIVERSE),
        "covered_symbols": sorted(covered),
        "missing_symbols": missing,
        "suspended_symbols": suspended,
        "bad_price_quotes": bad,
        "reason": reason,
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
    guarantee: if the artifact fails verification, catboost is missing, or the
    feature build raises, the baseline runs and is reported as such.
    `rule_hash(name)` must then use the returned name, not the preference.

    The dispatch itself is unchanged — this only records *why* h3 was skipped
    so the fallback is observable instead of inferred.
    """
    target = prefer or usable()
    if target == "h3" and usable() == "h3":
        try:
            scores = score_h3(con, as_of=as_of)
            _record(STATUS_H3_USED, "artifact verified")
            return scores, "h3"
        except Exception as exc:                                 # noqa: BLE001
            _record(STATUS_LOAD_EXCEPTION, f"{type(exc).__name__}: {exc}")
            logger.warning("h3 scoring failed (%s: %s); using momentum",
                           type(exc).__name__, exc)
    else:
        status = verify_model()
        reason = (f"requested={target}; verification={status['status']}"
                  f" ({status['reason']})")
        _record(STATUS_MOMENTUM_ACTIVE, reason)
        if target == "h3":
            logger.warning("h3 requested but unusable: %s", reason)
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
    print(f"scorer: {name}  (rule {rule_hash(name)})")
    print(s.to_string(index=False) if not s.empty else "no data")
