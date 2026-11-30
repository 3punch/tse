"""Live platform configuration.

Reads the research configs where they exist, and hard-codes only what has no
config file yet. The universe is taken from the panel rather than
configs/universe.yaml, because that file holds anonymised placeholders
(SYM01..SYM20) and the real symbols live in the data.
"""

from __future__ import annotations

import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

# --------------------------------------------------------------------------
# Universe
# --------------------------------------------------------------------------
# 20 names, sorted, exactly the panel_v2 universe. Kept explicit rather than
# read from the parquet so the platform can start before any data exists.
# The 20-name panel on which every frozen research verdict was produced.
RESEARCH_UNIVERSE = [
    "بپاس", "تاپیکو", "خودرو", "شبندر", "شتران",
    "شستا", "شپنا", "فارس", "فملی", "فولاد",
    "مارون", "میدکو", "وامید", "وبملت", "وغدیر",
    "پارس", "پارسان", "کچاد", "کگل", "کگهر",
]

# Additional symbols are live watch/decision candidates only. They never enter
# the frozen benchmark panel unless a NEW pre-registered study is written.
NEW_SYMBOLS = [
    "دجابر", "وبصادر", "وتجارت", "وزمین", "وپارس",
    "خساپا", "فخوز", "کاوه", "شبصیر", "شمس",
    "زنگان", "لوتوس", "سینرژی", "عیار",
]

UNIVERSE = RESEARCH_UNIVERSE + NEW_SYMBOLS

# Gold and USD are not exchange-traded instruments; they enter as benchmarks.
BENCHMARKS = ["GOLD", "USD"]

# Real TSETMC insCodes, captured from `paper.db.instruments` on 2026-11-10.
# Needed because the research panel (panel_v2.parquet) has no ins_code column:
# on a fresh database `instruments` is empty when the history backfill runs, so
# there is nothing to join against. Synthetic codes are NOT acceptable — they
# would collide with ux_instruments_symbol once the live collector inserts the
# real ones, and tsetmc.quote() needs the genuine insCode.
INS_CODES = {
    "بپاس": "51971068201094874",
    "تاپیکو": "22560050433388046",
    "خودرو": "65883838195688438",
    "شبندر": "35366681030756042",
    "شتران": "51617145873056483",
    "شستا": "2400322364771558",
    "شپنا": "7745894403636165",
    "فارس": "25244329144808274",
    "فملی": "35425587644337450",
    "فولاد": "46348559193224090",
    "مارون": "53449700212786324",
    "میدکو": "33441514568901717",
    "وامید": "52232388263291380",
    "وبملت": "778253364357513",
    "وغدیر": "26014913469567886",
    "پارس": "6110133418282108",
    "پارسان": "23441366113375722",
    "کچاد": "18027801615184692",
    "کگل": "35700344742885862",
    "کگهر": "30703140537034664",
    # New live watch symbols — resolved from cdn.tsetmc.com on 2026-11-24.
    "دجابر": "33406621820337161",
    "وبصادر": "28320293733348826",
    "وتجارت": "63917421733088077",
    "وزمین": "3852095410555234",
    "وپارس": "33293588228706998",
    "خساپا": "44891482026867833",
    "فخوز": "28864540805361867",
    "کاوه": "60350996279289099",
    "شبصیر": "68517032834363488",
    "شمس": "59522975635235187",
    "زنگان": "67170215467608124",
    "لوتوس": "59142194115401696",
    "سینرژی": "15001802434062073",
    "عیار": "34144395039913458",
}

# --------------------------------------------------------------------------
# Cost model — must match the research, or live numbers are not comparable
# --------------------------------------------------------------------------
COST_RT_MAIN = 0.0125        # 1.25% round trip, docs/KEY_NUMBERS.md
COST_RT_STRESS = 0.026
PARTICIPATION = 0.20         # slippage participation, m5_engine.PARTICIPATION
SLIP_BASE = 5e-4
SLIP_RANGE = 0.25

# --------------------------------------------------------------------------
# Strategy — the pre-registered rule, not a new one
# --------------------------------------------------------------------------
QUANTILE = 0.90              # Top-1 when score > 90th pct of all prior scores
HORIZON = 3                  # sessions
SLEEVE = 0.30                # 30% of the book, rest in gold
DECISION_EVERY = 10          # bi-weekly, as in M5

# --------------------------------------------------------------------------
# Runtime
# --------------------------------------------------------------------------
POLL_SECONDS = 300           # 5-minute cadence
MARKET_OPEN = (9, 0)         # Tehran, approximate
MARKET_CLOSE = (12, 30)
# Env override lets Compose keep the SQLite file in a dedicated bind-mounted
# directory instead of overwriting the code tree. The rollback journal is used
# because WAL sidecars are unreliable on Docker Desktop Windows bind mounts.
DB_PATH = pathlib.Path(
    os.environ.get("TSE_DB_PATH", ROOT / "live" / "paper.db"))

# Paper trading is the only mode. There is deliberately no live-order path:
# no broker credentials exist in this project, and none should be added here.
MODE = "PAPER"

# --------------------------------------------------------------------------
# Trading switch
# --------------------------------------------------------------------------
# OFF by default, and the reason is measured, not cautious:
#   scripts/backtest_momentum.py, 2021-04 .. 2026-09, 294 trades, costs charged
#     momentum Top-1   -5.4% total   -1.0% CAGR   Sharpe 0.16   maxDD -75.2%
#     gold (mesghal) +2136.9% total  +76.6% CAGR  Sharpe 2.09   maxDD -28.1%
# The baseline loses money and loses catastrophically to gold. Letting the
# engine open positions on it would fill `positions`/`fills` with a history that
# looks like a result but is really a known-bad rule.
#
# With False the engine still scores every cycle and still writes `decisions`
# with action="OBSERVE". So we keep the forward record of what it *would* have
# done — which is the useful part — without booking a fake P&L.
#
# Flip to True only when a scorer with a demonstrated edge replaces the baseline.
TRADING_ENABLED = False

# --------------------------------------------------------------------------
# User-authored artifacts (DSL rules + Python scripts) and their audit trail
# --------------------------------------------------------------------------
# Both paths are env-overridable so Docker Compose can point them at bind
# mounts and tests can point them at tmp_path. Nothing here may ever write
# into data/ (mounted read-only in the container).
ARTIFACTS_DIR = pathlib.Path(
    os.environ.get("TSE_ARTIFACTS_DIR", ROOT / "configs" / "user_artifacts"))
AUDIT_LOG = pathlib.Path(
    os.environ.get("TSE_AUDIT_LOG", ROOT / "reports" / "user_scripts" / "audit.jsonl"))

# Empty SANDBOX_URL means "run the restricted subprocess in this process's
# host". In Compose it points at the sandbox service (http://sandbox:8080).
SANDBOX_URL = os.environ.get("SANDBOX_URL", "").strip().rstrip("/")
SANDBOX_TIMEOUT_S = float(os.environ.get("SANDBOX_TIMEOUT_S", "10"))
MAX_SCRIPT_BYTES = 256 * 1024
