"""Scenario forecast for one symbol, driven by the local LLM.

The user explicitly chose a model-driven forecast (not a fixed rule engine).
To keep the output usable and honest:
  * the model returns JSON only, with impacts bounded server-side
    (±15% per scenario, ±8% base drift, ±25% weighted total);
  * probabilities come from the user's sliders (0..100), never from the model;
  * the uncertainty band width comes from the symbol's own historical
    volatility, not from the model's imagination;
  * nothing is written to the database and there is no order path.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from datetime import date, timedelta
from statistics import stdev
from typing import Any

import requests

from live import calendar_ir, features, profiles
from live.config import UNIVERSE

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
OLLAMA_KEEP_ALIVE = os.environ.get("TSE_OLLAMA_KEEP_ALIVE", "30m")
OLLAMA_NUM_CTX = int(os.environ.get("TSE_OLLAMA_NUM_CTX", "8192"))
REQUEST_TIMEOUT_S = float(os.environ.get("TSE_FORECAST_TIMEOUT_S", "300"))

HORIZONS = (5, 10, 20)
DEFAULT_SCENARIOS = (
    {"id": "war", "label": "احتمال جنگ ایران و آمریکا در هفته آینده", "probability": 20},
    {"id": "usd", "label": "گرون شدن دلار", "probability": 50},
    {"id": "sanctions", "label": "تشدید تحریم ها", "probability": 40},
)
MAX_SCENARIOS = 8
MAX_IMPACT_PCT = 15.0
MAX_DRIFT_PCT = 8.0
MAX_EXPECTED_PCT = 25.0
HISTORY_POINTS = 60
BAND_Z = 1.28          # 80% band around the model's central path
NOTICE = (
    "این خروجی شبیه سازی بر اساس فرض های خودت است؛ پیش بینی قطعی یا توصیه "
    "خرید و فروش نیست."
)
SYS_PROMPT = """تو تحلیلگر سناریوی محتاط بورس تهران هستی.
ورودی: نماد، صنعت، قیمت آخر، بازده و نوسان اخیر، افق (تعداد جلسه) و سناریوهایی با
احتمال ۰ تا ۱۰۰ درصد.
خروجی: فقط یک شیء JSON معتبر، بدون هیچ متن اضافه.

قواعد:
- impact_pct برای هر سناریو بین -۱۵ تا +۱۵: اگر همان سناریو رخ دهد، قیمت این نماد
  در کل افق چند درصد تغییر می کند (اثر خالص، بدون ضرب در احتمال).
- اثر را بر اساس منطق اقتصادی همین صنعت و شرکت بده (هزینه مواد اولیه، صادرات،
  نرخ ارز، تقاضا، ریسک سیاسی). دلیل هر سناریو حداکثر ۱۵ کلمه و مستقیماً مرتبط با
  سود یا هزینه همین نماد باشد.
- base_drift_pct بین -۸ تا +۸ برای روند پایه بدون سناریوها.
- احتمال ها را تغییر نده.
- هیچ توصیه خرید یا فروش نده و از «قطعا» و «حتما» استفاده نکن.
- narrative دو تا چهار جمله فارسی ساده درباره نتیجه ترکیب این سناریوها.
- invalidation یک جمله درباره اینکه چه چیزی این تحلیل را باطل می کند.
- confidence یکی از low، medium، high.

ساختار:
{"base_drift_pct": 0,
 "scenarios": [{"id": "شناسه", "impact_pct": 0, "why": "دلیل کوتاه"}],
 "narrative": "متن فارسی",
 "invalidation": "متن فارسی",
 "confidence": "low"}
"""

_LLM_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
JOB_TTL_S = 1800.0


def default_scenarios() -> list[dict[str, Any]]:
    return [dict(s, custom=False) for s in DEFAULT_SCENARIOS]


def request_key(req: dict[str, Any]) -> str:
    """Stable key for a scenario request, shared with the Kaggle GPU batch."""
    import hashlib

    canonical = json.dumps({
        "symbol": req["symbol"],
        "horizon": req["horizon"],
        "scenarios": [
            {"id": s["id"], "label": s["label"], "probability": s["probability"]}
            for s in req["scenarios"]
        ],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _kaggle_cached(req: dict[str, Any], ctx: dict[str, Any]) -> tuple[str, str] | None:
    """Return (raw_model_json, provenance) from a matching Kaggle GPU result.

    The cache is rejected when the underlying price/date moved, so an old
    model output can never be presented as a forecast on fresh prices.
    """
    from live import db

    try:
        with db.connect() as con:
            row = con.execute(
                "SELECT raw, model, as_of, last_price FROM kaggle_forecast"
                " WHERE key = ?", (request_key(req),)
            ).fetchone()
    except Exception:                                              # noqa: BLE001
        return None
    if row is None:
        return None
    raw, model, as_of, price = row[0], row[1], row[2], row[3]
    if str(as_of) != str(ctx["as_of"]) or price is None or abs(float(price) - float(ctx["last_price"])) > 0.01:
        return None
    raw = str(raw or "").strip()
    if not raw:
        return None
    return raw, "kaggle/" + str(model)


def kaggle_default_model(symbol: str, ctx: dict[str, Any] | None = None) -> str | None:
    """Provenance label when a fresh Kaggle GPU result exists for default sliders."""
    try:
        req = validate_request({
            "symbol": symbol, "horizon": 20, "scenarios": default_scenarios(),
        })
        hit = _kaggle_cached(req, ctx or symbol_context(symbol))
        return hit[1] if hit else None
    except Exception:                                              # noqa: BLE001
        return None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _num(value, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name}: must be a number")
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: must be a number") from None
    if not math.isfinite(n) or n < lo or n > hi:
        raise ValueError(f"{name}: out of range")
    return n


def validate_request(payload: dict | None) -> dict[str, Any]:
    """Validate one forecast request; reject rather than guess."""
    body = payload if isinstance(payload, dict) else {}
    symbol = str(body.get("symbol") or "").strip()
    if symbol not in UNIVERSE:
        raise ValueError("symbol: unknown symbol")
    try:
        horizon = int(body.get("horizon", 20))
    except (TypeError, ValueError):
        raise ValueError("horizon: must be 5, 10 or 20") from None
    if horizon not in HORIZONS:
        raise ValueError("horizon: must be 5, 10 or 20")
    raw = body.get("scenarios")
    if not isinstance(raw, list) or not raw:
        raise ValueError("scenarios: at least one scenario is required")
    if len(raw) > MAX_SCENARIOS:
        raise ValueError(f"scenarios: at most {MAX_SCENARIOS}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError("scenarios: each item must be an object")
        label = str(item.get("label") or "").strip()
        if not label:
            raise ValueError("scenarios: label is required")
        if len(label) > 160:
            raise ValueError("scenarios: label is too long")
        sid = str(item.get("id") or f"s{i + 1}").strip()[:40] or f"s{i + 1}"
        base = sid
        n = 2
        while sid in seen:
            sid = f"{base}_{n}"
            n += 1
        seen.add(sid)
        prob = _num(item.get("probability", 0), "probability", 0.0, 100.0)
        out.append({
            "id": sid,
            "label": label,
            "probability": round(prob, 1),
            "custom": bool(item.get("custom", False)),
        })
    return {"symbol": symbol, "horizon": horizon, "scenarios": out}


def _latest_quote(symbol: str) -> tuple[str, float] | None:
    """Newest stored quote so the chart does not end a week before the tape."""
    from live import db

    try:
        with db.connect() as con:
            row = con.execute(
                "SELECT q.d_even, q.last, q.close FROM instruments i"
                " JOIN quotes q ON q.ins_code = i.ins_code"
                " WHERE i.symbol = ?"
                " ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1", (symbol,)
            ).fetchone()
    except Exception:                                              # noqa: BLE001
        return None
    if not row or not row["d_even"]:
        return None
    price = row["last"] if row["last"] is not None else row["close"]
    if price is None:
        return None
    stamp = str(int(row["d_even"]))
    if len(stamp) != 8:
        return None
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}", float(price)


def symbol_context(symbol: str) -> dict[str, Any]:
    """Price history and simple statistics used by the prompt and the chart."""
    if symbol not in UNIVERSE:
        raise ValueError("symbol: unknown symbol")
    try:
        frames = features._daily_history([symbol])
    except Exception as exc:                                      # noqa: BLE001
        raise ValueError("داده تاریخچه ای برای این نماد در دسترس نیست") from exc
    df = frames.get(symbol)
    if df is None or getattr(df, "empty", True) or "close" not in df:
        raise ValueError("داده تاریخچه ای کافی برای این نماد ثبت نشده است")
    closes = df["close"].dropna()
    if len(closes) < 6:
        raise ValueError("داده تاریخچه ای کافی برای این نماد ثبت نشده است")
    series = [(str(idx)[:10], float(v)) for idx, v in closes.items()]
    quote = _latest_quote(symbol)
    if quote and quote[1] > 0:
        q_date, q_price = quote
        if q_date > series[-1][0]:
            series.append((q_date, q_price))
        elif q_date == series[-1][0]:
            series[-1] = (q_date, q_price)
    history = [{"date": d, "close": round(v, 2)}
               for d, v in series[-HISTORY_POINTS:]]
    values = [v for _, v in series]
    rets = [values[i] / values[i - 1] - 1 for i in range(1, len(values))
            if values[i - 1]]
    tail20 = rets[-20:]
    vol20 = stdev(tail20) if len(tail20) >= 5 else 0.02
    if not math.isfinite(vol20) or vol20 <= 0:
        vol20 = 0.02
    last = float(values[-1])
    p = profiles.get(symbol)
    ret_5 = (last / values[-6] - 1) if len(values) >= 6 and values[-6] else None
    ret_20 = (last / values[-21] - 1) if len(values) >= 21 and values[-21] else None
    sma20 = (sum(values[-20:]) / 20.0) if len(values) >= 20 else None
    return {
        "symbol": symbol,
        "name": str(p.get("name") or symbol),
        "sector": str(p.get("sector") or "").strip() or None,
        "as_of": history[-1]["date"],
        "last_price": round(last, 2),
        "history": history,
        "stats": {
            "ret_5_pct": round(ret_5 * 100, 2) if ret_5 is not None else None,
            "ret_20_pct": round(ret_20 * 100, 2) if ret_20 is not None else None,
            "vol20_daily_pct": round(vol20 * 100, 2),
            "dist_sma20_pct": (round((last / sma20 - 1) * 100, 2)
                               if sma20 else None),
        },
        "_vol20": vol20,
    }


def build_messages(ctx: dict[str, Any], req: dict[str, Any]) -> list[dict[str, str]]:
    user_payload = {
        "symbol": ctx["symbol"],
        "name": ctx["name"],
        "sector": ctx["sector"],
        "as_of": ctx["as_of"],
        "last_price": ctx["last_price"],
        "horizon_sessions": req["horizon"],
        "recent": ctx["stats"],
        "scenarios": [
            {"id": s["id"], "label": s["label"], "probability_pct": s["probability"]}
            for s in req["scenarios"]
        ],
    }
    return [
        {"role": "system", "content": SYS_PROMPT},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


def _extract_json(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("مدل خروجی JSON معتبر برنگرداند") from None
        try:
            data = json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            raise ValueError("مدل خروجی JSON معتبر برنگرداند") from None
    if not isinstance(data, dict):
        raise ValueError("مدل خروجی JSON معتبر برنگرداند")
    return data


def _future_sessions(last_date: str, n: int) -> list[str]:
    try:
        d = date.fromisoformat(str(last_date)[:10])
    except ValueError:
        d = date.today()
    out: list[str] = []
    try:
        cal = calendar_ir.get_calendar()
        cur = d
        for _ in range(n):
            nxt = cal.next_session(cur)
            if nxt is None:
                break
            out.append(nxt.isoformat())
            cur = nxt
    except Exception:                                              # noqa: BLE001
        out = []
    while len(out) < n:
        d = d + timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return out[:n]


def parse_model_output(raw: str, ctx: dict[str, Any], req: dict[str, Any]) -> dict[str, Any]:
    """Clamp every number before it reaches the chart."""
    data = _extract_json(raw)
    try:
        base_drift = _clamp(float(data.get("base_drift_pct") or 0.0),
                            -MAX_DRIFT_PCT, MAX_DRIFT_PCT)
    except (TypeError, ValueError):
        base_drift = 0.0
    if not math.isfinite(base_drift):
        base_drift = 0.0

    model_rows = data.get("scenarios")
    if not isinstance(model_rows, list):
        model_rows = []
    by_id = {str(r.get("id")): r for r in model_rows if isinstance(r, dict)}

    scenarios: list[dict[str, Any]] = []
    weighted_total = base_drift
    for idx, s in enumerate(req["scenarios"]):
        row = by_id.get(s["id"]) or (model_rows[idx] if idx < len(model_rows)
                                     and isinstance(model_rows[idx], dict) else {})
        try:
            impact = float(row.get("impact_pct") or 0.0)
        except (TypeError, ValueError):
            impact = 0.0
        if not math.isfinite(impact):
            impact = 0.0
        impact = round(_clamp(impact, -MAX_IMPACT_PCT, MAX_IMPACT_PCT), 2)
        weighted = round(s["probability"] / 100.0 * impact, 2)
        weighted_total += weighted
        why = str(row.get("why") or "").strip()[:240]
        scenarios.append({
            "id": s["id"],
            "label": s["label"],
            "probability": s["probability"],
            "custom": bool(s.get("custom")),
            "impact_pct": impact,
            "weighted_pct": weighted,
            "direction": ("up" if impact > 0.5 else
                          "down" if impact < -0.5 else "neutral"),
            "why": why or "مدل برای این سناریو توضیحی نداد.",
        })

    expected = round(_clamp(weighted_total, -MAX_EXPECTED_PCT, MAX_EXPECTED_PCT), 2)
    last = float(ctx["last_price"])
    vol = float(ctx.get("_vol20") or 0.02)
    horizon = int(req["horizon"])
    dates = _future_sessions(ctx["as_of"], horizon)
    projection = []
    for t in range(1, horizon + 1):
        pct_t = expected * t / horizon
        price_t = last * (1.0 + pct_t / 100.0)
        band_pct = BAND_Z * vol * math.sqrt(t) * 100.0
        projection.append({
            "session": t,
            "date": dates[t - 1] if t - 1 < len(dates) else None,
            "expected_pct": round(pct_t, 2),
            "expected": round(price_t, 2),
            "low": round(price_t * (1.0 - band_pct / 100.0), 2),
            "high": round(price_t * (1.0 + band_pct / 100.0), 2),
        })

    narrative = str(data.get("narrative") or "").strip()[:1600]
    invalidation = str(data.get("invalidation") or "").strip()[:400]
    confidence = str(data.get("confidence") or "low").strip().lower()
    if confidence not in ("low", "medium", "high"):
        confidence = "low"
    return {
        "ok": True,
        "symbol": ctx["symbol"],
        "name": ctx["name"],
        "sector": ctx["sector"],
        "horizon": horizon,
        "as_of": ctx["as_of"],
        "last_price": ctx["last_price"],
        "history": ctx["history"],
        "projection": projection,
        "base_drift_pct": round(base_drift, 2),
        "expected_pct": expected,
        "scenarios": scenarios,
        "narrative": narrative or "مدل روایتی برای این ترکیب سناریوها تولید نکرد.",
        "invalidation": invalidation,
        "confidence": confidence,
        "model": OLLAMA_MODEL,
        "notice": NOTICE,
    }


def call_ollama(messages: list[dict[str, str]]) -> str:
    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "format": "json",
        "think": False,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "options": {"temperature": 0, "num_ctx": OLLAMA_NUM_CTX, "num_predict": 600},
        "messages": messages,
    }
    with _LLM_LOCK:
        try:
            r = requests.post(f"{OLLAMA_URL}/api/chat", json=payload,
                              timeout=REQUEST_TIMEOUT_S)
        except requests.Timeout as exc:
            raise RuntimeError("مدل زبانی در زمان مجاز پاسخ نداد") from exc
        except requests.RequestException as exc:
            raise RuntimeError("ارتباط با مدل زبانی برقرار نشد") from exc
    if not r.ok:
        raise RuntimeError(f"مدل زبانی خطا داد ({r.status_code})")
    try:
        content = (r.json().get("message") or {}).get("content") or ""
    except ValueError as exc:
        raise RuntimeError("پاسخ مدل زبانی خوانده نشد") from exc
    if not str(content).strip():
        raise RuntimeError("مدل زبانی پاسخ خالی داد")
    return str(content)


def run_forecast(payload: dict | None) -> dict[str, Any]:
    req = validate_request(payload)
    ctx = symbol_context(req["symbol"])
    cached = _kaggle_cached(req, ctx)
    if cached is not None:
        raw, model_label = cached
        source = "kaggle"
    else:
        raw = call_ollama(build_messages(ctx, req))
        model_label = OLLAMA_MODEL
        source = "local"
    out = parse_model_output(raw, ctx, req)
    out.pop("_vol20", None)
    out["model"] = model_label
    out["source"] = source
    return out


def _cleanup_jobs(now: float | None = None) -> None:
    now = now if now is not None else time.time()
    with _JOBS_LOCK:
        for jid in [k for k, v in _JOBS.items() if now - v["created"] > JOB_TTL_S]:
            _JOBS.pop(jid, None)


def _run_job(job_id: str, payload: dict[str, Any]) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job["status"] = "running"
    try:
        result = run_forecast(payload)
    except Exception as exc:                                      # noqa: BLE001
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job.update(status="error", error=str(exc) or "تحلیل انجام نشد",
                           finished=time.time())
        return
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(status="done", result=result, finished=time.time())


def start_job(payload: dict | None) -> str:
    req = validate_request(payload)
    _cleanup_jobs()
    job_id = uuid.uuid4().hex[:16]
    with _JOBS_LOCK:
        active = [k for k, v in _JOBS.items()
                  if v["status"] in ("queued", "running")]
        if active:
            raise ValueError("یک تحلیل در حال اجراست؛ تا تمام شدن آن صبر کن")
        _JOBS[job_id] = {"status": "queued", "created": time.time(),
                         "finished": None, "result": None, "error": None}
    t = threading.Thread(target=_run_job, args=(job_id, req), daemon=True,
                         name=f"forecast-{job_id[:6]}")
    t.start()
    return job_id


def job_status(job_id: str) -> dict[str, Any] | None:
    _cleanup_jobs()
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return None
        return {
            "ok": True,
            "job_id": job_id,
            "status": job["status"],
            "result": job["result"],
            "error": job["error"],
        }
