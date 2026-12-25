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
    "دجابر", "وبصادر", "وتجارت", "وپارس",
    "خساپا", "فخوز", "کاوه", "شبصیر", "شمس",
    "زنگان", "لوتوس", "سینرژی", "عیار",
]

UNIVERSE = RESEARCH_UNIVERSE + NEW_SYMBOLS


# --------------------------------------------------------------------------
# The grown universe
# --------------------------------------------------------------------------
# Adding a symbol to the product is not the same as adding it to `UNIVERSE`.
# `UNIVERSE` is load-bearing: it is the research panel, the collector, the
# scorer's expected-symbol count and the screener's coverage. Widening it to a
# couple of hundred names would silently change every one of those, including
# the 20-name panel every frozen verdict was produced on.
#
# So there are two lists, and the second is the product's:
#
#   UNIVERSE      the frozen panel + the live watch candidates. Unchanged.
#   STORE_SYMBOLS symbols that actually have a usable store in final_5min/,
#                 read from disk so it cannot claim data that is not there.
#
# `product_universe()` is what the features tab, the screener and the alerts
# should use. It is UNIVERSE plus whatever the store can back up.
BARS_DIR = ROOT / "final_5min"


def store_symbols(bars_dir: pathlib.Path | str | None = None) -> list[str]:
    """Symbols with a parquet store, in stable order.

    Read from disk on every call rather than cached: the refresh writes files
    and a stale cache would let the API offer a symbol whose data was never
    written. A missing directory is not an error — it means no data yet.
    """
    d = pathlib.Path(bars_dir) if bars_dir else BARS_DIR
    try:
        names = [p.stem for p in sorted(d.glob("*.parquet"))]
    except OSError:
        return []
    return names


# A stored file is not a licence to offer a symbol. وزمین has 285 bars with
# 100% zero volume: it can be plotted but never traded, and its screener rows
# are all NaN. Keep it in the store for provenance, never in the product list.
QUARANTINED = {"وزمین"}


def product_universe(bars_dir: pathlib.Path | str | None = None) -> list[str]:
    """UNIVERSE first (stable, frozen order), then any usable stored symbol.

    Order matters: the frozen names come first so the UI's default symbol does
    not change just because a new file appeared. Quarantined stores are read
    but never offered through the product API.
    """
    out = list(UNIVERSE)
    seen = set(out)
    for sym in store_symbols(bars_dir):
        if sym in QUARANTINED or sym in seen:
            continue
        out.append(sym)
        seen.add(sym)
    return out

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
# Session hours live in `calendar_ir.SESSION_SCHEDULE`; they change by date.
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
