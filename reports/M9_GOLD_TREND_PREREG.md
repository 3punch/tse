# M9 pre-registration — gold-trend timing (written before any test)

**Written:** 2026-11-18, before any new computation on the gold series.
**Body sha256 before the next line:** `afaff0e7ea93dc73dc3b8167e70da77afa2b62cd049826c1d90f103fd0c98298`
**Status:** FROZEN. This is a NEW research line, not a tweak of the closed
20-stock selection search. The owner explicitly reopened research on
2026-11-18; this file supersedes `docs/RESEARCH_STOP_RULE.md` only for M9.

## 1. Question

Can a low-turnover rule that times exposure to **gold itself** beat simply
holding gold, net of the project's real cost assumption?

This is different from every prior attempt: those selected *stocks* inside a
universe that lost to gold. M9 asks whether being temporarily out of gold
during sustained downtrends adds value. It uses no stock data and no model
trained on the 20-name panel.

## 2. Data — fixed

| input | file | notes |
|---|---|---|
| gold daily IRR | `data/raw/gold_daily.csv`, columns `date`,`gold_irr` | 1,954 rows, 2018-06-09 → 2026-10-04 |

Two evaluation windows, both fixed now:

- **FULL**: all rows above.
- **OOS-2025**: rows with `date >= 2025-01-01` (already on disk before this
  pre-registration; not used in choosing the rule).

No other series, no external download, no re-sourcing.

## 3. Rule — fixed, no sweep for the primary arm

At the close of session `t`, compute:

```
trend_t = log(gold_t / gold_{t-60})
```

- if `trend_t > 0`: hold **100% gold** from open `t+1`;
- else: hold **100% cash** (nominal IRR return = 0) from open `t+1`;
- switch only when the state changes; a new signal does not create a trade.

Execution price is the close of `t` for simulation simplicity, disclosed as a
limitation (the stock league uses open `t+1`); no look-ahead is introduced
because the signal uses data through `t`.

**Warm-up:** for the first `lookback` sessions the signal is undefined; hold
gold (no state change). No rule is fitted during warm-up.

**Cost:** each state change costs `cost_rt/2 = 0.625%` (half on exit, half on
entry), so a full gold→cash→gold cycle costs exactly 1.25%, matching
`configs/frozen_rule.yaml`. There is no leverage and no shorting.

**Primary arm:** `trend60`. Two diagnostics (`trend120`, `trend200`) are
declared now and may be reported but **cannot** be adopted unless they also
pass the gate and survive a Bonferroni adjustment for 3 comparisons.

## 4. Metrics and accept gate — fixed

| metric | definition |
|---|---|
| `terminal_gold_wealth` | ending portfolio value divided by gold buy-and-hold |
| `cagr_vs_gold` | annualised relative CAGR, 240 sessions/yr |
| `max_drawdown` | worst drawdown of portfolio/gold ratio |
| `switches_per_year` | state changes per 240 sessions |
| OOS-2025 | same metrics on the 2025+ slice |

**PASS requires ALL:**

1. `cagr_vs_gold > +0.02` in FULL and in OOS-2025;
2. `max_drawdown > -0.20` in FULL;
3. `switches_per_year < 12` in FULL;
4. every trial, including diagnostics, is appended to
   `reports/trial_registry.jsonl`.

FAIL means the line is closed and no parameter sweep is permitted afterwards.
A positive number that fails any criterion is reported as noise, not a find.

## 5. Why this can fail

Gold rose 83%/yr in the project's headline window. Being out of gold even for
a few sustained corrections may cost more than the avoided drawdown saves.
Trend following lags turning points; a 60-day signal may enter late and exit
late. Cash earns zero nominal while gold has been in a secular bull market.
These are expected failure modes, not excuses after the fact.

## 6. Relation to the trial registry

The registry already holds 200 trials from the closed stock search. M9 adds
its own rows with `source="m9_gold_trend"`. The old trials stay in the log;
they are not deleted to make the new result look cleaner.
