# Retraction — the wrapper strategy does not survive walk-forward

**The critique was right and I was wrong.** The +5.1%/yr figure for the wrapper
strategy came from choosing the momentum window after seeing the results. Under a
walk-forward, the strategy **loses to gold**.

---

## What was tested

Every year from 2018 to 2026, the window was chosen using **only data up to the
previous 31 December**, then applied blind to that year. Candidates: 20, 40, 60,
120 sessions. Cost 1.0% per switch.

| test year | window chosen | OOS excess vs gold | gold that year |
|---|---|---|---|
| 2018 | 40 | **+57.8%** | +129.5% |
| 2019 | 40 | −7.3% | +42.6% |
| 2020 | 40 | **+45.9%** | +154.7% |
| 2021 | 40 | −3.5% | −1.7% |
| 2022 | 60 | **−24.6%** | +78.0% |
| 2023 | 60 | **−45.1%** | +45.2% |
| 2024 | 40 | +5.9% | +46.9% |
| 2025 | 60 | **−22.1%** | +149.1% |
| 2026 | 60 | **−18.1%** | +74.3% |

**4 positive years, 5 negative. Cumulative: −11.1% against gold over nine years.**

The window selector also flip-flopped (40, 40, 40, 40, 60, 60, 40, 60, 60) — it was
never stable, which is the signature of fitting noise rather than tracking a regime.

## What this retracts

| claim | status |
|---|---|
| "wrapper strategy +5.1%/yr over gold at 0.5% spread" | **retracted** — in-sample window selection |
| "wrapper strategy +2.8%/yr at 1% spread" | **retracted** — same reason |
| "switching beats holding one wrapper" (the +72.7% figure) | **retracted** — same construction |
| "the wrapper is the structure that beats gold" | **not established** |

The only part that survives is the *diagnostic* that the coin premium is a trend
rather than a mean-reverting spread (AR(1) 0.985, value rule never fires). That is
a property of the data, not of a strategy.

## Why I missed it

I did flag it — "I chose 60 after seeing both windows" — but I then reported the
number anyway, with the caveat buried in a section rather than leading with it.
That is exactly the failure mode the M5 protocol was built to prevent, and I
applied the protocol to the stock line but not to the wrapper. The critique is
correct that the fund line and the wrapper line needed the same treatment before
being quoted.

**Methodological lesson, added to the list:** a caveat does not neutralise a
number. If a result depends on a choice made after seeing the data, the number
must not be quoted as a result at all — not even with an asterisk.

## What this changes about the project state

| line | before this test | after |
|---|---|---|
| Stocks | closed | closed |
| Persian / English news | closed | closed |
| Coin (physical) | marginal, break-even 0.5% | unchanged — still marginal |
| Wrapper switch | **+2.8 to +5.1%/yr, "first positive"** | **dead — −11.1% cumulative OOS** |
| IME funds | 15–18× cost coverage | unchanged, but unvalidated (n=15 trades) |

So the project has **no validated positive result**. The IME fund line is the only
open one, and it is open on the strength of an IC measured over 2,994 observations
— not on the strength of a P&L.

## Files

| what | path |
|---|---|
| Walk-forward implementation | inline in this report; `scripts/wrapper_model.py` provides `backtest` and `signal` |
