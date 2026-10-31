# Audit — Current State of the TSE-DataEngine Project

**Audit date:** 2026-02-10
**Auditor:** Read-only evidence-based inspection (no source/data modified)
**Workspace:** `c:\Users\goatt\OneDrive\Desktop\tse_project`

---

## 0. Headline corrections (must read first)

| Earlier claim | Audit finding | Evidence |
|---|---|---|
| "Thai stock market (SET / TSE)" | **WRONG.** The project targets the **Iranian market — Tehran Stock Exchange (TSETMC / TSE = Tehran)**, Persian-language news, IRR currency, Jalali calendar. | `src/data_processing/news_integration.py:69` `TEHRAN_TZ = "Asia/Tehran"`; `.cache/phase8/dataset_1d.parquet` symbols are Persian tickers (`خودرو`, `شستا`, `فولاد`, `فملی`, `وبملت`, …); `docs/phase15/*` reference TSETMC, Jalali, IRR. |
| "Phase 16 validator detects failures; patches applied" | The validator is now **BROKEN — it does not run at all** (SyntaxError at line 830). The patches (`fix_line640.py`, `fix_section8.py`, `insert_masks.py`) corrupted the file. | `python src/models/phase16_validate.py` → `SyntaxError: unterminated string literal (detected at line 830)`. See `phase16_findings.md`. |
| "Phase 14 found alpha" | Phase 14's own verdict is **"NO DEPLOYABLE ALPHA FOUND IN CURRENT DATA."** Best track is Class E (overfit, 93–97% drawdown, single-year dependent). | `docs/phase14/FINAL_VERDICT.md`, `validation_report.md`. |

---

## 1. What the project actually is

A phased research pipeline for **daily Iranian equities** (20 fixed tickers, ~2021–2026 OHLCV) that:
- builds microstructure-proxy features from resampled 5-min bars (Phase 8),
- runs supervised models and a walk-forward battery (Phases 4–6, 8, 10–13),
- runs a 9-track alpha battery with an integrity gate (Phase 14),
- pilots Level-2 order-book + trade-tape acquisition and validation (Phase 15–16),
- ingests Persian Telegram news for sentiment (news_integration).

**Maturity:** research prototype, **not production**. No tests, no CI, no packaging, git has no commits, and the newest component (Phase 16 validator) is currently non-executable.

---

## 2. Component inventory & status

| Phase | Purpose | Source file(s) | Executed? | Artifacts | Verdict |
|---|---|---|---|---|---|
| 4 | Feature benchmark (GPU ablations) | `phase4_benchmark.py` | Yes (log) | `phase4_run.err` | Ran; 60.21% DA |
| 5 | 1h benchmark (GBDT/TabPFN) | `phase5_benchmark_1h.py` | Yes (log) | `phase5_*.err` | Ran; TabPFN ablation "skipped by flag" |
| 6 | Daily/1h strategy | `phase6_daily_strategy.py` | Yes (log) | `phase6_run.err` | Ran on **2025-only** merged data (3237 bars) |
| 8 | Daily dataset + micro features | `src/data_processing/phase8_dataset.py` | Yes | `.cache/phase8/dataset_1d.parquet` | Feeds Phase 14 |
| 9 | Risk metrics | `phase9_risk.py` | library | — | Utility |
| 10 | Walk-forward 2022–2025 | `phase10_walkforward.py` | Unclear (no log) | — | **No run artifact found** |
| 11 | Swing labels + audit | `phase11_audit.py`, `phase11_swing.py` | Unclear | — | **No run artifact** |
| 12 | Multi-asset fusion | `phase12_data.py`, `phase12_multiasset.py` | Partial | `.cache/phase12/*.csv` | gold/usd CSVs owned |
| 13 | RL (PPO) + tabular | `phase13_*.py` (7 files) | Unclear | — | Audit doc exists, no run artifacts |
| 14 | 9-track alpha battery + gate | `phase14_*.py` (13 tracks) | **Yes** | `.cache/phase14/track*/…`, `docs/phase14/*` | Executed; verdict = REJECT |
| 15 | Data-source survey | docs only | N/A | `docs/phase15/*` | Recommendation only |
| 16 | L2/tape crawl + validate | `phase16_*.py` (14 files) | Crawl yes; **validate broken** | `.cache/phase16/*`, `docs/phase16/pilot_data_quality.md` | **Validator SyntaxError** |
| — | News sentiment | `src/data_processing/news_integration.py` | Yes | `.cache/news_*` | 733k rows ingested, 14.6% category-matched |

See `phase_execution_matrix.csv` for the machine-readable version.

---

## 3. Data actually present (measured)

- **Phase 8 daily dataset** (`.cache/phase8/dataset_1d.parquet`): 21,072 rows × 39 cols, **20 symbols**, `2021-05-02 → 2026-09-22`. Rows/year: 2021=2,724; 2022=4,221; 2023=4,314; 2024=4,124; 2025=4,001; 2026=1,688. This is the single input to Phase 14 (`phase14_common.load_tse`).
- **Phase 6/8 news-merged 5-min** (`merged_stock_news_1d.parquet`): 3,237 rows, **2025-02-09 → 2025-12-30** (Phase 6 ran on ~10 months only).
- **News** (`.cache/news_integration_stats.json`): 733,608 rows ingested, date window **2025-01-01 → 2025-12-31**, 104,989 scored, **category match_ratio = 14.6%**; 12,251 parquet files.
- **Gold/USD** (`.cache/phase12/`): `gold_real.csv` 1,954 rows (2018-06-09→2026-10-04); `usd_real.csv` 2,103 rows (2021→2026). These are **price proxies, not NAV** — no Ayar ETF file and no NAV series exist in the cache.
- **Phase 16 L2/tape** (`.cache/phase16/`): 62/65 L2 files, 61/65 tape files populated (raw parquet).

---

## 4. Integrity posture (summary of deeper files)

- **Look-ahead in targets:** targets use `shift(-h)` (forward) — correct for labels — BUT the Phase-14 **backtest itself** re-derives forward returns (`phase14_trackA_xsec.py:77` `fwd = px.pct_change(5).shift(-5)`) and feeds them into `topk_backtest`. In that helper (`phase14_common.py:83-101`) each rebalance reads `fwd_ret.loc[d0:].iloc[1:hold+1]`. Because `fwd_ret` is a **5-day-forward return already aligned to `d0`**, taking a slice of future rows and averaging can double-count/overlap forward windows relative to a true daily-hold simulation. **Flagged as a methodology risk requiring a trade-level audit** (Phase 14's own validation_report.md lists "accounting — VERIFY").
- **Train/test separation:** Phase 8 uses a clean chronological split (`TRAIN_END=2024-06-30`, `VALID_END=2024-12-31`, `TEST=2025`; post-2025 dropped). Phase 14 uses expanding-window walk-forward (`wf_scores`: train = years Y-2,Y-1; test = Y). No `train_test_split`/`shuffle` in the model paths. **No random temporal split found.**
- **Survivorship:** Phase 14 validation flags **"fixed 20-ticker universe, delisted excluded"** — survivorship bias present and acknowledged.
- **News alignment:** news is `ceil`'d to the next 5-min boundary and joined with `minutes_since_news >= 0`-style logic — designed to avoid look-ahead. Reasonable, but see data-lineage for the weak symbol↔category mapping (14.6%).
- **Costs:** Phase 14 applies TSE fees + slippage on every rebalance and ships a cost-sensitivity sweep. Honest and present.

---

## 5. Severity-ranked findings

| # | Finding | Severity | Where |
|---|---|---|---|
| 1 | **Phase 16 validator is non-executable** (SyntaxError L830) — the newest integrity gate cannot run; patches broke it | **Critical** | `phase16_validate.py:829-867` |
| 2 | **No deployable alpha**; best tracks are Class E with 93–97% MaxDD and single-year dependence | High | `docs/phase14/FINAL_VERDICT.md` |
| 3 | Phase-14 backtest uses forward returns inside the simulator (accounting VERIFY) | High | `phase14_common.py:74-106`, `phase14_trackA_xsec.py:77` |
| 4 | Survivorship: fixed 20-ticker universe, delisted excluded | Medium-High | `docs/phase14/validation_report.md` |
| 5 | Phase 16 pilot has genuine data failures (missing cells, sync holes) + no `coverage_masks.json` present | Medium | `.cache/phase16/pilot_data_quality.json` |
| 6 | News↔symbol mapping only 14.6% category-matched; weak for signal use | Medium | `.cache/news_integration_stats.json` |
| 7 | Phases 10/11/13 have no execution artifacts (implemented ≠ executed) | Medium | see matrix |
| 8 | No tests/CI/packaging; git has zero commits; dev-only patch scripts left in repo root | Low-Medium | repo root |

---

## 6. Reproducibility verdict

The project is **partially reproducible**: Phases 4–6, 8, 14 produced artifacts that can be re-derived from cached parquet. Phases 10/11/13 are code-only. Phase 16 is currently **not reproducible via the validator** because the validator crashes. No claim of production-readiness is supported.

