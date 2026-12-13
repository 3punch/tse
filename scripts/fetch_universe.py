"""Grow the universe honestly: discover the market list, then fetch it.

The problem this solves
-----------------------
`scripts/expand_universe.py` takes `--symbols` and defaults to `NEW_SYMBOLS` —
the 13 names that were already downloaded. Re-running it adds zero symbols. And
there is no master list anywhere in the repo: `configs/universe.yaml` holds
`SYM01..SYM20` placeholders, and `docs/` describes the intent but not the names.

So the list has to come from the market, not from memory. Two steps:

    python scripts/fetch_universe.py discover        # who exists, and how liquid
    python scripts/fetch_universe.py plan --top 55   # what would be fetched
    python scripts/fetch_universe.py fetch --top 55  # do it

Why discovery instead of a hand-typed list
------------------------------------------
A Persian ticker guessed wrong is worse than a 404: `InstrumentSearch` returns
partial matches, so a typo can silently resolve to a *different* instrument.
Discovery uses whatever market-wide index the source ranks by liquidity, and
every name is re-resolved through the same `tsetmc.resolve()` exact-match path
the live quote code already trusts.

Ranking by liquidity, not by return
-----------------------------------
The market list is ordered by traded value. That is the only ordering that
answers "can this be traded at all" — and on the current 33-name store, 21 of
33 are illiquid (`flat_share20 > 0.4`). Selecting by past return would pick
names that cannot be entered, which is the failure this project keeps
measuring.

What this does NOT claim
------------------------
Discovery failing is not the same as "no symbols exist". If no market-wide
index is reachable, this prints what it tried and exits non-zero rather than
inventing a list. A fabricated universe would poison every downstream number.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "raw" / "universe_discovery.json"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
def _try_index_view(client, index: str) -> list[dict]:
    """Ask the CDN for one index's constituent list, ranked by traded value.

    `ClosingPrice/GetIndexDailyList` is not it; the shape wanted is the index
    view used by the site's market map. Endpoint names differ between CDN
    versions, so each candidate is tried and the first non-empty wins.
    `client` is injected so tests never touch the network.
    """
    attempts = [
        f"Index/GetIndexPortfolioList/{index}",
        f"Index/GetIndexConstituents/{index}",
        f"MarketWatch/GetMarketWatchList/{index}",
    ]
    for path in attempts:
        try:
            payload = client(path)
        except Exception:                                        # noqa: BLE001
            continue
        rows = _rows_from_payload(payload)
        if rows:
            rows.sort(key=lambda r: r.get("value") or 0, reverse=True)
            return rows
    return []


def _rows_from_payload(payload) -> list[dict]:
    """Pull a normalised row list out of whatever shape came back.

    Written defensively because the payload is not ours and a KeyError here
    would look like "the market is empty" instead of "the shape changed".
    """
    if not isinstance(payload, dict):
        return []
    if "indexBff" in payload:
        payload = payload["indexBff"] or {}
    for key in ("indexPortfolio", "constituents", "instrumentSearch",
                "marketWatch", "symbols", "rows"):
        rows = payload.get(key)
        if isinstance(rows, list) and rows:
            out = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                sym = r.get("lVal30") or r.get("symbol") or r.get("lVal18AFC")
                if not sym:
                    continue
                out.append({
                    "symbol": str(sym).strip(),
                    "ins_code": str(r.get("insCode") or r.get("ins_code") or ""),
                    "name": r.get("lVal18AFC") or r.get("name") or "",
                    "value": r.get("qTotCap") or r.get("value") or 0,
                })
            return out
    return []


# Names that are not ordinary company shares. The market watch includes funds,
# government murabaha, treasury bills and options; ranking those by traded
# value would fill the universe with instruments TSETMC does not treat as shares.
_NON_SHARE_MARKERS = ("صندوق", "ص.س", "مرابحه", "اسناد خزانه", "اخزا", "اختیار")


def _market_watch_fallback() -> list[dict]:
    """Use the project's working market-watch endpoint when index views fail.

    The index endpoints tried by `_try_index_view` are not served by every CDN
    version. `bourse._watch_rows()` is already used by the live market tab and
    demonstrably returns 3,500+ rows from the same host, so silently reporting
    "no market" while that endpoint works was a real bug.
    """
    from live import bourse

    rows = []
    for r in bourse._watch_rows():
        sym = str(r.get("symbol") or "").strip()
        name = str(r.get("name") or "")
        if not sym or any(m in name for m in _NON_SHARE_MARKERS):
            continue
        rows.append({"symbol": sym, "ins_code": "",
                     "name": name, "value": r.get("value") or 0})
    rows.sort(key=lambda r: r["value"], reverse=True)
    return rows


def discover(*, client=None, index: str = "32097828799138957") -> dict:
    """Return the market list, most liquid first. Never invents names.

    An injected client is used verbatim so tests stay offline. With no client,
    the working market-watch endpoint is a fallback after the index views.
    """
    allow_fallback = client is None
    if client is None:
        from live.sources import tsetmc

        client = tsetmc._get
    rows = _try_index_view(client, index)
    source = "market_index"
    if not rows and allow_fallback:
        rows = _market_watch_fallback()
        source = "market_watch"
    return {"ok": bool(rows), "index": index, "count": len(rows),
            "rows": rows, "source": source}


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------
def plan(rows: list[dict], *, top: int, existing: list[str]) -> dict:
    """Pick the target symbols: most liquid first, minus what we already have.

    A symbol already on disk is not re-fetched — `expand_universe` skips it and
    the refresh path handles extension. This only answers "what is new".
    """
    have = {s for s in existing}
    fresh, skipped = [], []
    for r in rows:
        sym = r["symbol"]
        if sym in have:
            skipped.append(sym)
            continue
        if len(fresh) >= top:
            break
        fresh.append(r)
    return {"target": [r["symbol"] for r in fresh],
            "rows": fresh,
            "skipped_existing": skipped,
            "target_count": len(fresh),
            "shortfall": max(0, top - len(fresh))}


def main(argv: list[str] | None = None) -> int:
    from live.config import store_symbols

    ap = argparse.ArgumentParser(description="کشف و آماده سازی گسترش جهان نمادها")
    ap.add_argument("action", choices=["discover", "plan", "fetch"])
    ap.add_argument("--top", type=int, default=55,
                    help="چند نماد نقدشوندهٔ تازه هدف باشند")
    ap.add_argument("--index", default="32097828799138957",
                    help="شناسهٔ شاخص برای فهرست بازار (پیش فرض: کل بازار)")
    ap.add_argument("--out", default=str(CACHE))
    a = ap.parse_args(argv)

    existing = store_symbols()

    if a.action == "discover":
        res = discover(index=a.index)
        if not res["ok"]:
            print("هیچ فهرستی از بازار برگشت نداد. این یعنی «نمادی نیست» نیست،\n"
                  "یعنی endpoint در دسترس نبود. بدون فهرست، نماد حدس نمی زنم.",
                  file=sys.stderr)
            return 1
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=2),
                               encoding="utf-8")
        print(f"{res['count']} نماد در فهرست بازار · ذخیره در {a.out}")
        for r in res["rows"][:10]:
            print(f"  {r['symbol']}  ارزش {r['value']:,.0f}")
        return 0

    if not Path(a.out).exists():
        print(f"اول discover را اجرا کن ({a.out} نیست)", file=sys.stderr)
        return 2
    res = json.loads(Path(a.out).read_text(encoding="utf-8"))
    p = plan(res["rows"], top=a.top, existing=existing)

    if a.action == "plan":
        print(f"{p['target_count']} نماد تازه از {len(res['rows'])} نماد فهرست")
        if p["shortfall"]:
            print(f"  کمبود {p['shortfall']} نماد: فهرست کوتاه تر از هدف است")
        for sym in p["target"]:
            print("  " + sym)
        return 0

    if not p["target"]:
        print("نماد تازه ای برای گرفتن نیست.", file=sys.stderr)
        return 1
    # Delegate the actual download: expand_universe already handles years,
    # resume, normalisation and the merge, and duplicating it here would give
    # two places to fix the same bug.
    from scripts import expand_universe as eu

    print(f"گرفتن {p['target_count']} نماد تازه: {'، '.join(p['target'])}")
    eu.main_for_symbols(p["target"], workers=4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
