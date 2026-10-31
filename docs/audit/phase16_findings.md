# Audit — Phase 16 Findings (validator corruption + data failures)

## 1. CRITICAL: the validator no longer executes

**Evidence:**
```
> python src/models/phase16_validate.py
File "...src\models\phase16_validate.py", line 830
    ("", "    L += [
           ^
SyntaxError: unterminated string literal (detected at line 830)
```
`ast.parse()` on the file raises `SyntaxError at line 830`. The process exits non-zero **before any validation logic runs**.

**Root cause (exact lines):**
`src/models/phase16_validate.py:829-867` contains a botched block insertion. The report-builder list `L` was corrupted by the dev patch scripts:
- L829 `L += [` then L830 `("", "    L += [` — a stray fragment of Python embedded inside a string literal (unterminated).
- L862-867: the intended `## 9. Field semantics` header is broken by a duplicated/orphaned `## 8. Field semantics...` fragment (L866-867) that also leaves an unterminated string.

**Provenance of the corruption:** the repo-root dev scripts `fix_line640.py`, `fix_section8.py`, and `insert_masks.py` perform blind string/line surgery on this file. Their last runs left inconsistent state.

**Severity: CRITICAL.** The Phase-16 integrity gate — the newest component meant to certify pilot data — cannot run. Any downstream "Phase 17" masking step is blocked.

**Reproducible verification (non-destructive):**
```
python -c "import ast; ast.parse(open('src/models/phase16_validate.py',encoding='utf-8').read())"
# -> SyntaxError at line 830
python src/models/phase16_validate.py
# -> SyntaxError; exit != 0
```
Note: the JSON artifact `.cache/phase16/pilot_data_quality.json` still exists from a **pre-corruption run** and reads `verdict=PILOT_DATA_NEEDS_FIX` — so the *last good* verdict is recoverable, but **cannot currently be regenerated**.

## 2. Did the patches suppress failures? — NO (as far as the last good run)

The **criteria constants were NOT loosened**. Verified in `phase16_validate.py:31-40`:
```
MAX_MISSING_CELLS_PCT = 10.0
MAX_BAD_VALUES = 0
MAX_LEVEL_ORDER_VIOL = 0
MAX_STRICT_CROSS_PCT = 1.0
MAX_SYNC_STALE_PCT = 2.0
MAX_SYNC_AGE_P95_S = 60.0
```
The verdict logic (`main()`, L579-602) still appends a `fails[]` entry whenever any criterion is breached and sets `PILOT_DATA_NEEDS_FIX` if `fails` is non-empty. The masks (`masks_for`, L379-393) are **coverage annotations only** — they do not feed back into the `fails` list. So the corruption is a **breakage, not a suppression**. However, because the file cannot run, **we cannot prove it still detects known bad fixtures today** — that is the regression to fix first.

## 3. Known data failures (from last good JSON: `pilot_data_quality.json`)

- **Verdict:** `PILOT_DATA_NEEDS_FIX`
- **failures[]:**
  1. `invalid values (l2 both-empty+neg / tape): l2+tp_qty=5 tape_px=0`
  2. `sync stale>120s for >2% trades on 4 symbol-days`
  3. `sync p95 age >60s on 3 symbol-days`
- **Coverage:** 65 cells; L2 62/65 (missing 4.62%), tape 61/65 (missing 6.15%).
  - L2 missing: `فملی_20230314`, `فولاد_20230314`, `شپنا_20230314`
  - Tape missing: the same 3 + `فولاد_20250311`
  - Market **was open** on all those days → these are source holes, not holidays.
- **Totals:** bad_qty=5, bad_px=0, ts_parse_fail=0, level_order_violations=0, strict_cross_max=0.0651%, structural_zero_rows=15,746, stale_level_drops=1,202, same_event_contradictions=0, l2_events=369,905.
- **Sync problems (source-archive holes):** SYNC-STALE `فولاد_20240611` (and 3 others), refetch-verified on 2/4 cells — endpoint has no pagination.

## 4. Missing artifact

`.cache/phase16/coverage_masks.json` **does not exist**. The report's Section 8 would render "(no masks file: …)" even after the syntax is fixed, unless `write_masks_file()` is run (it is only invoked inside the now-crashing `main()`).

## 5. Recommended fix (do NOT rewrite blindly)

1. Restore `phase16_validate.py` from a pre-patch copy or repair L829-867 by hand: replace the malformed `L += [ ("", "    L += [` block and the duplicated `## 8` fragment with the intended single Section-8 header and masks-table rows. Keep criteria constants unchanged.
2. Re-run `python src/models/phase16_validate.py` and confirm it (a) parses, (b) still prints `VERDICT: PILOT_DATA_NEEDS_FIX` with the same 3 failures, (c) regenerates `coverage_masks.json`.
3. Add a tiny regression test that feeds a known-bad fixture and asserts `NEEDS_FIX` — so future patches cannot silently suppress.
4. Delete the ad-hoc `fix_*.py` / `insert_masks.py` scripts or move them out of the source tree; use `git` diff/revert instead of in-place string surgery.
