"""Bale Messenger bot integration (Polling mode, zero domain/HTTPS needed).

Users click «اتصال به بله» in the «خبرم کن» tab to generate a one-time
10-minute `/start <code>` link (`https://ble.ir/<bot>?start=<code>`). The
background daemon polls `getUpdates` from `tapi.bale.ai`, binds the resulting
`chat_id` to the user (`local` in `runtime_config/bale_bot.json`, or per-user
isolated `user_blobs` in `users.db` when `TSE_MULTI_USER=1`), and dispatches
studio alerts, simple price alerts, and high-confidence watchlist news impacts.

When `BALE_BOT_TOKEN` is unset, the module stays dormant and reports an honest
`configured=False` status to the UI without errors or background traffic.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

from live import user_store
from live.config import ROOT

STATE_PATH = Path(os.environ.get(
    "TSE_BALE_STATE_PATH", ROOT / "runtime_config" / "bale_bot.json"))
API_BASE = os.environ.get("BALE_API_BASE", "https://tapi.bale.ai").rstrip("/")
POLL_S = max(2.0, float(os.environ.get("BALE_POLL_S", "5")))
EVAL_S = max(15.0, float(os.environ.get("BALE_EVAL_S", "120")))
LINK_TTL_S = 600
MAX_SENT_NEWS = 200

DEFAULT_PREFS = {
    "studio_alerts": True,
    "simple_alerts": True,
    "watchlist_news": True,
}

DEFAULT_USER_STATE = {
    "chat_id": None,
    "bale_username": "",
    "first_name": "",
    "connected_at": "",
    "prefs": dict(DEFAULT_PREFS),
    "sent_news_keys": [],
}

DEFAULT_STATE = {
    "update_offset": 0,
    "last_poll_at": "",
    "last_eval_at": "",
    "last_error": "",
    "pending_links": {},
    "local_user": dict(DEFAULT_USER_STATE),
}

_lock = threading.RLock()
_eval_lock = threading.Lock()
_thread: threading.Thread | None = None


def bot_token() -> str:
    return os.environ.get("BALE_BOT_TOKEN", "").strip()


def bot_username() -> str:
    return os.environ.get("BALE_BOT_USERNAME", "").strip().lstrip("@")


def is_configured() -> bool:
    return bool(bot_token())


def _state_path(override: Path | str | None = None) -> Path:
    return Path(override) if override else STATE_PATH


def _clean_user_state(raw: Any) -> dict:
    src = raw if isinstance(raw, dict) else {}
    out = {
        "chat_id": src.get("chat_id") if src.get("chat_id") not in ("", None) else None,
        "bale_username": str(src.get("bale_username") or ""),
        "first_name": str(src.get("first_name") or ""),
        "connected_at": str(src.get("connected_at") or ""),
        "prefs": {
            k: bool((src.get("prefs") or {}).get(k, DEFAULT_PREFS[k]))
            for k in DEFAULT_PREFS
        },
        "sent_news_keys": [
            str(x) for x in (src.get("sent_news_keys") or [])[-MAX_SENT_NEWS:]
        ],
    }
    return out


def load_state(path: Path | str | None = None) -> dict:
    p = _state_path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, ValueError):
        raw = {}
    now = time.time()
    pending = {}
    for code, entry in (raw.get("pending_links") or {}).items():
        if not isinstance(entry, dict):
            continue
        exp = float(entry.get("expires_at") or 0)
        uid = str(entry.get("user_id") or "")
        if uid and exp > now:
            pending[str(code)] = {"user_id": uid, "expires_at": exp}
    try:
        offset = int(raw.get("update_offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    return {
        "update_offset": offset,
        "last_poll_at": str(raw.get("last_poll_at") or ""),
        "last_eval_at": str(raw.get("last_eval_at") or ""),
        "last_error": str(raw.get("last_error") or ""),
        "pending_links": pending,
        "local_user": _clean_user_state(raw.get("local_user")),
    }


def save_state(state: dict, path: Path | str | None = None) -> None:
    p = _state_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(p)


def load_user_state(uid: str, *, state_path: Path | str | None = None,
                    users_db_path: Path | str | None = None) -> dict:
    if uid == "local":
        with _lock:
            return load_state(state_path)["local_user"]
    blob = user_store.load_blob(uid, "bale", DEFAULT_USER_STATE,
                                path=users_db_path)
    return _clean_user_state(blob)


def save_user_state(uid: str, user_state: dict, *,
                    state_path: Path | str | None = None,
                    users_db_path: Path | str | None = None) -> dict:
    clean = _clean_user_state(user_state)
    if uid == "local":
        with _lock:
            st = load_state(state_path)
            st["local_user"] = clean
            save_state(st, state_path)
        return clean
    user_store.save_blob(uid, "bale", clean, path=users_db_path)
    return clean


def all_connected_users(*, state_path: Path | str | None = None,
                        users_db_path: Path | str | None = None) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    local_st = load_user_state("local", state_path=state_path)
    if local_st.get("chat_id") is not None:
        out.append(("local", local_st))
    for u in user_store.list_users(path=users_db_path):
        uid = u["id"]
        ust = load_user_state(uid, users_db_path=users_db_path)
        if ust.get("chat_id") is not None:
            out.append((uid, ust))
    return out


def _deep_link(code: str) -> str:
    uname = bot_username()
    if uname and code:
        return f"https://ble.ir/{uname}?start={code}"
    return ""


def create_link(uid: str, *, state_path: Path | str | None = None) -> dict:
    code = secrets.token_urlsafe(12)
    now = time.time()
    expires_at = now + LINK_TTL_S
    with _lock:
        st = load_state(state_path)
        # Keep only one active pending code per user to avoid clutter.
        pending = {
            k: v for k, v in st["pending_links"].items()
            if v.get("user_id") != uid and float(v.get("expires_at") or 0) > now
        }
        pending[code] = {"user_id": uid, "expires_at": expires_at}
        # Cap table size defensively.
        if len(pending) > 200:
            items = sorted(pending.items(),
                           key=lambda kv: kv[1].get("expires_at", 0))[-200:]
            pending = dict(items)
        st["pending_links"] = pending
        save_state(st, state_path)
    return {
        "ok": True,
        "configured": is_configured(),
        "bot_username": bot_username(),
        "code": code,
        "manual_command": f"/start {code}",
        "deep_link": _deep_link(code),
        "expires_in_s": LINK_TTL_S,
    }


def status(uid: str, *, state_path: Path | str | None = None,
           users_db_path: Path | str | None = None) -> dict:
    with _lock:
        st = load_state(state_path)
    ust = load_user_state(uid, state_path=state_path, users_db_path=users_db_path)
    now = time.time()
    pending_code = ""
    expires_in_s = 0
    for code, entry in st["pending_links"].items():
        if entry.get("user_id") == uid and float(entry.get("expires_at") or 0) > now:
            pending_code = code
            expires_in_s = max(1, int(float(entry["expires_at"]) - now))
            break
    return {
        "ok": True,
        "configured": is_configured(),
        "bot_username": bot_username(),
        "connected": ust.get("chat_id") is not None,
        "bale_username": ust.get("bale_username") or "",
        "first_name": ust.get("first_name") or "",
        "connected_at": ust.get("connected_at") or "",
        "prefs": ust.get("prefs") or dict(DEFAULT_PREFS),
        "pending_code": pending_code,
        "manual_command": f"/start {pending_code}" if pending_code else "",
        "deep_link": _deep_link(pending_code),
        "expires_in_s": expires_in_s,
        "last_poll_at": st.get("last_poll_at") or "",
        "last_eval_at": st.get("last_eval_at") or "",
        "last_error": st.get("last_error") or "",
    }


def set_prefs(uid: str, prefs: dict, *, state_path: Path | str | None = None,
              users_db_path: Path | str | None = None) -> dict:
    ust = load_user_state(uid, state_path=state_path, users_db_path=users_db_path)
    cur = dict(ust.get("prefs") or DEFAULT_PREFS)
    for k in DEFAULT_PREFS:
        if k in prefs:
            cur[k] = bool(prefs[k])
    ust["prefs"] = cur
    save_user_state(uid, ust, state_path=state_path, users_db_path=users_db_path)
    return status(uid, state_path=state_path, users_db_path=users_db_path)


def disconnect(uid: str, *, state_path: Path | str | None = None,
               users_db_path: Path | str | None = None) -> dict:
    ust = load_user_state(uid, state_path=state_path, users_db_path=users_db_path)
    ust["chat_id"] = None
    ust["bale_username"] = ""
    ust["first_name"] = ""
    ust["connected_at"] = ""
    save_user_state(uid, ust, state_path=state_path, users_db_path=users_db_path)
    return status(uid, state_path=state_path, users_db_path=users_db_path)


def _default_http(method: str, api_method: str, *, params: dict | None = None,
                  payload: dict | None = None, timeout: float = 20.0) -> dict:
    token = bot_token()
    if not token:
        raise RuntimeError("BALE_BOT_TOKEN is not configured")
    url = f"{API_BASE}/bot{token}/{api_method}"
    if method == "GET":
        r = requests.get(url, params=params, timeout=timeout)
    else:
        r = requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or not data.get("ok"):
        desc = (data.get("description") if isinstance(data, dict) else "") or "Bale API error"
        raise RuntimeError(str(desc))
    return data


HttpClient = Callable[..., dict]


def send_message(chat_id: int | str, text: str, *,
                 client: HttpClient | None = None) -> dict:
    fn = client or _default_http
    body = str(text or "").strip()[:3900]
    if not body:
        return {"ok": False, "error": "empty message"}
    return fn("POST", "sendMessage", payload={"chat_id": chat_id, "text": body},
              timeout=15.0)


def send_test(uid: str, *, client: HttpClient | None = None,
              state_path: Path | str | None = None,
              users_db_path: Path | str | None = None) -> dict:
    if client is None and not is_configured():
        return {"ok": False,
                "error": "توکن ربات بله (BALE_BOT_TOKEN) روی سرور تنظیم نشده است"}
    ust = load_user_state(uid, state_path=state_path, users_db_path=users_db_path)
    chat_id = ust.get("chat_id")
    if chat_id is None:
        return {"ok": False, "error": "اکانت بله هنوز متصل نشده است"}
    msg = ("✅ پیام آزمایشی از «همراه سرمایه»\n"
           "اتصال ربات بله برقرار است و هشدارهای فعال شما اینجا ارسال می شوند.")
    try:
        send_message(chat_id, msg, client=client)
    except Exception as exc:                                       # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True}


def _find_uid_by_chat_id(chat_id: int | str, *,
                         state_path: Path | str | None = None,
                         users_db_path: Path | str | None = None) -> str | None:
    for uid, ust in all_connected_users(state_path=state_path,
                                        users_db_path=users_db_path):
        if str(ust.get("chat_id")) == str(chat_id):
            return uid
    return None


def _handle_message(msg: dict, *, client: HttpClient | None = None,
                    state_path: Path | str | None = None,
                    users_db_path: Path | str | None = None) -> None:
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return
    text = str(msg.get("text") or "").strip()
    sender = msg.get("from") or {}
    bale_uname = str(sender.get("username") or chat.get("username") or "")
    first_name = str(sender.get("first_name") or chat.get("first_name") or "")

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ""
        if not code:
            try:
                send_message(
                    chat_id,
                    "سلام! برای اتصال این گفتگو به پنل «همراه سرمایه»:\n"
                    "۱. وارد تب «خبرم کن» در سایت شوید.\n"
                    "۲. دکمهٔ «اتصال به بله» را بزنید و روی لینک اختصاصی کلیک کنید "
                    "(یا دستور `/start <کد>` را بفرستید).",
                    client=client,
                )
            except Exception:                                      # noqa: BLE001
                pass
            return

        with _lock:
            st = load_state(state_path)
            entry = st["pending_links"].pop(code, None)
            if entry is not None:
                save_state(st, state_path)

        if not entry or float(entry.get("expires_at") or 0) <= time.time():
            try:
                send_message(
                    chat_id,
                    "این کد اتصال نامعتبر یا منقضی شده است. لطفاً در پنل دوباره «اتصال به بله» را بزنید.",
                    client=client,
                )
            except Exception:                                      # noqa: BLE001
                pass
            return

        uid = str(entry["user_id"])
        ust = load_user_state(uid, state_path=state_path,
                              users_db_path=users_db_path)
        ust["chat_id"] = chat_id
        ust["bale_username"] = bale_uname
        ust["first_name"] = first_name
        ust["connected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_user_state(uid, ust, state_path=state_path,
                        users_db_path=users_db_path)
        try:
            send_message(
                chat_id,
                "✅ اتصال با موفقیت برقرار شد!\n"
                "از این به بعد هشدارهای استودیو، هشدارهای قیمتی و اخبار اثرگذار واچ‌لیست شما اینجا ارسال می‌شوند.\n"
                "دستورها: /status · /stop",
                client=client,
            )
        except Exception:                                          # noqa: BLE001
            pass
        return

    if text in ("/stop", "/disconnect"):
        uid = _find_uid_by_chat_id(chat_id, state_path=state_path,
                                   users_db_path=users_db_path)
        if uid:
            disconnect(uid, state_path=state_path, users_db_path=users_db_path)
            reply = "اتصال شما قطع شد. هر زمان خواستید از تب «خبرم کن» دوباره وصل شوید."
        else:
            reply = "این گفتگو به هیچ حسابی متصل نیست."
        try:
            send_message(chat_id, reply, client=client)
        except Exception:                                          # noqa: BLE001
            pass
        return

    if text == "/status":
        uid = _find_uid_by_chat_id(chat_id, state_path=state_path,
                                   users_db_path=users_db_path)
        if not uid:
            reply = "این گفتگو هنوز به پنل متصل نشده است."
        else:
            ust = load_user_state(uid, state_path=state_path,
                                  users_db_path=users_db_path)
            p = ust["prefs"]
            reply = (
                "وضعیت اتصال: متصل ✅\n"
                f"• هشدارهای هوشمند استودیو: {'روشن' if p.get('studio_alerts') else 'خاموش'}\n"
                f"• هشدارهای قیمتی ساده: {'روشن' if p.get('simple_alerts') else 'خاموش'}\n"
                f"• اخبار اثرگذار واچ‌لیست: {'روشن' if p.get('watchlist_news') else 'خاموش'}"
            )
        try:
            send_message(chat_id, reply, client=client)
        except Exception:                                          # noqa: BLE001
            pass


def poll_once(*, client: HttpClient | None = None, timeout: int = 15,
              state_path: Path | str | None = None,
              users_db_path: Path | str | None = None) -> dict:
    if client is None and not is_configured():
        return {"ok": True, "skipped": True, "reason": "not configured", "updates": 0}
    with _lock:
        st = load_state(state_path)
        offset = int(st.get("update_offset") or 0)

    fn = client or _default_http
    try:
        resp = fn("GET", "getUpdates",
                  params={"offset": offset, "timeout": timeout},
                  timeout=float(timeout) + 5.0)
    except Exception as exc:                                       # noqa: BLE001
        with _lock:
            st = load_state(state_path)
            st["last_poll_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            st["last_error"] = f"{type(exc).__name__}: {exc}"
            save_state(st, state_path)
        return {"ok": False, "error": st["last_error"], "updates": 0}

    updates = resp.get("result") or []
    max_id = offset - 1
    processed = 0
    for upd in updates:
        if not isinstance(upd, dict):
            continue
        uid_val = upd.get("update_id")
        if isinstance(uid_val, int) and uid_val > max_id:
            max_id = uid_val
        msg = upd.get("message") or upd.get("edited_message")
        if isinstance(msg, dict):
            _handle_message(msg, client=client, state_path=state_path,
                            users_db_path=users_db_path)
            processed += 1

    with _lock:
        st = load_state(state_path)
        if max_id >= offset:
            st["update_offset"] = max_id + 1
        st["last_poll_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        st["last_error"] = ""
        save_state(st, state_path)
    return {"ok": True, "updates": processed, "offset": st["update_offset"]}


def _user_watchlist(uid: str, *, users_db_path: Path | str | None = None) -> list[str]:
    from live import api_features as AF
    if uid == "local":
        return AF._load_watchlist()
    blob = user_store.load_blob(uid, "watchlist", {"symbols": []}, path=users_db_path)
    allowed = set(AF._universe())
    return [s for s in (blob.get("symbols") or []) if s in allowed]


def _dispatch_user(uid: str, ust: dict, *, client: HttpClient | None = None,
                   state_path: Path | str | None = None,
                   users_db_path: Path | str | None = None,
                   db_path: Path | str | None = None) -> int:
    from live import alert_studio as studio
    from live import api_features as AF
    from live import db as db_mod
    from live import display_text
    from live import news_impact as NI

    chat_id = ust.get("chat_id")
    if chat_id is None:
        return 0
    prefs = ust.get("prefs") or DEFAULT_PREFS
    sent = 0

    # 1) Smart alert studio rules
    if prefs.get("studio_alerts", True):
        data = AF._studio_load(uid)
        mine = [r for r in studio.user_rules(data, uid) if r.get("enabled", True)]
        if mine:
            syms = sorted({c.get("symbol") for r in mine for c in
                           studio.rule_conditions(r)[1] if c.get("symbol")})
            snaps, _ = AF._call_studio_snapshots(syms, uid) if syms else ({}, [])
            data, fired = studio.evaluate_rules(
                data, snaps, user_id=uid, today_jalali=AF._today_jalali(),
                persist=True)
            if fired:
                AF._studio_save(uid, data)
                for n in fired:
                    text = f"🔔 {n.get('title', 'هشدار هوشمند')}\n{n.get('body', '')}".strip()
                    try:
                        send_message(chat_id, text, client=client)
                        sent += 1
                        time.sleep(0.05)
                    except Exception:                              # noqa: BLE001
                        break

    # 2) Simple price/drawdown/halt alerts
    if prefs.get("simple_alerts", True):
        fired_simple, _ = AF._evaluate_now(uid)
        if fired_simple:
            if uid == "local":
                log = AF._read_json(AF.ALERT_LOG_PATH, {"fired": {}, "history": []})
            else:
                log = user_store.load_blob(uid, "alert_log",
                                           {"fired": {}, "history": []},
                                           path=users_db_path)
            log.setdefault("fired", {})
            log.setdefault("history", [])
            for a in fired_simple:
                log["fired"][a.fingerprint] = a.fired_at
                log["history"].append(a.to_dict())
            log["history"] = log["history"][-200:]
            if uid == "local":
                AF._write_json(AF.ALERT_LOG_PATH, log)
            else:
                user_store.save_blob(uid, "alert_log", log, path=users_db_path)
            for a in fired_simple:
                text = f"📌 {a.title}\n{a.detail}".strip()
                try:
                    send_message(chat_id, text, client=client)
                    sent += 1
                    time.sleep(0.05)
                except Exception:                                  # noqa: BLE001
                    break

    # 3) High-confidence watchlist news impacts
    if prefs.get("watchlist_news", True):
        watch = _user_watchlist(uid, users_db_path=users_db_path)
        if watch:
            seen = list(ust.get("sent_news_keys") or [])
            seen_set = set(seen)
            placeholders = ",".join("?" for _ in watch)
            con = db_mod.connect(db_path) if db_path else db_mod.connect()
            try:
                NI.init(con)
                rows = con.execute(
                    f"SELECT ni.channel, ni.message_id, ni.symbol, ni.direction,"
                    f" ni.magnitude, ni.confidence, ni.reason, n.text"
                    f" FROM news_impact ni"
                    f" JOIN news_raw n ON n.channel=ni.channel AND n.message_id=ni.message_id"
                    f" WHERE ni.symbol IN ({placeholders})"
                    f" AND ni.source IN (?,?) AND ni.confidence >= 0.45"
                    f" ORDER BY n.posted_at DESC, ni.confidence DESC LIMIT 20",
                    (*watch, *NI.SOURCES),
                ).fetchall()
            finally:
                con.close()
            new_rows = []
            for r in rows:
                key = f"{r['channel']}|{r['message_id']}|{r['symbol']}"
                if key not in seen_set:
                    new_rows.append((key, dict(r)))
            # Cap per-cycle burst to 3 latest impacts so connecting doesn't flood.
            for key, item in reversed(new_rows[:3]):
                dir_fa = "مثبت 🟢" if item["direction"] == "positive" else "منفی 🔴"
                pct = round(float(item.get("magnitude") or 0) * 100)
                msg = (
                    f"📰 خبر اثرگذار برای {item['symbol']} ({dir_fa} · {pct}٪)\n"
                    f"{display_text.clean(item.get('reason') or '')}\n"
                    f"— {display_text.clean((item.get('text') or '')[:180])}"
                ).strip()
                try:
                    send_message(chat_id, msg, client=client)
                    sent += 1
                    seen.append(key)
                    seen_set.add(key)
                    time.sleep(0.05)
                except Exception:                                  # noqa: BLE001
                    break
            if len(seen) != len(ust.get("sent_news_keys") or []):
                ust["sent_news_keys"] = seen[-MAX_SENT_NEWS:]
                save_user_state(uid, ust, state_path=state_path,
                                users_db_path=users_db_path)

    return sent


def evaluate_and_dispatch(*, client: HttpClient | None = None,
                          state_path: Path | str | None = None,
                          users_db_path: Path | str | None = None,
                          db_path: Path | str | None = None) -> dict:
    if client is None and not is_configured():
        return {"ok": True, "skipped": True, "reason": "not configured", "sent": 0}
    if not _eval_lock.acquire(blocking=False):
        return {"ok": True, "skipped": True, "reason": "already running", "sent": 0}
    try:
        users = all_connected_users(state_path=state_path,
                                    users_db_path=users_db_path)
        total_sent = 0
        for uid, ust in users:
            total_sent += _dispatch_user(
                uid, ust, client=client, state_path=state_path,
                users_db_path=users_db_path, db_path=db_path)
        with _lock:
            st = load_state(state_path)
            st["last_eval_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            save_state(st, state_path)
        return {"ok": True, "users": len(users), "sent": total_sent}
    finally:
        _eval_lock.release()


def loop(stop: threading.Event) -> None:
    last_eval = 0.0
    while not stop.is_set():
        if is_configured():
            poll_once()
            now = time.monotonic()
            if now - last_eval >= EVAL_S:
                evaluate_and_dispatch()
                last_eval = time.monotonic()
            stop.wait(POLL_S)
        else:
            stop.wait(15.0)


def start(stop: threading.Event) -> threading.Thread | None:
    global _thread
    if _thread and _thread.is_alive():
        return _thread
    _thread = threading.Thread(target=loop, args=(stop,), daemon=True,
                               name="bale-bot")
    _thread.start()
    return _thread
