"""Run the tradability-filtered evaluation and dump every table the report needs.

    python -m scripts.ime_tradability.run

Writes CSV tables into `reports/ime_tradability/` and prints the headline blocks.
No parameter here is a free choice: every value comes from the pre-registration.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import evaluate as ev
from . import sessions as sess
from . import tradability as trad

OUT = Path("reports/ime_tradability")
PRIMARY = {"variant": "primary", "thresh": 0.02, "cost": "base"}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    print("=" * 78)
    print("IME GOLD-FUND PREMIUM — TRADABILITY-FILTERED EVALUATION")
    print("=" * 78)

    # ---- inventory -------------------------------------------------------
    raw = sess.load_raw(".")
    verdicts = sess.verify_calendar(raw)
    d = sess.apply_calendar(raw, verdicts)
    d = sess.attach_reference(d, ".")

    print("\n[1] CALENDAR VERIFICATION (rule 5)")
    print(verdicts["verdict"].value_counts().to_string())
    print(f"  funds in panel after exclusion: {d['fund'].nunique()}")

    s = sess.sessions_summary(d)
    print(f"  sessions per fund: min {s['sessions'].min()}  median {int(s['sessions'].median())}  max {s['sessions'].max()}")
    s.to_csv(OUT / "sessions.csv")

    # ---- reproduce the 8.4% claim ---------------------------------------
    print("\n[2] REPRODUCTION OF THE 8.4% CLAIM (KEY_NUMBERS.md:116)")
    rep = trad.reproduce_claim(raw, horizon=ev.HORIZON)
    print(rep[["universe", "funds", "rows", "window", "cells", "clean", "share_pct"]]
          .to_string(index=False))
    rep.to_csv(OUT / "reproduce_claim.csv", index=False)
    hit = rep[(rep["clean"] == 249) | (rep["cells"] == 2947)]
    print(f"  definitions producing 249 or 2,947: {len(hit)}")

    # ---- tradability shares ---------------------------------------------
    panel, _ = ev.build_panel(".")
    pf = trad.tradable_share_by_session(ev.panel_to_frame(panel), ev.HORIZON)
    print("\n[3] TRADABLE SHARE AFTER THE SAT-WED FILTER")
    print(f"  fund-sessions            : {int(pf['sessions'].sum()):,}")
    print(f"  tradable at t+1          : {int(pf['tradable_t1'].sum()):,} ({pf['tradable_t1'].sum()/pf['sessions'].sum():.1%})")
    print(f"  tradable over t+1..t+5   : {int(pf['tradable_window'].sum()):,} ({pf['tradable_window'].sum()/pf['sessions'].sum():.1%})")
    pf.to_csv(OUT / "tradable_share.csv")

    # ---- main table ------------------------------------------------------
    print("\n[4] MAIN TABLE — net per trade, both cost cases")
    table, _, _, tr_primary = ev.evaluate(".")
    show = table.copy()
    for c in ("mean_net", "lo", "hi"):
        show[c] = (show[c] * 100).round(2)
    print(show[["variant", "thresh", "cost", "n", "mean_net", "lo", "hi",
                "t_clustered", "t_naive", "p_random", "clusters"]].to_string(index=False))
    table.to_csv(OUT / "main_table.csv", index=False)

    # ---- primary cell detail --------------------------------------------
    print("\n[5] PRIMARY CELL (primary / 2% / base) — detail")
    net = tr_primary["excess"].to_numpy() - ev.COST_BASE
    st = ev.date_clustered(net, tr_primary["entry_date"].to_numpy())
    print(f"  trades {st['n']}  clusters {st['clusters']}  mean net {st['mean']:+.4%}  "
          f"CI [{st['lo']:+.4%}, {st['hi']:+.4%}]  t {st['t']:+.2f}")

    print("\n  per fund:")
    print(ev.per_fund(tr_primary, ev.COST_BASE).to_string(index=False))
    ev.per_fund(tr_primary, ev.COST_BASE).to_csv(OUT / "per_fund.csv", index=False)

    print("\n  halves:")
    print(ev.halves(tr_primary, ev.COST_BASE).to_string(index=False))
    ev.halves(tr_primary, ev.COST_BASE).to_csv(OUT / "halves.csv", index=False)

    print("\n  lotus (calendar_verified=False) split:")
    lot = tr_primary[tr_primary["fund"] == "ime_fund_lotus"]
    if len(lot):
        nl = lot["excess"].to_numpy() - ev.COST_BASE
        print(f"    n {len(lot)}  mean net {nl.mean():+.4%}")
    else:
        print("    no lotus trades")

    # ---- lag sweep -------------------------------------------------------
    print("\n[6] LAG SWEEP — is the result produced by a reference-timing artefact?")
    sweep = []
    for lag in (-1, 0, 1):
        p2, _ = ev.build_panel(".", ref_lag=lag)
        t2 = ev.collect_trades(p2, 0.02, "primary")
        if len(t2) == 0:
            sweep.append({"ref_lag": lag, "n": 0, "mean_net": np.nan})
            continue
        n2 = t2["excess"].to_numpy() - ev.COST_BASE
        sweep.append({"ref_lag": lag, "n": len(t2), "mean_net": n2.mean(),
                      "t": ev.date_clustered(n2, t2["entry_date"].to_numpy())["t"]})
    sw = pd.DataFrame(sweep)
    print(sw.assign(mean_net=lambda x: (x["mean_net"] * 100).round(2)).to_string(index=False))
    sw.to_csv(OUT / "lag_sweep.csv", index=False)

    # ---- verdict ---------------------------------------------------------
    cell = table[table["primary_cell"]].iloc[0]
    n_ok = int(cell["n"]) >= 30
    pos = bool(cell["mean_net"] > 0)
    ci_ok = bool(cell["lo"] > 0)
    p_ok = bool(cell["p_random"] < 0.05) if np.isfinite(cell["p_random"]) else False
    halves_ok = bool((ev.halves(tr_primary, ev.COST_BASE)["mean_net"] > 0).all())

    if not n_ok:
        verdict = "INCONCLUSIVE"
        reason = f"only {int(cell['n'])} independent trades (< 30)"
    elif pos and ci_ok and p_ok and halves_ok:
        verdict = "NOT REFUTED"
        reason = "all five criteria met; capacity and spread remain unmeasurable"
    else:
        verdict = "NOT CONFIRMED"
        fails = [nm for nm, ok in (("mean>0", pos), ("CI lo>0", ci_ok),
                                   ("p<0.05", p_ok), ("both halves>0", halves_ok)) if not ok]
        reason = "failed: " + ", ".join(fails)

    print("\n[7] VERDICT")
    print(f"  {verdict} — {reason}")
    print(f"  n={int(cell['n'])}  mean_net={cell['mean_net']:+.4%}  "
          f"lo={cell['lo']:+.4%}  p_random={cell['p_random']:.3f}")

    (OUT / "verdict.json").write_text(json.dumps({
        "verdict": verdict, "reason": reason,
        "n": int(cell["n"]), "mean_net": float(cell["mean_net"]),
        "lo": float(cell["lo"]), "hi": float(cell["hi"]),
        "p_random": float(cell["p_random"]) if np.isfinite(cell["p_random"]) else None,
        "t_clustered": float(cell["t_clustered"]) if np.isfinite(cell["t_clustered"]) else None,
        "t_naive": float(cell["t_naive"]) if np.isfinite(cell["t_naive"]) else None,
        "clusters": int(cell["clusters"]),
    }, indent=2))
    print(f"\ntables written to {OUT}/")


if __name__ == "__main__":
    main()
