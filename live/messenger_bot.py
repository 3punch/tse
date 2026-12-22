"""Shared Polling Messenger Bot core (used by Bale and Telegram bots).

Both Bale (`tapi.bale.ai`) and Telegram (`api.telegram.org`) expose the same
Bot API (`getUpdates`, `sendMessage`, `/start <code>`, `/status`, `/stop`).
This module encapsulates the state store, one-time link flow, polling loop,
multi-user isolation (`user_store`), and alert/watchlist-news dispatcher so the
channel modules only declare their env vars, URLs, and Persian labels.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from live import user_store

LINK_TTL_S = 600
MAX_SENT_NEWS = 200

DEFAULT_PREFS = {
    "studio_alerts": True,
    "simple_alerts": True,
    "watchlist_news": True,
}

DEFAULT_USER_STATE = {
    "chat_id": None,
    "username": "",
    "first_name": "",
    "connected_at": "",
    "prefs": dict(DEFAULT_PREFS),
    "sent_news_keys": [],
}

HttpClient = Callable[..., dict]


def _clean_user_state(raw: Any, *, extra_username_key: str = "") -> dict:
    src = raw if isinstance(raw, dict) else {}
    uname = src.get("username")
    if not uname and extra_username_key:
        uname = src.get(extra_username_key)
    out = {
        "chat_id": src.get("chat_id") if src.get("chat_id") not in ("", None) else None,
        "username": str(uname or ""),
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
    if extra_username_key:
        out[extra_username_key] = out["username"]
    return out


class MessengerBot:
    def __init__(
        self,
        *,
        channel: str,
        label_fa: str,
        blob_kind: str,
        username_field: str,
        token_env: str,
        username_env: str,
        api_base_env: str,
        default_api_base: str,
        deep_link_template: str,
        state_path_fn: Callable[[], Path],
        proxy_env: str = "",
        poll_s: float = 5.0,
        eval_s: float = 120.0,
    ) -> None:
        self.channel = channel
        self.label_fa = label_fa
        self.blob_kind = blob_kind
        self.username_field = username_field
        self.token_env = token_env
        self.username_env = username_env
        self.api_base_env = api_base_env
        self.default_api_base = default_api_base.rstrip("/")
        self.deep_link_template = deep_link_template
        self.state_path_fn = state_path_fn
        self.proxy_env = proxy_env
        self.poll_s = max(2.0, float(poll_s))
        self.eval_s = max(15.0, float(eval_s))
        self._lock = threading.RLock()
        self._eval_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def bot_token(self) -> str:
        return os.environ.get(self.token_env, "").strip()

    def bot_username(self) -> str:
        return os.environ.get(self.username_env, "").strip().lstrip("@")

    def api_base(self) -> str:
        return os.environ.get(self.api_base_env, self.default_api_base).strip().rstrip("/")

    def proxy_url(self) -> str:
        if not self.proxy_env:
            return ""
        return os.environ.get(self.proxy_env, "").strip()

    def is_configured(self) -> bool:
        return bool(self.bot_token())

    def _state_path(self, override: Path | str | None = None) -> Path:
        return Path(override) if override else self.state_path_fn()

    def load_state(self, path: Path | str | None = None) -> dict:
        p = self._state_path(path)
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
            "local_user": _clean_user_state(
                raw.get("local_user"), extra_username_key=self.username_field),
        }

    def save_state(self, state: dict, path: Path | str | None = None) -> None:
        p = self._state_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(p)

    def load_user_state(self, uid: str, *, state_path: Path | str | None = None,
                        users_db_path: Path | str | None = None) -> dict:
        if uid == "local":
            with self._lock:
                return self.load_state(state_path)["local_user"]
        blob = user_store.load_blob(uid, self.blob_kind, DEFAULT_USER_STATE,
                                    path=users_db_path)
        return _clean_user_state(blob, extra_username_key=self.username_field)

    def save_user_state(self, uid: str, user_state: dict, *,
                        state_path: Path | str | None = None,
                        users_db_path: Path | str | None = None) -> dict:
        clean = _clean_user_state(user_state, extra_username_key=self.username_field)
        if uid == "local":
            with self._lock:
                st = self.load_state(state_path)
                st["local_user"] = clean
                self.save_state(st, state_path)
            return clean
        user_store.save_blob(uid, self.blob_kind, clean, path=users_db_path)
        return clean

    def all_connected_users(self, *, state_path: Path | str | None = None,
                            users_db_path: Path | str | None = None) -> list[tuple[str, dict]]:
        out: list[tuple[str, dict]] = []
        local_st = self.load_user_state("local", state_path=state_path)
        if local_st.get("chat_id") is not None:
            out.append(("local", local_st))
        for u in user_store.list_users(path=users_db_path):
            uid = u["id"]
            ust = self.load_user_state(uid, users_db_path=users_db_path)
            if ust.get("chat_id") is not None:
                out.append((uid, ust))
        return out

    def _deep_link(self, code: str) -> str:
        uname = self.bot_username()
        if uname and code:
            return self.deep_link_template.format(username=uname, code=code)
        return ""

    def create_link(self, uid: str, *, state_path: Path | str | None = None) -> dict:
        code = secrets.token_urlsafe(12)
        now = time.time()
        expires_at = now + LINK_TTL_S
        with self._lock:
            st = self.load_state(state_path)
            pending = {
                k: v for k, v in st["pending_links"].items()
                if v.get("user_id") != uid and float(v.get("expires_at") or 0) > now
            }
            pending[code] = {"user_id": uid, "expires_at": expires_at}
            if len(pending) > 200:
                items = sorted(pending.items(),
                               key=lambda kv: kv[1].get("expires_at", 0))[-200:]
                pending = dict(items)
            st["pending_links"] = pending
            self.save_state(st, state_path)
        return {
            "ok": True,
            "configured": self.is_configured(),
            "bot_username": self.bot_username(),
            "code": code,
            "manual_command": f"/start {code}",
            "deep_link": self._deep_link(code),
            "expires_in_s": LINK_TTL_S,
        }

    def status(self, uid: str, *, state_path: Path | str | None = None,
               users_db_path: Path | str | None = None) -> dict:
        with self._lock:
            st = self.load_state(state_path)
        ust = self.load_user_state(uid, state_path=state_path,
                                   users_db_path=users_db_path)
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
            "configured": self.is_configured(),
            "bot_username": self.bot_username(),
            "connected": ust.get("chat_id") is not None,
            self.username_field: ust.get("username") or "",
            "username": ust.get("username") or "",
            "first_name": ust.get("first_name") or "",
            "connected_at": ust.get("connected_at") or "",
            "prefs": ust.get("prefs") or dict(DEFAULT_PREFS),
            "pending_code": pending_code,
            "manual_command": f"/start {pending_code}" if pending_code else "",
            "deep_link": self._deep_link(pending_code),
            "expires_in_s": expires_in_s,
            "last_poll_at": st.get("last_poll_at") or "",
            "last_eval_at": st.get("last_eval_at") or "",
            "last_error": st.get("last_error") or "",
        }

    def set_prefs(self, uid: str, prefs: dict, *,
                  state_path: Path | str | None = None,
                  users_db_path: Path | str | None = None) -> dict:
        ust = self.load_user_state(uid, state_path=state_path,
                                   users_db_path=users_db_path)
        cur = dict(ust.get("prefs") or DEFAULT_PREFS)
        for k in DEFAULT_PREFS:
            if k in prefs:
                cur[k] = bool(prefs[k])
        ust["prefs"] = cur
        self.save_user_state(uid, ust, state_path=state_path,
                             users_db_path=users_db_path)
        return self.status(uid, state_path=state_path, users_db_path=users_db_path)

    def disconnect(self, uid: str, *, state_path: Path | str | None = None,
                   users_db_path: Path | str | None = None) -> dict:
        ust = self.load_user_state(uid, state_path=state_path,
                                   users_db_path=users_db_path)
        ust["chat_id"] = None
        ust["username"] = ""
        ust[self.username_field] = ""
        ust["first_name"] = ""
        ust["connected_at"] = ""
        self.save_user_state(uid, ust, state_path=state_path,
                             users_db_path=users_db_path)
        return self.status(uid, state_path=state_path, users_db_path=users_db_path)

    def _default_http(self, method: str, api_method: str, *,
                      params: dict | None = None, payload: dict | None = None,
                      timeout: float = 20.0) -> dict:
        token = self.bot_token()
        if not token:
            raise RuntimeError(f"{self.token_env} is not configured")
        url = f"{self.api_base()}/bot{token}/{api_method}"
        proxy = self.proxy_url()
        proxies = {"http": proxy, "https": proxy} if proxy else None
        if method == "GET":
            r = requests.get(url, params=params, proxies=proxies, timeout=timeout)
        else:
            r = requests.post(url, json=payload, proxies=proxies, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or not data.get("ok"):
            desc = (data.get("description") if isinstance(data, dict) else "") or f"{self.label_fa} API error"
            raise RuntimeError(str(desc))
        return data

    def send_message(self, chat_id: int | str, text: str, *,
                     client: HttpClient | None = None) -> dict:
        fn = client or self._default_http
        body = str(text or "").strip()[:3900]
        if not body:
            return {"ok": False, "error": "empty message"}
        return fn("POST", "sendMessage", payload={"chat_id": chat_id, "text": body},
                  timeout=15.0)

    def send_test(self, uid: str, *, client: HttpClient | None = None,
                  state_path: Path | str | None = None,
                  users_db_path: Path | str | None = None) -> dict:
        if client is None and not self.is_configured():
            return {"ok": False,
                    "error": f"توکن ربات {self.label_fa} ({self.token_env}) روی سرور تنظیم نشده است"}
        ust = self.load_user_state(uid, state_path=state_path,
                                   users_db_path=users_db_path)
        chat_id = ust.get("chat_id")
        if chat_id is None:
            return {"ok": False, "error": f"اکانت {self.label_fa} هنوز متصل نشده است"}
        msg = (f"✅ پیام آزمایشی از «همراه سرمایه»\n"
               f"اتصال ربات {self.label_fa} برقرار است و هشدارهای فعال شما اینجا ارسال می شوند.")
        try:
            self.send_message(chat_id, msg, client=client)
        except Exception as exc:                                   # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": True}

    def _find_uid_by_chat_id(self, chat_id: int | str, *,
                             state_path: Path | str | None = None,
                             users_db_path: Path | str | None = None) -> str | None:
        for uid, ust in self.all_connected_users(state_path=state_path,
                                                 users_db_path=users_db_path):
            if str(ust.get("chat_id")) == str(chat_id):
                return uid
        return None

    def _handle_message(self, msg: dict, *, client: HttpClient | None = None,
                        state_path: Path | str | None = None,
                        users_db_path: Path | str | None = None) -> None:
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return
        text = str(msg.get("text") or "").strip()
        sender = msg.get("from") or {}
        uname = str(sender.get("username") or chat.get("username") or "")
        first_name = str(sender.get("first_name") or chat.get("first_name") or "")

        if text.startswith("/start"):
            parts = text.split(maxsplit=1)
            code = parts[1].strip() if len(parts) > 1 else ""
            if not code:
                try:
                    self.send_message(
                        chat_id,
                        f"سلام! برای اتصال این گفتگو به پنل «همراه سرمایه»:\n"
                        f"۱. وارد تب «خبرم کن» در سایت شوید.\n"
                        f"۲. دکمهٔ «اتصال به {self.label_fa}» را بزنید و روی لینک اختصاصی کلیک کنید "
                        "(یا دستور `/start <کد>` را بفرستید).",
                        client=client,
                    )
                except Exception:                                  # noqa: BLE001, S110
                    pass
                return

            with self._lock:
                st = self.load_state(state_path)
                entry = st["pending_links"].pop(code, None)
                if entry is not None:
                    self.save_state(st, state_path)

            if not entry or float(entry.get("expires_at") or 0) <= time.time():
                try:
                    self.send_message(
                        chat_id,
                        f"این کد اتصال نامعتبر یا منقضی شده است. لطفاً در پنل دوباره «اتصال به {self.label_fa}» را بزنید.",
                        client=client,
                    )
                except Exception:                                  # noqa: BLE001, S110
                    pass
                return

            uid = str(entry["user_id"])
            ust = self.load_user_state(uid, state_path=state_path,
                                       users_db_path=users_db_path)
            ust["chat_id"] = chat_id
            ust["username"] = uname
            ust[self.username_field] = uname
            ust["first_name"] = first_name
            ust["connected_at"] = datetime.now(UTC).isoformat(timespec="seconds")
            self.save_user_state(uid, ust, state_path=state_path,
                                 users_db_path=users_db_path)
            try:
                self.send_message(
                    chat_id,
                    "✅ اتصال با موفقیت برقرار شد!\n"
                    "از این به بعد هشدارهای استودیو، هشدارهای قیمتی و اخبار اثرگذار واچ‌لیست شما اینجا ارسال می‌شوند.\n"
                    "دستورها: /status · /stop",
                    client=client,
                )
            except Exception:                                      # noqa: BLE001, S110
                pass
            return

        if text in ("/stop", "/disconnect"):
            uid = self._find_uid_by_chat_id(chat_id, state_path=state_path,
                                            users_db_path=users_db_path)
            if uid:
                self.disconnect(uid, state_path=state_path,
                                users_db_path=users_db_path)
                reply = "اتصال شما قطع شد. هر زمان خواستید از تب «خبرم کن» دوباره وصل شوید."
            else:
                reply = "این گفتگو به هیچ حسابی متصل نیست."
            try:
                self.send_message(chat_id, reply, client=client)
            except Exception:                                      # noqa: BLE001, S110
                pass
            return

        if text == "/status":
            uid = self._find_uid_by_chat_id(chat_id, state_path=state_path,
                                            users_db_path=users_db_path)
            if not uid:
                reply = "این گفتگو هنوز به پنل متصل نشده است."
            else:
                ust = self.load_user_state(uid, state_path=state_path,
                                           users_db_path=users_db_path)
                p = ust["prefs"]
                reply = (
                    "وضعیت اتصال: متصل ✅\n"
                    f"• هشدارهای هوشمند استودیو: {'روشن' if p.get('studio_alerts') else 'خاموش'}\n"
                    f"• هشدارهای قیمتی ساده: {'روشن' if p.get('simple_alerts') else 'خاموش'}\n"
                    f"• اخبار اثرگذار واچ‌لیست: {'روشن' if p.get('watchlist_news') else 'خاموش'}\n"
                    "دستورهای دستیار: /quote <نماد> · /news <نماد> · /watch <نماد> · /unwatch <نماد> · /digest · /ask <سؤال>"
                )
            try:
                self.send_message(chat_id, reply, client=client)
            except Exception:                                      # noqa: BLE001, S110
                pass
            return

        # Interactive Data Copilot & Watchlist commands for connected users
        if text.startswith(("/quote", "/news", "/digest", "/ask", "/watch", "/unwatch")) or (
            text and not text.startswith("/")
        ):
            uid = self._find_uid_by_chat_id(chat_id, state_path=state_path,
                                            users_db_path=users_db_path)
            if not uid:
                return
            try:
                from live import api_features as AF
                if text.startswith("/watch "):
                    sym = text.split(maxsplit=1)[1].strip()
                    watch = self._user_watchlist(uid, users_db_path=users_db_path)
                    if sym and sym not in watch:
                        watch.append(sym)
                        if uid == "local":
                            AF._write_json(AF.WATCHLIST_PATH, {"symbols": watch})
                        else:
                            user_store.save_blob(uid, "watchlist", {"symbols": watch}, path=users_db_path)
                    reply = f"نماد «{sym}» به واچ لیست اضافه شد."
                elif text.startswith("/unwatch "):
                    sym = text.split(maxsplit=1)[1].strip()
                    watch = [s for s in self._user_watchlist(uid, users_db_path=users_db_path) if s != sym]
                    if uid == "local":
                        AF._write_json(AF.WATCHLIST_PATH, {"symbols": watch})
                    else:
                        user_store.save_blob(uid, "watchlist", {"symbols": watch}, path=users_db_path)
                    reply = f"نماد «{sym}» از واچ لیست حذف شد."
                else:
                    from live import data_copilot
                    q_txt = text[4:].strip() if text.startswith("/ask") else text
                    watch = self._user_watchlist(uid, users_db_path=users_db_path)
                    ans = data_copilot.answer(q_txt, watchlist=watch)
                    reply = str(ans.get("answer") or "پاسخی پیدا نشد.")
                self.send_message(chat_id, reply, client=client)
            except Exception:                                      # noqa: BLE001, S110
                pass

    def poll_once(self, *, client: HttpClient | None = None, timeout: int = 15,
                  state_path: Path | str | None = None,
                  users_db_path: Path | str | None = None) -> dict:
        if client is None and not self.is_configured():
            return {"ok": True, "skipped": True, "reason": "not configured", "updates": 0}
        with self._lock:
            st = self.load_state(state_path)
            offset = int(st.get("update_offset") or 0)

        fn = client or self._default_http
        try:
            resp = fn("GET", "getUpdates",
                      params={"offset": offset, "timeout": timeout},
                      timeout=float(timeout) + 5.0)
        except Exception as exc:                                   # noqa: BLE001
            with self._lock:
                st = self.load_state(state_path)
                st["last_poll_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                st["last_error"] = f"{type(exc).__name__}: {exc}"
                self.save_state(st, state_path)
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
                self._handle_message(msg, client=client, state_path=state_path,
                                     users_db_path=users_db_path)
                processed += 1

        with self._lock:
            st = self.load_state(state_path)
            if max_id >= offset:
                st["update_offset"] = max_id + 1
            st["last_poll_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            st["last_error"] = ""
            self.save_state(st, state_path)
        return {"ok": True, "updates": processed, "offset": st["update_offset"]}

    def _user_watchlist(self, uid: str, *,
                        users_db_path: Path | str | None = None) -> list[str]:
        from live import api_features as AF
        if uid == "local":
            return AF._load_watchlist()
        blob = user_store.load_blob(uid, "watchlist", {"symbols": []},
                                    path=users_db_path)
        allowed = set(AF._universe())
        return [s for s in (blob.get("symbols") or []) if s in allowed]

    def _dispatch_user(self, uid: str, ust: dict, *,
                       client: HttpClient | None = None,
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
                            self.send_message(chat_id, text, client=client)
                            sent += 1
                            time.sleep(0.05)
                        except Exception:                          # noqa: BLE001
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
                        self.send_message(chat_id, text, client=client)
                        sent += 1
                        time.sleep(0.05)
                    except Exception:                              # noqa: BLE001
                        break

        # 3) High-confidence watchlist news impacts
        if prefs.get("watchlist_news", True):
            watch = self._user_watchlist(uid, users_db_path=users_db_path)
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
                for key, item in reversed(new_rows[:3]):
                    dir_fa = "مثبت 🟢" if item["direction"] == "positive" else "منفی 🔴"
                    pct = round(float(item.get("magnitude") or 0) * 100)
                    msg = (
                        f"📰 خبر اثرگذار برای {item['symbol']} ({dir_fa} · {pct}٪)\n"
                        f"{display_text.clean(item.get('reason') or '')}\n"
                        f"— {display_text.clean((item.get('text') or '')[:180])}"
                    ).strip()
                    try:
                        self.send_message(chat_id, msg, client=client)
                        sent += 1
                        seen.append(key)
                        seen_set.add(key)
                        time.sleep(0.05)
                    except Exception:                              # noqa: BLE001
                        break
                if len(seen) != len(ust.get("sent_news_keys") or []):
                    ust["sent_news_keys"] = seen[-MAX_SENT_NEWS:]
                    self.save_user_state(uid, ust, state_path=state_path,
                                         users_db_path=users_db_path)

        return sent

    def evaluate_and_dispatch(self, *, client: HttpClient | None = None,
                              state_path: Path | str | None = None,
                              users_db_path: Path | str | None = None,
                              db_path: Path | str | None = None) -> dict:
        if client is None and not self.is_configured():
            return {"ok": True, "skipped": True, "reason": "not configured", "sent": 0}
        if not self._eval_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "already running", "sent": 0}
        try:
            users = self.all_connected_users(state_path=state_path,
                                             users_db_path=users_db_path)
            total_sent = 0
            for uid, ust in users:
                total_sent += self._dispatch_user(
                    uid, ust, client=client, state_path=state_path,
                    users_db_path=users_db_path, db_path=db_path)
            with self._lock:
                st = self.load_state(state_path)
                st["last_eval_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                self.save_state(st, state_path)
            return {"ok": True, "users": len(users), "sent": total_sent}
        finally:
            self._eval_lock.release()

    def loop(self, stop: threading.Event) -> None:
        last_eval = 0.0
        while not stop.is_set():
            if self.is_configured():
                self.poll_once()
                now = time.monotonic()
                if now - last_eval >= self.eval_s:
                    self.evaluate_and_dispatch()
                    last_eval = time.monotonic()
                stop.wait(self.poll_s)
            else:
                stop.wait(15.0)

    def start(self, stop: threading.Event) -> threading.Thread | None:
        if self._thread and self._thread.is_alive():
            return self._thread
        self._thread = threading.Thread(
            target=self.loop, args=(stop,), daemon=True,
            name=f"{self.channel}-bot",
        )
        self._thread.start()
        return self._thread
