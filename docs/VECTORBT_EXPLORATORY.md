# vectorbt — exploratory screening only

This project has an **optional**, isolated vectorbt path for fast parameter
screening. It is not part of the reference backtest, the live engine, the paper
order path, or the leaderboard.

## Compatibility

- Project pins: Python 3.11, NumPy 2.2.3, pandas 2.3.3.
- Latest `vectorbt` 1.2.2 requires NumPy >=2.4.6 and pandas >=3.0.3, so it is
  **not compatible** with this project.
- Pinned research extra: `vectorbt==0.28.4` with `plotly<6`.
- Install into a separate environment:

```bash
pip install -r requirements-research.txt
python scripts/vectorbt_scan.py --config configs/vectorbt_scan.example.json
```

## What is represented

- Cross-sectional momentum computed only from close prices available at `t`.
- Explicit shift so the fill happens at `t+1` OPEN.
- Long-only notional sizing and proportional per-side fees.
- Gold (`mesghal`) as the numeraire.
- A reproducible report with library versions, data hashes, period, config,
  seed, assumptions, and `report_sha256`.

## What is not represented

- Halt / resume no-fill.
- Price-limit or lock no-fill.
- Order-book queue position.
- Participation cap and finite liquidity.
- The project's exact slippage formula.
- Shared cash / exact portfolio accounting of the reference backtester.
- Paper-order audit, `rule_hash`, safety gates, or `trading_enabled`.
- Any claim of profitability or validation.

Every run is labelled `EXPLORATORY / UNVALIDATED`.

## Data discipline

Parameter selection uses the training window only. A later window is evaluated
once as `DIAGNOSTIC_ONLY` and never feeds back into selection. No test or OOS
result is used to choose parameters.

## Parity

`research/vectorbt_parity.py` compares a simple strategy with the current
plain-pandas reference backtester and reports timing, cost, and return
differences. It intentionally returns `PARITY_NOT_CLAIMED`: cost compounding and
fill assumptions are not identical, so vectorbt output stays a screening tool.
