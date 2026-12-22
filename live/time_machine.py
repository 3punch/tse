"""Market Time Machine — trader flight simulator over real 5-min bars & news.

No real orders, no recommendations. Replays historical sessions bar by bar
(5-minute candles, news headlines up to that timestamp, corporate actions,
and any recorded orderbook snapshots) and lets the user practice paper
decisions—including Blind Challenge sessions where symbol & date stay hidden
until the session completes.
"""

from __future__ import annotations

import json
import os
import random
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from live import config as cfg
from live import db as db_mod
from live import orderbook_recorder, user_store
from live.config import COST_RT_MAIN, ROOT

TM_STATE_PATH = Path(os.environ.get(
    "TSE_TIME_MACHINE_PATH", ROOT / "runtime_config" / "time_machine.json"))
GOLD_COST_RT = 0.0024
MAX_SESSIONS_PER_USER = max(5, int(os.environ.get("TSE_TM_MAX_SESSIONS", "20")))
SESSION_TTL_DAYS = max(1, int(os.environ.get("TSE_TM_TTL_DAYS", "14")))


class TimeMachineError(ValueError):
    """Validation error with a Persian message."""


def _fee_side(symbol: str) -> float:
    return (GOLD_COST_RT / 2.0) if symbol == "عیار" else (COST_RT_MAIN / 2.0)


def _load_sessions(uid: str, *, state_path: Path | str | None = None,
                   users_db_path: Path | str | None = None) -> dict:
    empty = {"version": 1, "sessions": []}
    if uid and uid != "local":
        data = user_store.load_blob(uid, "time_machine", empty, path=users_db_path)
        if isinstance(data, dict) and isinstance(data.get("sessions"), list):
            return data
        return empty
    p = Path(state_path) if state_path else TM_STATE_PATH
    if not p.exists():
        return empty
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("sessions"), list):
            return raw
    except (OSError, ValueError):
        pass
    return empty


def _prune_sessions(sessions: list[dict], *, now: datetime | None = None) -> list[dict]:
    ref = now or datetime.now(UTC)
    cutoff = ref - timedelta(days=SESSION_TTL_DAYS)
    kept: list[dict] = []
    for s in sessions:
        if not isinstance(s, dict):
            continue
        ts_raw = s.get("created_at")
        if ts_raw:
            try:
                ts = datetime.fromisoformat(str(ts_raw))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=UTC)
                if ts < cutoff:
                    continue
            except ValueError:
                pass
        kept.append(s)
    return kept[-MAX_SESSIONS_PER_USER:]


def _save_sessions(uid: str, data: dict, *, state_path: Path | str | None = None,
                   users_db_path: Path | str | None = None) -> None:
    trimmed = {"version": 1, "sessions": _prune_sessions(list(data.get("sessions") or []))}
    if uid and uid != "local":
        user_store.save_blob(uid, "time_machine", trimmed, path=users_db_path)
        return
    p = Path(state_path) if state_path else TM_STATE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".tm.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(trimmed, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _load_5m_day(symbol: str, session_date: str | None = None, *,
                 bars_dir: Path | str | None = None) -> tuple[str, list[dict]]:
    bdir = Path(bars_dir) if bars_dir else cfg.BARS_DIR
    p = bdir / f"{symbol}.parquet"
    if not p.exists():
        raise TimeMachineError(f"تاریخچهٔ ۵ دقیقه ای برای نماد «{symbol}» یافت نشد")
    df = pd.read_parquet(p)
    if df.empty:
        raise TimeMachineError(f"داده ای برای نماد «{symbol}» موجود نیست")
    df.columns = [str(c).lower() for c in df.columns]
    ts_col = "ts" if "ts" in df.columns else ("datetime" if "datetime" in df.columns else None)
    if ts_col is None:
        raise TimeMachineError("ستون زمان در فایل کندل یافت نشد")
    ts = pd.to_datetime(df[ts_col], errors="coerce")
    df = df.assign(_ts=ts, _date=ts.dt.strftime("%Y-%m-%d")).dropna(subset=["_ts"])
    # Exclude synthetic 06:10/06:35 reference-price stamp bars when volume == 0
    hhmm = df["_ts"].dt.strftime("%H:%M")
    df = df[~(hhmm.isin(("06:10", "06:35")) & (df["volume"].fillna(0) <= 0))]
    if df.empty:
        raise TimeMachineError("کندل معاملاتی معتبری یافت نشد")

    dates = sorted(df["_date"].unique())
    target = str(session_date or "").strip()
    if not target:
        # Pick the most recent active session with >= 10 bars
        for d in reversed(dates):
            if len(df[df["_date"] == d]) >= 10:
                target = d
                break
        if not target:
            target = dates[-1]
    elif target not in set(dates):
        raise TimeMachineError(f"برای تاریخ {target} کندل ۵ دقیقه ای ثبت نشده است")

    day_df = df[df["_date"] == target].sort_values("_ts")
    bars_out = []
    for _, row in day_df.iterrows():
        c = float(row["close"])
        o = float(row.get("open") or c)
        h = float(row.get("high") or max(o, c))
        lo = float(row.get("low") or min(o, c))
        v = float(row.get("volume") or 0.0)
        bars_out.append({
            "ts": row["_ts"].isoformat(timespec="seconds"),
            "time": row["_ts"].strftime("%H:%M"),
            "open": round(o, 2),
            "high": round(h, 2),
            "low": round(lo, 2),
            "close": round(c, 2),
            "volume": round(v, 2),
        })
    return target, bars_out


def available_sessions(symbol: str, *, limit: int = 40,
                       bars_dir: Path | str | None = None) -> list[dict]:
    bdir = Path(bars_dir) if bars_dir else cfg.BARS_DIR
    p = bdir / f"{symbol}.parquet"
    if not p.exists():
        return []
    df = pd.read_parquet(p)
    if df.empty:
        return []
    df.columns = [str(c).lower() for c in df.columns]
    ts_col = "ts" if "ts" in df.columns else ("datetime" if "datetime" in df.columns else None)
    if ts_col is None:
        return []
    ts = pd.to_datetime(df[ts_col], errors="coerce")
    df = df.assign(_ts=ts, _date=ts.dt.strftime("%Y-%m-%d")).dropna(subset=["_ts"])
    hhmm = df["_ts"].dt.strftime("%H:%M")
    df = df[~(hhmm.isin(("06:10", "06:35")) & (df["volume"].fillna(0) <= 0))]
    grouped = df.groupby("_date").agg(
        bars=("close", "count"),
        first_close=("close", "first"),
        last_close=("close", "last"),
        volume=("volume", "sum"),
    )
    grouped = grouped[grouped["bars"] >= 8].sort_index(ascending=False).head(limit)
    out = []
    for d, r in grouped.iterrows():
        fc = float(r["first_close"] or 0)
        lc = float(r["last_close"] or 0)
        chg = round((lc / fc - 1.0) * 100.0, 2) if fc > 0 else 0.0
        out.append({
            "date": str(d),
            "bars": int(r["bars"]),
            "change_pct": chg,
            "volume": round(float(r["volume"] or 0), 0),
        })
    return out


def _pick_challenge_session(*, bars_dir: Path | str | None = None,
                            rng_seed: int | None = None) -> tuple[str, str]:
    bdir = Path(bars_dir) if bars_dir else cfg.BARS_DIR
    candidates: list[tuple[str, str, float]] = []
    for sym in cfg.product_universe(bdir)[:12]:
        for s in available_sessions(sym, limit=25, bars_dir=bdir):
            if s["bars"] >= 15 and abs(s["change_pct"]) >= 1.5:
                candidates.append((sym, s["date"], abs(s["change_pct"])))
    if not candidates:
        for sym in cfg.product_universe(bdir):
            sess = available_sessions(sym, limit=5, bars_dir=bdir)
            if sess:
                return sym, sess[0]["date"]
        raise TimeMachineError("جلسهٔ تاریخی مناسبی برای چالش یافت نشد")
    rng = random.Random(rng_seed) if rng_seed is not None else random.SystemRandom()
    candidates.sort(key=lambda x: x[2], reverse=True)
    top = candidates[:min(30, len(candidates))]
    sym, d, _ = rng.choice(top)
    return sym, d


def _session_news(symbol: str, session_date: str, *,
                  db_path: Path | str | None = None) -> list[dict]:
    try:
        con = db_mod.connect(db_path) if db_path else db_mod.connect()
    except Exception:                                              # noqa: BLE001
        return []
    try:
        rows = con.execute(
            "SELECT nr.channel, nr.message_id, nr.posted_at, nr.text, ns.impact"
            " FROM news_raw nr"
            " LEFT JOIN news_symbols ns ON ns.channel = nr.channel AND ns.message_id = nr.message_id"
            " WHERE substr(COALESCE(nr.posted_at, ''), 1, 10) = ?"
            "   AND (ns.symbol = ? OR nr.text LIKE ?)"
            " ORDER BY nr.posted_at ASC LIMIT 40",
            (session_date, symbol, f"%{symbol}%"),
        ).fetchall()
        return [
            {
                "channel": r["channel"],
                "message_id": r["message_id"],
                "posted_at": r["posted_at"],
                "text": str(r["text"] or "")[:280],
                "impact": r["impact"] or "neutral",
            }
            for r in rows
        ]
    except Exception:                                              # noqa: BLE001
        return []
    finally:
        con.close()


def _session_orderbook(symbol: str, session_date: str, *,
                       db_path: Path | str | None = None) -> list[dict]:
    try:
        con = db_mod.connect(db_path) if db_path else db_mod.connect()
    except Exception:                                              # noqa: BLE001
        return []
    try:
        return orderbook_recorder.snapshots_for(con, symbol, session_date=session_date, limit=200)
    except Exception:                                              # noqa: BLE001
        return []
    finally:
        con.close()


def _visible_view(sess: dict, *, bars_dir: Path | str | None = None,
                  db_path: Path | str | None = None) -> dict:
    sym = sess["real_symbol"]
    sdate = sess["real_date"]
    _, all_bars = _load_5m_day(sym, sdate, bars_dir=bars_dir)
    cursor = max(1, min(len(all_bars), int(sess.get("cursor") or 1)))
    revealed_bars = all_bars[:cursor]
    cur_ts = revealed_bars[-1]["ts"]
    cur_bar = revealed_bars[-1]

    all_news = _session_news(sym, sdate, db_path=db_path)
    visible_news = []
    for n in all_news:
        pt = str(n.get("posted_at") or "")
        if not pt or pt <= cur_ts:
            txt = n["text"]
            if sess.get("challenge") and not sess.get("revealed"):
                txt = txt.replace(sym, "نماد-چالش")
            visible_news.append({**n, "text": txt})

    ob_snaps = _session_orderbook(sym, sdate, db_path=db_path)
    visible_ob = [s for s in ob_snaps if str(s.get("collected_at") or "") <= cur_ts]
    latest_ob = visible_ob[-1] if visible_ob else None

    # Compute running unrealized / realized P&L in paper flight simulator
    cash = float(sess.get("cash") or 100_000_000.0)
    start_cash = float(sess.get("start_cash") or 100_000_000.0)
    qty = int(sess.get("qty") or 0)
    px = float(cur_bar["close"])
    equity = cash + qty * px
    ret_pct = round((equity / start_cash - 1.0) * 100.0, 2) if start_cash > 0 else 0.0
    bh_pct = round((px / float(all_bars[0]["close"]) - 1.0) * 100.0, 2) if all_bars[0]["close"] > 0 else 0.0

    is_blind = bool(sess.get("challenge") and not sess.get("revealed"))
    out = {
        "id": sess["id"],
        "challenge": bool(sess.get("challenge")),
        "revealed": bool(sess.get("revealed")),
        "display_symbol": sess["mask_label"] if is_blind else sym,
        "display_date": "تاریخ پنهان (حالت چالش)" if is_blind else sdate,
        "cursor": cursor,
        "total_bars": len(all_bars),
        "finished": cursor >= len(all_bars),
        "bars": revealed_bars,
        "current_bar": cur_bar,
        "news": visible_news,
        "orderbook_latest": latest_ob,
        "orderbook_count": len(visible_ob),
        "trades": sess.get("trades") or [],
        "paper": {
            "cash": round(cash, 0),
            "qty": qty,
            "avg_cost": round(float(sess.get("avg_cost") or 0.0), 2),
            "equity": round(equity, 0),
            "return_pct": ret_pct,
            "buy_and_hold_pct": bh_pct,
            "alpha_vs_bh_pct": round(ret_pct - bh_pct, 2),
        },
        "note": "شبیه ساز کاغذی آموزشی است و هیچ سفارش واقعی ثبت نمی شود.",
    }
    if sess.get("revealed"):
        out["scorecard"] = _scorecard(sess, all_bars)
    return out


def _scorecard(sess: dict, all_bars: list[dict]) -> dict:
    start_cash = float(sess.get("start_cash") or 100_000_000.0)
    last_px = float(all_bars[-1]["close"])
    first_px = float(all_bars[0]["close"])
    equity = float(sess.get("cash") or 0) + int(sess.get("qty") or 0) * last_px
    ret_pct = round((equity / start_cash - 1.0) * 100.0, 2) if start_cash > 0 else 0.0
    bh_pct = round((last_px / first_px - 1.0) * 100.0, 2) if first_px > 0 else 0.0
    trades = sess.get("trades") or []
    hi = max(b["high"] for b in all_bars)
    lo = min(b["low"] for b in all_bars)
    return {
        "real_symbol": sess["real_symbol"],
        "real_date": sess["real_date"],
        "return_pct": ret_pct,
        "buy_and_hold_pct": bh_pct,
        "excess_vs_bh_pct": round(ret_pct - bh_pct, 2),
        "trade_count": len(trades),
        "session_high": hi,
        "session_low": lo,
        "summary": (
            f"در جلسه {sess['real_date']} روی نماد {sess['real_symbol']}، "
            f"بازده تمرین شما {ret_pct:+.2f}% در برابر نگهداری ساده {bh_pct:+.2f}% بود."
        ),
    }


def start_session(
    uid: str,
    *,
    symbol: str | None = None,
    session_date: str | None = None,
    challenge: bool = False,
    bars_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
    rng_seed: int | None = None,
) -> dict:
    if challenge:
        sym, sdate = _pick_challenge_session(bars_dir=bars_dir, rng_seed=rng_seed)
        mask = f"چالش #{uuid.uuid4().hex[:4].upper()}"
    else:
        sym = str(symbol or "فولاد").strip()
        sdate, _ = _load_5m_day(sym, session_date, bars_dir=bars_dir)
        mask = sym

    sess = {
        "id": uuid.uuid4().hex[:10],
        "real_symbol": sym,
        "real_date": sdate,
        "mask_label": mask,
        "challenge": bool(challenge),
        "revealed": not bool(challenge),
        "cursor": 2,
        "start_cash": 100_000_000.0,
        "cash": 100_000_000.0,
        "qty": 0,
        "avg_cost": 0.0,
        "trades": [],
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    data["sessions"].append(sess)
    _save_sessions(uid, data, state_path=state_path, users_db_path=users_db_path)
    return _visible_view(sess, bars_dir=bars_dir, db_path=db_path)


def _find_session(data: dict, session_id: str) -> dict:
    for s in data.get("sessions") or []:
        if s.get("id") == session_id:
            return s
    raise TimeMachineError("جلسه بازپخش یافت نشد")


def step_session(
    uid: str,
    session_id: str,
    *,
    steps: int = 1,
    bars_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
) -> dict:
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    sess = _find_session(data, session_id)
    _, all_bars = _load_5m_day(sess["real_symbol"], sess["real_date"], bars_dir=bars_dir)
    cur = int(sess.get("cursor") or 1) + max(1, min(60, int(steps)))
    sess["cursor"] = min(len(all_bars), cur)
    _save_sessions(uid, data, state_path=state_path, users_db_path=users_db_path)
    return _visible_view(sess, bars_dir=bars_dir, db_path=db_path)


def trade_in_session(
    uid: str,
    session_id: str,
    *,
    side: str,
    fraction: float = 1.0,
    bars_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
) -> dict:
    side_clean = str(side or "").strip().lower()
    if side_clean not in ("buy", "sell"):
        raise TimeMachineError("نوع اقدام باید buy یا sell باشد")
    frac = max(0.1, min(1.0, float(fraction)))
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    sess = _find_session(data, session_id)
    _, all_bars = _load_5m_day(sess["real_symbol"], sess["real_date"], bars_dir=bars_dir)
    cursor = max(1, min(len(all_bars), int(sess.get("cursor") or 1)))
    bar = all_bars[cursor - 1]
    px = float(bar["close"])
    fee = _fee_side(sess["real_symbol"])

    cash = float(sess.get("cash") or 0.0)
    qty = int(sess.get("qty") or 0)
    avg_cost = float(sess.get("avg_cost") or 0.0)

    if side_clean == "buy":
        budget = cash * frac
        buy_qty = int(budget // (px * (1.0 + fee)))
        if buy_qty <= 0:
            raise TimeMachineError("نقدینگی کاغذی برای خرید این تعداد کافی نیست")
        gross = buy_qty * px
        cost = gross * fee
        new_qty = qty + buy_qty
        sess["avg_cost"] = ((qty * avg_cost) + gross + cost) / new_qty if new_qty > 0 else 0.0
        sess["qty"] = new_qty
        sess["cash"] = cash - gross - cost
        action_fa = "خرید کاغذی"
        t_qty = buy_qty
    else:
        if qty <= 0:
            raise TimeMachineError("سهام کاغذی برای فروش در این جلسه ندارید")
        sell_qty = max(1, round(qty * frac))
        sell_qty = min(qty, sell_qty)
        gross = sell_qty * px
        cost = gross * fee
        sess["qty"] = qty - sell_qty
        sess["cash"] = cash + gross - cost
        if sess["qty"] == 0:
            sess["avg_cost"] = 0.0
        action_fa = "فروش کاغذی"
        t_qty = sell_qty

    sess.setdefault("trades", []).append({
        "bar_index": cursor,
        "time": bar["time"],
        "side": side_clean,
        "action_fa": action_fa,
        "qty": t_qty,
        "price": px,
        "fee": round(cost, 0),
    })
    _save_sessions(uid, data, state_path=state_path, users_db_path=users_db_path)
    return _visible_view(sess, bars_dir=bars_dir, db_path=db_path)


def reveal_session(
    uid: str,
    session_id: str,
    *,
    bars_dir: Path | str | None = None,
    db_path: Path | str | None = None,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
) -> dict:
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    sess = _find_session(data, session_id)
    _, all_bars = _load_5m_day(sess["real_symbol"], sess["real_date"], bars_dir=bars_dir)
    sess["cursor"] = len(all_bars)
    sess["revealed"] = True
    _save_sessions(uid, data, state_path=state_path, users_db_path=users_db_path)
    return _visible_view(sess, bars_dir=bars_dir, db_path=db_path)


def list_user_sessions(
    uid: str,
    *,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
) -> list[dict]:
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    out = []
    for s in reversed(data.get("sessions") or []):
        out.append({
            "id": s.get("id"),
            "display_symbol": s.get("real_symbol") if s.get("revealed") else s.get("mask_label"),
            "display_date": s.get("real_date") if s.get("revealed") else "تاریخ پنهان",
            "challenge": bool(s.get("challenge")),
            "revealed": bool(s.get("revealed")),
            "cursor": int(s.get("cursor") or 1),
            "trades_count": len(s.get("trades") or []),
            "created_at": s.get("created_at"),
        })
    return out


def delete_session(
    uid: str,
    session_id: str,
    *,
    state_path: Path | str | None = None,
    users_db_path: Path | str | None = None,
) -> bool:
    data = _load_sessions(uid, state_path=state_path, users_db_path=users_db_path)
    before = len(data.get("sessions") or [])
    data["sessions"] = [s for s in (data.get("sessions") or []) if s.get("id") != session_id]
    if len(data["sessions"]) == before:
        raise TimeMachineError("جلسه بازپخش یافت نشد")
    _save_sessions(uid, data, state_path=state_path, users_db_path=users_db_path)
    return True
