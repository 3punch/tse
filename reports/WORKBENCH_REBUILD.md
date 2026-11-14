# Research workbench — what changed and why

**Date:** 2026-11-10
**Scope:** turn the paper-trading dashboard into a per-symbol research workbench
with a user-facing strategy picker, while keeping the project's honesty rules.

---

## 1. What was wrong before

| issue | evidence |
|---|---|
| Charts impossible | `bars_daily` had only **30 sessions** (600 rows); `panel_v2.parquet` had 1,256 |
| Per-symbol news impossible | only **14 of 718 events (1.9%)** carried a symbol |
| All data in one response | `snapshot()` sent ~100 KB every 5 s regardless of view |
| No strategy choice | `scorer.score()` auto-picked; config was module-level constants |
| Strategy menu had no evidence | nothing recorded the backtest verdicts |
| **Fake controls** | `/api/config` existed in the new design but the engine read `config.py` |
| **Wrong audit labels** | `rule_hash()` said `h3` when the model could not load and `momentum` actually ran — 67 decisions mislabelled |
| `scorer` badge lied | UI said `h3`; catboost was not installed, so momentum ran |

The last two are the serious ones. A decision log labelled with a rule that did
not produce it is worse than no log.

---

## 2. New files

| file | purpose |
|---|---|
| `live/history.py` | completeness-checked backfill of `bars_daily` from `panel_v2.parquet` |
| `live/symbols.py` | deterministic news→symbol linker, confidence tiers |
| `live/strategies.py` | strategy registry + tunable/frozen separation + user settings |
| `live/runtime.py` | bridge between saved settings and the engine |
| `live/static/app.css` | design tokens, RTL layout, dark mode, responsive |
| `live/static/app.js` | shell, tabs, SVG candlestick chart, config form |
| `tests/test_live_workbench.py` | 28 tests covering the workbench layer |

`live/static/index.html` was rewritten; `live/api.py`, `db.py`, `events.py`,
`engine.py`, `scorer.py` were modified.

---

## 3. Data fixes

**Price history.** `INSERT OR IGNORE` from `panel_v2.parquet`, never overwriting
live collector rows (which carry a real `last_price`). `last_price` stays NULL
on backfilled rows; `scorer._price_history` already falls back to `close`.

```
before  600 bars / 30 sessions
after   23,775 bars / 1,277 sessions  (2021-03-27 .. 2026-10-24)
```

**News attribution.** Kept `events.trusted_symbol()` strict — loosening it is
what produced 12 false شتران dateline events. Instead built a separate, wider
`news_symbols` table for **display only**, with source + confidence on every row:

| source | confidence | meaning |
|---|---|---|
| `company` | 0.90 | unambiguous multi-word company name |
| `ticker` | 0.70 | unambiguous ticker |
| `ticker_context` | 0.55 | ambiguous ticker + nearby market term (strict gate) |
| `ticker_weak` | 0.25 | ambiguous ticker, no context — labelled in the UI |

Rebuild over 2,854 headlines: **172 linked (6.0%), 175 links, 74 strict**. The
corpus is overwhelmingly macro; a perfect linker cannot invent per-symbol news
that does not exist. `symbol_events` (1,566 official exchange notices, **all**
with symbols) is the reliable backbone of the symbol tab.

Also fixed a wrong alias: `میدکو` was mapped to «معدنی و صنعتی چادرملو», which is
`کچاد`.

---

## 4. Honesty fixes

**Audit trail.** `scorer.rule_hash(name)` now requires the scorer that actually
ran. `scorer.usable()` checks catboost import, not just the `.cbm` file. Every
`decisions` row in `engine.cycle()` uses `rule = scorer.rule_hash(scorer_name)`.
The API reports `scorer_declared`, `scorer_requested`, and `scorer_actual`
separately, so a fallback is visible instead of silent.

**Real controls.** `runtime.resolve()` re-reads `configs/user_settings.json` on
every cycle (no caching) and drives: scorer preference, quantile, sleeve,
trading switch, cost scenario, news backend, and rebalance cadence. The score
cache key includes (scorer, quantile), so a saved setting takes effect at once.
`news_min_confidence` drives the symbol-tab news filter (display-only by design
— it never enters the trading path).

**Rebalance cadence** is session-based and persistent: `should_decide()` anchors
on the last *entry-bearing* decision (`BUY/OBSERVE/REJECT`) and counts distinct
session dates after it. `HOLD` rows are session markers, excluded from the
anchor and written at most once per session; the UI filters them out. Exits are
never gated — a risk control must not wait for a calendar.

**Strategy registry.** 8 entries (3 live, 5 research), each with its measured
verdict, `rule_hash`, evidence numbers and source report. Research-only
strategies are visibly disabled. The picker shows the multiple-testing context
inline: 20 strategies tested → expected max Sharpe by chance **1.07**, gold's
Sharpe **1.79** (`reports/STRATEGY_SWEEP_PROPOSAL.md`).

**Frozen settings** are displayed separately: label barrier, training protocol,
calibration, execution, slippage, costs, kill criteria. Changing them
invalidates the quoted verdict.

---

## 5. API

| endpoint | content |
|---|---|
| `GET /api/state` | legacy full snapshot, unchanged shape |
| `GET /api/overview` | light shell summary |
| `GET /api/strategies` | catalogue + context + frozen + settings |
| `GET/PUT /api/config` | tunables, validated (422 on bad values) |
| `GET /api/symbols` | 20 names with quote, score, coverage counts |
| `GET /api/symbols/{s}` | candles, news, exchange events, decisions, score |
| `POST /api/cycle` | force one evaluation; invalidates score cache |
| `/ws` | now sends the light overview, not the 100 KB blob |

Static assets are served from `/static`.

---

## 6. UI

RTL shell: sidebar with 20 symbols + search, four tabs (assistant / symbol /
portfolio / news), strategy cards with verdict badges, config form with sliders
and frozen-parameter readout, per-symbol candlestick chart (dependency-free SVG,
volume bars, crosshair tooltip, 1M–All ranges), news feed with per-link source
labels, official exchange notices, decision history. Light/dark theme,
responsive, no external CDN dependency.

Colour convention follows the existing project: up = green, down = red.

---

## 7. Known limitation

`catboost` is not installed in this Python environment (the ~100 MB wheel
download repeatedly broke mid-transfer). Therefore:

```
scorer_declared   h3          (models/h3.cbm exists)
scorer_actual     momentum    (catboost missing → score() falls back)
```

This is now **visible** in the UI rather than hidden. The workbench is fully
functional on the momentum baseline. To enable h3, install catboost — no other
change is needed: `scorer.usable()` will pick it up on the next cycle.

The old 67 `h3`-labelled decisions in `paper.db` remain mislabelled; they are
historical rows and were deliberately not rewritten. New rows are correct.

---

## 8. Post-audit fixes (P0/P1), 2026-11-10

A code audit after the first implementation found that several claims above
were optimistic. All five issues were fixed before the commit; nothing here
changes the research conclusions.

| # | issue | fix |
|---|---|---|
| P0 | `should_decide()` counted `session_date > MAX(session_date)` (always 0) and ignored its own `COUNT(DISTINCT …)`. With `rebalance_sessions=10` the gate could **never** open. Worse, a `HOLD` was written every cycle, refreshing `MAX` to today. | Anchor on the last `BUY/OBSERVE/REJECT`; count distinct sessions after it; `HOLD` excluded from the anchor and written at most once per session. UI filters `HOLD` out. |
| P0 | `backfill()` skipped whenever `bars_daily` had ≥10,000 rows, so a partial backfill stuck forever. On a fresh DB `instruments` was empty (lifespan runs before the engine thread), so the lookup failed and the error was swallowed. | Static `INS_CODES` for all 20 real TSETMC codes in `live/config.py`; seed `instruments` before bars; completeness check compares exact `(ins_code,d_even)` pairs; lifespan checks `ok` and reports via `meta.startup` in `/api/overview`. |
| P1 | `cost_scenario` only changed the `decisions.cost` label — fees/P&L used the module constant `COST_SIDE`. | Optional `cost_rt` on `broker.equity/buy/sell`, defaulting to the old constant (backward compatible). Engine passes the saved value; `sell()` uses stored `entry_cost` instead of recomputing at the exit rate. |
| P1 | `news_min_confidence` was read by `resolve()` but consumed by nothing; `symbol_source` was written but never selected; backend `llm` was mislabelled `ticker_context`; forcing `ollama` while it was down raised out of `events.run()` and killed extraction. | Setting now drives the symbol-tab filter (explicit query param still overrides); `symbol_source` surfaced in the feed and UI; backend→source mapping corrected; `extract()` degrades to lexicon instead of raising. |
| P1 | `headlines_for()` joined `events` on `(channel,message_id)` only, so one headline with N events produced N duplicate rows and events of *other* symbols leaked into a symbol's feed, inflating `coverage`/strict/weak counts. | Correlated single-event join, preferring the event tagged with the requested symbol. |

**Also corrected:** `expected_excess = score − 0.5` is a display-only centred
percentile rank with no P&L meaning — the UI column was relabelled accordingly.
`configs/user_settings.json` is now gitignored (runtime state), with
`configs/user_settings.json.example` committed as the template.

**Tests:** `tests/test_live_workbench.py` grew from 24 to **28 passing**, all
hermetic (temp DB/temp parquet). New coverage: gate actually opens after N
sessions, fresh-DB + partial + idempotent backfill, `news_symbols` rebuild,
`events.run()` `symbol_source` with safe ollama fallback, and headline
deduplication. Note `db.connect()` binds its `DB_PATH` default at import time,
so tests pass explicit paths rather than monkeypatching the module constant.
