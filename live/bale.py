"""Bale Messenger bot integration (Polling mode, zero domain/HTTPS needed)."""

from __future__ import annotations

import os
from pathlib import Path

from live.config import ROOT
from live.messenger_bot import DEFAULT_PREFS, MessengerBot

STATE_PATH = Path(os.environ.get(
    "TSE_BALE_STATE_PATH", ROOT / "runtime_config" / "bale_bot.json"))

_BOT = MessengerBot(
    channel="bale",
    label_fa="بله",
    blob_kind="bale",
    username_field="bale_username",
    token_env="BALE_BOT_TOKEN",
    username_env="BALE_BOT_USERNAME",
    api_base_env="BALE_API_BASE",
    default_api_base="https://tapi.bale.ai",
    deep_link_template="https://ble.ir/{username}?start={code}",
    state_path_fn=lambda: STATE_PATH,
    poll_s=float(os.environ.get("BALE_POLL_S", "5")),
    eval_s=float(os.environ.get("BALE_EVAL_S", "120")),
)

bot_token = _BOT.bot_token
bot_username = _BOT.bot_username
is_configured = _BOT.is_configured
load_state = _BOT.load_state
save_state = _BOT.save_state
load_user_state = _BOT.load_user_state
save_user_state = _BOT.save_user_state
all_connected_users = _BOT.all_connected_users
create_link = _BOT.create_link
status = _BOT.status
set_prefs = _BOT.set_prefs
disconnect = _BOT.disconnect
send_message = _BOT.send_message
send_test = _BOT.send_test
poll_once = _BOT.poll_once
evaluate_and_dispatch = _BOT.evaluate_and_dispatch
loop = _BOT.loop
start = _BOT.start

__all__ = [
    "DEFAULT_PREFS", "STATE_PATH",
    "bot_token", "bot_username", "is_configured",
    "load_state", "save_state", "load_user_state", "save_user_state",
    "all_connected_users", "create_link", "status", "set_prefs",
    "disconnect", "send_message", "send_test", "poll_once",
    "evaluate_and_dispatch", "loop", "start",
]
