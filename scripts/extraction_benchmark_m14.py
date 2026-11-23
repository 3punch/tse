"""M12: pre-registered MiniMind vs qwen extraction benchmark.

Pre-registration: reports/M14_EXTRACTION_PREREG.md (written before this file).
No trading code is modified. Raw rows are written for audit but gitignored.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from live import trials
from live.config import UNIVERSE
from live.events import OLLAMA_URL, SYS_PROMPT, match_symbols, trusted_symbol

ROOT = Path(os.environ.get(
    "TSE_ROOT",
    str(Path(__file__).resolve().parent.parent) if "__file__" in globals() else "/app"))
DATA = ROOT / "data" / "processed" / "tg_events.parquet"
PREREG = ROOT / "reports" / "M14_EXTRACTION_PREREG.md"
REPORT = ROOT / "reports" / "M14_extraction_report.md"
RAW = ROOT / "reports" / "m14_extraction_results.jsonl"

REFERENCE = "qwen3.5:4b"
CANDIDATE = "jingyaogong/minimind-3-moe"
N_SAMPLE = 60
SEED = 43
TIMEOUT = 60


def sample_texts() -> pd.DataFrame:
    d = pd.read_parquet(DATA, columns=["timestamp", "channel_name", "text"])
    d = d[d["text"].astype(str).str.len().between(80, 1500)]
    top = d["channel_name"].value_counts().head(10).index
    d = d[d["channel_name"].isin(top)]
    d = d[pd.to_datetime(d["timestamp"], utc=True) >= pd.Timestamp("2025-01-01", tz="UTC")]
    d = d.sort_values(["timestamp", "channel_name", "text"]).reset_index(drop=True)
    return d.sample(n=N_SAMPLE, random_state=SEED).reset_index(drop=True)


def call_model(text: str, model: str) -> dict:
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0, "num_predict": 160},
        "messages": [
            {"role": "system",
             "content": SYS_PROMPT.replace("{tickers}", "، ".join(UNIVERSE))},
            {"role": "user", "content": text[:1500]},
        ],
    }
    t0 = time.monotonic()
    result = {"model": model, "latency_s": None, "json_valid": False,
              "error": "", "relevant": False, "event_type": "",
              "symbol": None, "direction": ""}
    try:
        r = requests.post(f"{OLLAMA_URL}/api/chat", json=payload, timeout=TIMEOUT)
        r.raise_for_status()
        content = (r.json().get("message") or {}).get("content") or ""
        d = json.loads(content)
        result["json_valid"] = True
        result["relevant"] = bool(d.get("relevant"))
        if result["relevant"]:
            sym = d.get("symbol")
            if sym not in UNIVERSE:
                hits = match_symbols(text)
                sym = hits[0] if hits else None
            result["event_type"] = str(d.get("event_type", "other"))
            result["symbol"] = trusted_symbol(text, sym)
            result["direction"] = str(d.get("direction", "neutral"))
    except Exception as e:                                        # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    result["latency_s"] = round(time.monotonic() - t0, 3)
    return result


def agreement(a: dict, b: dict) -> dict:
    both_rel = a["relevant"] and b["relevant"]
    return {
        "relevant_agreement": a["relevant"] == b["relevant"],
        "event_agreement": both_rel and a["event_type"] == b["event_type"],
        "symbol_agreement": a["symbol"] is not None and a["symbol"] == b["symbol"],
        "direction_agreement": both_rel and a["direction"] == b["direction"],
        "exact_agreement": (a["relevant"] == b["relevant"]
                            and a["event_type"] == b["event_type"]
                            and a["symbol"] == b["symbol"]
                            and a["direction"] == b["direction"]),
    }


def rate(rows: list[dict], key: str) -> float:
    return float(np.mean([bool(r[key]) for r in rows])) if rows else 0.0


def main() -> None:
    prereg_hash = hashlib.sha256(PREREG.read_bytes()).hexdigest()
    df = sample_texts()
    sample_hash = hashlib.sha256(
        df["text"].astype(str).str.cat(sep="\n").encode("utf-8")).hexdigest()
    raw_rows = []
    for i, row in df.iterrows():
        print(f"[{i+1}/{len(df)}] calling {REFERENCE} ...", flush=True)
        ref = call_model(str(row["text"]), REFERENCE)
        print(f"[{i+1}/{len(df)}] calling {CANDIDATE} ...", flush=True)
        cand = call_model(str(row["text"]), CANDIDATE)
        agr = agreement(ref, cand)
        raw_rows.append({"i": int(i), "channel": row["channel_name"],
                         "text": str(row["text"])[:300], "ref": ref,
                         "candidate": cand, "agreement": agr})
    RAW.write_text("\n".join(json.dumps(r, ensure_ascii=False)
                             for r in raw_rows) + "\n", encoding="utf-8")

    ref_rows = [r["ref"] for r in raw_rows]
    cand_rows = [r["candidate"] for r in raw_rows]
    agr_rows = [r["agreement"] for r in raw_rows]
    metrics = {
        "samples": len(raw_rows),
        "ref_json_valid": rate(ref_rows, "json_valid"),
        "cand_json_valid": rate(cand_rows, "json_valid"),
        "ref_relevant_rate": rate(ref_rows, "relevant"),
        "cand_relevant_rate": rate(cand_rows, "relevant"),
        "event_agreement": rate(agr_rows, "event_agreement"),
        "symbol_agreement": rate(agr_rows, "symbol_agreement"),
        "direction_agreement": rate(agr_rows, "direction_agreement"),
        "exact_agreement": rate(agr_rows, "exact_agreement"),
        "ref_mean_latency_s": float(np.mean([r["latency_s"] for r in ref_rows])),
        "cand_mean_latency_s": float(np.mean([r["latency_s"] for r in cand_rows])),
    }
    trials.record_trial(
        "M14 MiniMind MoE vs qwen extraction agreement",
        {"reference": REFERENCE, "candidate": CANDIDATE,
         "samples": len(raw_rows), "seed": SEED, "timeout_s": TIMEOUT},
        metrics, source="m14_extraction",
        notes=f"prereg={prereg_hash[:12]} sample={sample_hash[:12]}")

    gate = (metrics["cand_json_valid"] >= 0.95
            and metrics["symbol_agreement"] >= 0.85
            and metrics["event_agreement"] >= 0.75
            and metrics["direction_agreement"] >= 0.85
            and metrics["cand_mean_latency_s"]
            <= 1.5 * metrics["ref_mean_latency_s"])
    verdict = "REVIEW" if gate else "REJECT"
    lines = [
        "# M14 — MiniMind MoE vs qwen extraction",
        "",
        f"Pre-registration sha256: `{prereg_hash}`",
        f"Sample sha256: `{sample_hash}`",
        "",
        f"**Verdict: {verdict}** (REVIEW only, not adoption)",
        "",
        "| metric | value |",
        "|---|---:|",
    ]
    lines += [f"| {k} | {v:.4f} |" if isinstance(v, float)
              else f"| {k} | {v} |" for k, v in metrics.items()]
    lines += ["", "Agreement is not accuracy; qwen is a proxy reference.",
              "No trading decision was changed."]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(REPORT)
    print(verdict)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
