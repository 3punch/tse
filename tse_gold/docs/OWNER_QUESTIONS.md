# Questions for the data owner

Please answer these in one reply. Items 1–3 block the next data-cleaning step (BLUEPRINT §8.1).

1. **Corporate actions.** Do you have a dividend, split, or rights-issue calendar for the 20 symbols, or an adjusted-price series? Without one, the 22 extreme opening gaps (more than 0.6x or below 0.6x / above 1.6x the prior close) cannot be classified. Are they real events, data errors, or both?

2. **Gold series.** Which gold series is the vehicle you would actually hold: `gold_daily.csv` (daily, rial, no flat runs), or the intraday `gold_usd_5m` / `gold_dollar_5m` series? Their daily returns correlate at only 0.16, so one of them is probably wrong or measures something different. Which trading hours apply to your gold vehicle?

3. **Total market index.** Only the equal-weight index exists in the data. Do you have the total (cap-weighted) TSE index as 5-minute or daily bars?

4. **Traded value.** The bars have volume but no traded-value column. May I approximate value as volume × typical price (flagged `value_is_approx = true`)?

5. **Band limits and reference prices.** Do you have the published maximum and minimum allowed prices per symbol per day? If not, I will reconstruct them from the previous close using the band in `configs/band_overrides.csv`.

6. **Listing dates and universe.** Please confirm the 20 symbols in `configs/universe.yaml` and their listing dates. The data starts 2021-03-27 for most symbols; میدکو starts 2021-07-07.

7. **Telegram sentiment.** Who or what produced the `sentiment` column in the Telegram parquet files, and when? If a model scored messages, was it run before or after the prices it might predict?
