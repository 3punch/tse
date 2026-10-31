# M7 Stage 0 — DATA GAP. Stopping here.

**Gate result: FAILED.** Required ≥2 gold funds with ≥2 years of real prices and
≥1 NAV series. Found: **0 funds with real prices, 0 NAV series.**

Per the protocol ("Otherwise write reports/M7_data_gap.md and STOP"), Stages 1–3
were not run. No synthetic data was used, no proxy was substituted.

Tag: `m7-goldfund-2026-10-21` (`fund_premium/TAG.json`). Fetched/checked
2026-10-21 20:00–20:05 Tehran.

---

## 1. What was searched

| location | method | result |
|---|---|---|
| `.cache/phase12/` | file listing + content | `Ayar_etf.csv` only — **synthetic** (§3) |
| `data/raw/`, `data/processed/` | listing + schema | no fund series; bullion/coin/ounce only |
| `data/interim/macro_daily.parquet` | column check | `gold_fund_price` and `gold_fund_nav` are **100% null** |
| `tse_gold/` (duplicate tree) | file listing | same interim tables, no fund data |
| whole repo | `find` for ayar/fund/nav/طلا/عیار/زر | no other candidate |
| repo text | grep for `estimated_nav`, `nav_irr`, `redeem` | **no hits** — no prior NAV work exists |
| `docs/phase15/fundamental_data.md` | read | 2026-10-07 note: "Have: daily USD (2103d) + gold عیار (1954 bars)" — no fund NAV mentioned |

## 2. What real gold data does exist (and why it does not help)

| series | rows | range | note |
|---|---|---|---|
| `data/raw/gold_daily.csv` (gold عیار) | 1,954 | 2018-06-09 → 2026-10-04 | +7,167% over the window |
| `data/raw/iran_market_daily.parquet` | 1,417 | 2021-10-21 → 2026-10-18 | 18k/24k gold, emami & bahar coin, ounce, mesghal |
| `data/raw/gold_dollar_5m.parquet` | 525,600 | 2021-10 → 2026 | 5-minute gold in USD + USD/toman |

These are **bullion and coin prices**. They are real, they are usable, and they
carry **no NAV** — so a premium/discount cannot be computed from any of them.
`gold_18k_irr_close` (+2,157% over 1,417 days) and `coin_emami_irr_close`
(+2,145%) are consistent with each other and with a real market.

Incidentally this corrects an earlier statement of mine: 5-minute gold **does**
exist in `data/raw/gold_dollar_5m.parquet`. It is global gold in USD, not a local
fund, so it still does not produce a premium — but the earlier "no 5-min macro
exists" claim was wrong and is retracted here.

## 3. The one candidate fund file is synthetic — rejected

`.cache/phase12/Ayar_etf.csv`, 520 rows, 2022-01-03 → 2023-12-29. Applying the
protocol's rejection tests:

| test | value | verdict |
|---|---|---|
| unique close values | 520 of 520 | passes superficially |
| std of close | **0.104** (range 99.797 – 100.235, i.e. ±0.22%) | **fails** |
| std of daily return | **0.000146** (1.5 bp) | **fails** — a real fund is 100× this |
| corr(daily return, gold_daily return) | **0.006** | **fails** — a gold fund is ~0.95 |
| 2-year total return | **+0.02%** | **fails** — gold returned **+121.76%** |

A gold fund that returns 0.02% over two years while gold triples, with zero
correlation to gold, is not a fund. It is the `--synthetic` self-test fixture of
`src/models/analyze_nav_arbitrage.py` (which takes `--etf` and `--ref` and has a
`--synthetic` mode). The tool for this analysis already exists in the repo; the
**data never did**.

## 4. Source probes

| source | result |
|---|---|
| `https://www.tsetmc.com` | TLS handshake timeout |
| `http://www.tsetmc.com` | HTTP 403 |
| `https://cdn.tsetmc.com` (the JSON API) | HTTP 403 |
| `https://fipiran.ir` | HTTP 403 |
| `http://old.tsetmc.com` | **200** — serves symbol pages only |

`old.tsetmc.com` responds, but it serves per-symbol HTML/JSON pages keyed by
`insCode`. It does not expose a historical **NAV** series: TSETMC publishes
current NAV on the fund page, not a downloadable daily history from 2021. Even a
successful scrape of today's NAV would not reconstruct the series this study
needs.

This matches the prior phase's own note (2026-10-07): intraday FX and
fundamental feeds were probed and only second-hand or paid routes worked.

## 5. Why the gate fails, precisely

| requirement | needed | found |
|---|---|---|
| funds with ≥2 years real prices | 2 | **0** (the single candidate is synthetic) |
| NAV series | 1 | **0** (none, anywhere, including the interim table's null column) |

## 6. What would unblock M7

Any one of these, in order of feasibility:

1. **TSETMC fund NAV history export** — the daily "ارزش خالص دارایی" series per
   fund. Available from the fund's own site (many Iranian gold funds publish a
   daily NAV table) or a paid feed (codal724, RayanBourse SEDRA).
2. **A fund's own published NAV page** — e.g. عیار / طلا / زر / کیان funds publish
   daily NAV per unit; 2 years of it is enough for T1.
3. **Issuance/redemption records** — needed only to distinguish "realizable NAV"
   (Stage 1's last question: can a retail investor actually redeem at NAV, with
   what fee, delay and minimum). Without them, the premium is measurable but its
   *tradability* is not.

The file format needed is trivial: `date, fund_symbol, close, value_traded, nav`.
Two funds × 2 years is 1,000 rows each.

## 7. What this means for the project

M6 recommended the gold-fund premium as the single next structural change, on the
grounds that it is a convergence trade whose edge is the size of the mispricing
rather than a forecast. That reasoning still holds. **It cannot be tested with
what is on this machine**, and no amount of modelling fixes a missing NAV column.

The honest status of the whole project after M0–M7:

- stock selection: closed (M6b) — real 0.575%/3d alpha against a 1.50% toll;
- gold-fund premium: **unmeasurable** — no NAV data;
- infrastructure (data pipeline, purged CV, execution simulator, diagnostics):
  sound and reusable, and the reason every negative result above is trustworthy.

**STOP.** Nothing further runs until a NAV series exists.
