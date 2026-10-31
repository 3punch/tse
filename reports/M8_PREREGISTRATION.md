# M8 PRE-REGISTRATION — Persian embeddings at the daily horizon

**Written before any network request, any download, and any embedding computation.**
**sha256 of this file is recorded in the final report header.**

Note on G0: the plan required this file to be committed to git before step 1. `tse_project` has
**zero commits** (77 untracked entries, no tags — verified 2026-10-30). A commit is therefore
impossible without committing the entire tree, which is out of scope. Substituted: this file's
sha256 plus a filesystem timestamp, recorded here and in the report. That is weaker than a commit
(it can be edited after the fact without detection by git) and is stated as such rather than
presented as equivalent.

---

## 1. The question

Does Persian news text carry information about 3-session gold-relative returns **beyond** the 22
price features, and was the sentiment scalar the reason the previous attempt failed?

## 2. Framing, fixed in advance

**This cannot produce a tradeable strategy.** Measured cross-sectional alpha is +0.575% per 3
sessions (t = 4.51) against a 1.50% all-in round trip. Even a 40% IC improvement (0.175 → 0.245)
scales the edge to roughly +0.81% under linear pass-through — still 0.7 pp short, and the universe
itself lost 0.438%/3 sessions to gold.

M8 is a **measurement study**. PASS means "text has signal, cost still dominates". FAIL closes the
text line. Either way the deliverable is knowledge, not profit.

## 3. Locked constants

```
FLOOR            2021-03-01
CEILING          2025-01-01 (exclusive; 2025 already on disk)
CHANNELS         tsepress, twitter_bourse        (the spine, all years)
PAGE_SIZE        20        SLEEP 1.15 s + U(0, 0.35)
CUTOFF           12:15 Asia/Tehran       SESSION 09:00-12:30
TEXT_CAP         1,200 chars (applied identically to 2021-2024 and 2025)
MODEL            intfloat/multilingual-e5-base
                768-d, mean-pool over attention mask, L2-normalised, "passage: " prefix
MAX_LENGTH       384       BATCH 16
PCA              k=8, randomized SVD, seed 42, fit on sessions 0-254 ONLY
LABEL            h=3, +3.0% / -1.5%, ret_vs_gold          (imported from m3_train)
FOLDS            MIN_TRAIN 250, TEST_LEN 60, EMBARGO 2, purge 5   (imported)
CATBOOST         800 iters, GPU, seed 42, reports/phase4_params.json
BOOTSTRAP        block = 5 sessions, 2,000 resamples, seed 42, 90% CI
```

## 4. Model choice, and the pre-registered switch

Primary: `intfloat/multilingual-e5-base`. Rejected: `bge-m3` (1,136 MB fp16 weights against
~2.4 GB free VRAM while another Ollama model is resident), `gte-multilingual-base`
(`trust_remote_code` risk on transformers 5.17), ParsBERT (anisotropic without whitening, an extra
knob on too small a sample), and the cached digikala BERT (fine-tuned on three polarity classes,
so its space collapses onto the sentiment axis that already failed).

**Pre-registered switches, decided now:**
- G3 probe fails (top-1 neighbour topically unrelated in >50% of 200 probes) → switch to `bge-m3`.
- >6 GB VRAM becomes free → promote `bge-m3` to primary, e5 to robustness.
- Median pairwise cosine > 0.90 on 5,000 messages → whiten, or switch to `bge-m3`.
- Final ΔIC within ±0.01 of the threshold → `bge-m3` runs as tie-breaker and its verdict is final.

## 5. Aggregation

**Primary: market level.** Every spine message contributes one vector per session, joined to all 20
symbols. Justification is the measured attribution rate: with `trusted_symbol()` and the 17
unambiguous tickers only 1.29% of the corpus attributes to a symbol, i.e. ~0.5 messages per
symbol-day, so 60-70% of symbol-days would be empty.

**Secondary: symbol-relative** (`emb_sym − emb_market`), joined only where attribution exists.

**Channel centring is the primary specification, not a sensitivity:**
`v' = normalize(v − μ_channel)`, with `μ_channel` computed on the frozen window only. Without it a
positive ΔIC is uninterpretable — the model may have learned which channel posts before good sessions.

**Weights:** `emb_mean` (equal) is the only aggregate entering arm C. `emb_wmean` (log1p(views)+1)
and `emb_top3` are declared diagnostics, so "wrong weighting" cannot explain a null.

**Missingness:** `NaN`, never zero, plus explicit `emb_cov = log1p(n_messages)` and `emb_missing`.

## 6. Point-in-time rule

Decision moment 12:15 Tehran. Each message is assigned to exactly one session — the first session
whose 12:15 cutoff strictly follows its Tehran timestamp.

```python
idx = cutoffs.searchsorted(posted_local, side="right")
usable_on = sessions[idx]
```

This is **tighter** than `m3_news.usable_on` (which maps every message on day T to session T+1 via a
midnight-normalised date, giving up to 27 h of lag where 2.5 h would do) and strictly leak-free: the
cutoff is 15 minutes *before* the decision moment.

## 7. The four arms

| arm | features | question |
|---|---|---|
| A | 22 price | the h3 baseline; must reproduce IC 0.1747 ± 0.002 |
| B | 22 + `news_sent_x_impact_mkt` | the current text representation |
| **C0** | 22 + `emb_cov` + `emb_missing` | **is it only news volume?** mandatory control |
| **C** | 22 + `emb_pc1..8` + controls | the treatment |
| C_sym | 22 + `sym_pc1..8` | secondary |
| C_leak | C with PCA and channel means fit on all rows | the magnitude of the leak |

C0 is not optional. If C and C0 beat A by the same amount, the embeddings added nothing.

## 8. Decision rule — PASS requires all four

1. `ΔIC(C − A) ≥ +0.020`
2. 90% block-bootstrap CI on ΔIC has lower bound **> 0**
3. `IC(C) > IC(A)` in **≥ 3 of 5** calendar years (2022-2026)
4. `ΔIC(C − C0) ≥ +0.010`

**FAIL** if any fails. **UNDECIDED** if `|ΔIC − 0.020| < 0.01` → `bge-m3` tie-breaker, verdict final.

No re-running with a different k, pooling, weighting or aggregation. Those are declared diagnostics
and can only explain a FAIL, never overturn it.

## 9. Power

`n_independent = n_sessions / h`, the project's own convention.

| coverage | sessions | n_indep | SE(IC) | MDE on ΔIC (80%) |
|---|---|---|---|---|
| 12 months (today) | 232 | 77 | 0.115 | ≈ 0.20 |
| after backfill | ~1,076 | 359 | 0.053 | ≈ 0.09 |

**232 sessions cannot distinguish IC 0.15 from 0.25.** This is why the backfill precedes the model.

## 10. The six false positives and their tests

**(a) Embeddings encode the channel.** Logistic regression predicting channel from the 768-d vector
(AUC > 0.9 = channel-dominated); cosine² of each PC with the channel-mean-difference direction
(PC1 > 0.5 = channel); a `channel_only` arm with no text; and the channel-centring already applied.

**(b) PCA fitted on the full sample leaks.** `fit_pca` asserts `max(window_sessions) <= 254`.
`C_leak` is run and the gap `ΔIC_leak − ΔIC_frozen` is published as the leak's magnitude.

**(c) 232 sessions cannot resolve the effect.** Quantified in §9; a 2025-only result is UNPROVEN
regardless of its point estimate.

**(d) The backfilled corpus differs in collection method.** Two channels in all years; text capped
identically; ΔIC reported separately for 2021-2024 and 2025. **A gain in only one period is an
artefact.**

**(e) Temporal drift in the encoder.** Correlation of each PC with the session index; `|ρ| > 0.5`
disqualifies that component.

**(f) The gain is the label horizon, not the news.** Partial IC: regress the OOS probability on the
22 price features, correlate the residual with the PCs.

## 11. The decisive test

```python
def test_future_messages_cannot_change_past_features():
    """Shift every message after cutoff(s) forward 30 days, rebuild the panel.
    The feature row for session s must be bit-identical."""
```

Look-ahead detection by mutation, not by inspection.

## 12. Gates

| gate | condition | failure action |
|---|---|---|
| G0 | this file written before any network request | — (sha256 substituted for a commit) |
| G1 | six completeness checks pass, per channel | fix pagination, do not spend GPU |
| G2 | ≥95% of spine messages carry `usable_on`; province/agency false attributions rejected | stop, panel is wrong |
| G3 | e5 top-1 neighbour topically related in >50% of 200 probes | switch to bge-m3 |
| G4 | ≥95% of spine messages have a stored vector | resume embedding |
| G5 | mutation test passes; PCA window assertion holds | stop |
| G6 | arm A reproduces IC 0.1747 ± 0.002 and AUC 0.607 ± 0.005 | harness differs from h3 — do not compare |
| G7 | the four-part decision rule | publish FAIL plainly |

## 13. What will not be done

- No parameter change after any result is seen.
- No re-running with a different k, pooling, weighting or aggregation.
- No touching `models/h3.cbm`; all M8 models go to `models/m8_{arm}.cbm`.
- No modification of `data/processed/features_stage1.parquet`, `labels.parquet`,
  `configs/frozen_rule.yaml`, or any file under `models/`.
- No regime work, no intraday modelling, no target redefinition. Those are measured-closed.
- `Ayar_etf.csv` not used.
