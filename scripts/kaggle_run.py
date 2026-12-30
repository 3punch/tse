"""Push and run the TSE news-impact GPU evaluation notebook on Kaggle.

Requires Kaggle CLI credentials (see https://www.kaggle.com/settings/api):
  - ~/.kaggle/kaggle.json  (legacy {"username","key"}), OR
  - ~/.kaggle/access_token / KAGGLE_API_TOKEN (new KGAT_ token), OR
  - `kaggle auth login` (OAuth).

Usage:
    python scripts/kaggle_run.py --mode eval --model qwen3:14b
    python scripts/kaggle_run.py --mode hybrid --model qwen3:14b --limit 250 --import
    python scripts/kaggle_run.py --mode backlog --model qwen3:14b --limit 60 --poll --import
    python scripts/kaggle_run.py --mode forecast --model qwen3:14b --poll --import

Free Kaggle quota: prefer --accelerator NvidiaTeslaP100 when dual-T4 is queued.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOB = ROOT / "kaggle_job"
KIMI_JOB = JOB / "kimi_linear"
DATASET_SLUG = "tse-news-eval"
KERNEL_SLUG = "tse-news-impact-larger-model-gpu-evaluation"
KIMI_KERNEL_SLUG = "tse-kimi-linear-48b-a3b-on-dual-t4"
DB_PATH = ROOT / "runtime_db" / "paper.db"
KAGGLE = [sys.executable, "-m", "kaggle"]
FORECAST_SYMBOLS = ("فولاد", "فملی", "خودرو", "وبملت", "فارس",
                    "شپنا", "مارون", "تاپیکو", "شبندر", "بپاس")


def run(args: list[str], *, check: bool = True, quiet: bool = False) -> str:
    res = subprocess.run(KAGGLE + args, capture_output=True, text=True, check=False)
    if res.returncode and check:
        raise RuntimeError(f"kaggle {' '.join(args)} failed:\n{res.stdout}\n{res.stderr}")
    if not quiet:
        print(res.stdout.strip())
        if res.stderr.strip() and res.returncode:
            print(res.stderr.strip(), file=sys.stderr)
    return res.stdout.strip()


def username() -> str:
    env = os.environ.get("KAGGLE_USERNAME")
    if env:
        return env
    legacy = Path.home() / ".kaggle" / "kaggle.json"
    if legacy.exists():
        try:
            return json.loads(legacy.read_text(encoding="utf-8"))["username"]
        except (OSError, ValueError, KeyError):
            pass
    # New KGAT_ token: infer the owner from any kernel returned by `list -m`.
    out = run(["kernels", "list", "-m", "--format", "json", "--page-size", "1"], quiet=True)
    try:
        rows = json.loads(out)
        if rows and isinstance(rows, list):
            ref = str(rows[0].get("ref") or "")
            return str(rows[0].get("owner") or rows[0].get("author")
                       or rows[0].get("username") or (ref.split("/")[0] if "/" in ref else ""))
    except ValueError:
        pass
    raise RuntimeError("Cannot detect Kaggle username; set KAGGLE_USERNAME or use kaggle.json")


def patch_notebook(mode: str, model: str, limit: int) -> None:
    """Set MODE/MODEL/LIMIT in the notebook's first code cell before pushing."""
    import re
    nb_path = JOB / "news_impact_gpu_eval.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    src = "".join(nb["cells"][1]["source"])
    src = re.sub(r"^MODE = .*$", f"MODE = '{mode}'", src, count=1, flags=re.M)
    src = re.sub(r"^MODEL = .*$", f"MODEL = '{model}'", src, count=1, flags=re.M)
    src = re.sub(r"^LIMIT = .*$", f"LIMIT = {int(limit)}", src, count=1, flags=re.M)
    nb["cells"][1]["source"] = src.splitlines(keepends=True)
    nb_path.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")


def build_forecast_cases(limit: int) -> list[dict]:
    """Build LLM requests using the app's exact forecast prompt and real context."""
    # Match the live Docker mounts so prices/context match what the UI shows.
    os.environ.setdefault("TSE_DB_PATH", str(DB_PATH))
    os.environ.setdefault("TSE_FEATURE_CACHE_DIR", str(ROOT / "runtime_db" / "cache"))
    sys.path.insert(0, str(ROOT))
    from live import forecast as FC

    cases: list[dict] = []
    for sym in FORECAST_SYMBOLS[:max(1, limit)]:
        if sym not in FC.UNIVERSE:
            continue
        ctx = FC.symbol_context(sym)
        req = FC.validate_request({
            "symbol": sym, "horizon": 20, "scenarios": FC.default_scenarios(),
        })
        cases.append({
            "key": FC.request_key(req),
            "symbol": sym,
            "horizon": req["horizon"],
            "as_of": ctx["as_of"],
            "last_price": ctx["last_price"],
            "messages": FC.build_messages(ctx, req),
        })
    return cases


def patch_kimi_notebook(mode: str, limit: int, quant: str = "Q4_K_M") -> None:
    import re

    nb_path = KIMI_JOB / "kimi_linear_gpu.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    src = "".join(nb["cells"][1]["source"])
    src = re.sub(r"^MODE = .*$", f"MODE = '{mode}'", src, count=1, flags=re.M)
    src = re.sub(r"^QUANT = .*$", f"QUANT = '{quant}'", src, count=1, flags=re.M)
    src = re.sub(r"^LIMIT = .*$", f"LIMIT = {int(limit)}", src, count=1, flags=re.M)
    nb["cells"][1]["source"] = src.splitlines(keepends=True)
    nb_path.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")


def ensure_impact_tables(con: sqlite3.Connection) -> None:
    """Create the impact tables when starting from a fresh/rolled-back DB."""
    con.execute("CREATE TABLE IF NOT EXISTS news_impact ("
                "channel TEXT, message_id TEXT, symbol TEXT, source TEXT,"
                "direction TEXT, magnitude REAL, confidence REAL, reason TEXT,"
                "analysis TEXT, model TEXT, created_at TEXT,"
                "PRIMARY KEY (channel, message_id, symbol, source))")
    con.execute("CREATE TABLE IF NOT EXISTS news_impact_run ("
                "channel TEXT, message_id TEXT, source TEXT, analyzed_at TEXT,"
                "n_impacts INTEGER, model TEXT,"
                "PRIMARY KEY (channel, message_id, source))")


def prepare_metadata(user: str, mode: str, model: str, limit: int,
                     forecast_limit: int = 8, kernel: str = "main",
                     quant: str = "Q4_K_M") -> None:
    if kernel == "kimi":
        patch_kimi_notebook(mode, limit, quant)
    else:
        patch_notebook(mode, model, limit)
    dmeta = JOB / "dataset" / "dataset-metadata.json"
    kmeta = JOB / "kernel-metadata.json"
    ds = json.loads(dmeta.read_text(encoding="utf-8"))
    ds["id"] = f"{user}/{DATASET_SLUG}"
    dmeta.write_text(json.dumps(ds, ensure_ascii=False, indent=2), encoding="utf-8")
    km = json.loads(kmeta.read_text(encoding="utf-8"))
    km["id"] = f"{user}/{KERNEL_SLUG}"
    km["dataset_sources"] = [f"{user}/{DATASET_SLUG}"]
    kmeta.write_text(json.dumps(km, ensure_ascii=False, indent=2), encoding="utf-8")

    files = [{"name": "eval_headlines.json"}, {"name": "config.json"}]
    if mode in ("forecast", "hybrid"):
        cases = build_forecast_cases(forecast_limit)
        (JOB / "dataset" / "forecast_cases.json").write_text(
            json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        files.append({"name": "forecast_cases.json"})
        print(f"Prepared forecast_cases.json with {len(cases)} symbol scenarios")
    else:
        stale = JOB / "dataset" / "forecast_cases.json"
        if stale.exists():
            stale.unlink()

    # Backlog mode needs the pending headlines inside the dataset.
    backlog = JOB / "dataset" / "backlog.json"
    if mode in ("backlog", "hybrid") and not backlog.exists():
        con = sqlite3.connect(str(DB_PATH))
        ensure_impact_tables(con)
        rows = con.execute(
            "SELECT n.channel, n.message_id, n.text FROM news_raw n"
            " WHERE (EXISTS (SELECT 1 FROM events e"
            "   WHERE e.channel=n.channel AND e.message_id=n.message_id)"
            "   OR EXISTS (SELECT 1 FROM news_symbols ns"
            "   WHERE ns.channel=n.channel AND ns.message_id=n.message_id))"
            " AND NOT EXISTS (SELECT 1 FROM news_impact_run r"
            "   WHERE r.channel=n.channel AND r.message_id=n.message_id"
            "   AND r.source IN ('model','lexicon'))"
            " ORDER BY n.id DESC" + (" LIMIT " + str(max(1, int(limit))) if limit else "")
        ).fetchall()
        con.close()
        payload = [{"channel": c, "message_id": m, "text": t} for c, m, t in rows]
        backlog.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"Prepared backlog.json with {len(payload)} headlines")
    elif mode not in ("backlog", "hybrid") and backlog.exists():
        backlog.unlink()

    if mode in ("backlog", "hybrid") and backlog.exists():
        files.append({"name": "backlog.json"})
    ds["files"] = files
    dmeta.write_text(json.dumps(ds, ensure_ascii=False, indent=2), encoding="utf-8")


def push_dataset(user: str, *, exist_ok: bool) -> None:
    slug = f"{user}/{DATASET_SLUG}"
    cmd = ["datasets", "version", "-p", str(JOB / "dataset"), "-m", "refresh"] if exist_ok \
        else ["datasets", "create", "-p", str(JOB / "dataset")]
    try:
        run(cmd)
    except RuntimeError as exc:
        msg = str(exc).lower()
        if "already exists" in msg or "already in use" in msg:
            run(["datasets", "version", "-p", str(JOB / "dataset"), "-m", "refresh"])
        else:
            raise


def poll_kernel(slug: str, timeout: int = 11 * 3600) -> str:
    start = time.time()
    misses = 0
    while time.time() - start < timeout:
        try:
            status = run(["kernels", "status", slug], quiet=True).lower()
            misses = 0
        except RuntimeError as exc:
            # Kaggle's API occasionally drops the TLS connection while queued.
            misses += 1
            print(f"[{int(time.time() - start)}s] status poll failed ({misses}): "
                  f"{str(exc).splitlines()[-1][:140]}", flush=True)
            time.sleep(min(60, 15 * misses))
            continue
        if any(s in status for s in ("complete", "error", "failed", "cancelled",
                                     "cancel_acknowledged")):
            print("Kernel status:", status)
            return status
        if "running" in status or "queued" in status:
            print(f"[{int(time.time() - start)}s] {status}", flush=True)
        time.sleep(60)
    raise TimeoutError("Kernel did not finish within the timeout")


def import_backlog(out_dir: Path, model: str) -> None:
    preds_path = out_dir / "predictions.json"
    if not preds_path.exists():
        print("No predictions.json to import")
        return
    preds = json.loads(preds_path.read_text(encoding="utf-8"))
    # Use the canonical 'model' source so the app's SOURCES filter (pending
    # count, auto worker, single-headline view) sees imported results; keep
    # Kaggle provenance in the model column instead.
    src = "model"
    provenance = "kaggle/" + model
    con = sqlite3.connect(str(DB_PATH))
    ensure_impact_tables(con)
    n = 0
    backlog = JOB / "dataset" / "backlog.json"
    by_mid = {}
    if backlog.exists():
        for r in json.loads(backlog.read_text(encoding="utf-8")):
            by_mid[str(r["message_id"])] = r["channel"]
    for key, impacts in preds.items():
        channel = by_mid.get(str(key), "")
        if not channel:
            continue
        con.execute("DELETE FROM news_impact WHERE channel=? AND message_id=? AND source=?",
                    (channel, key, src))
        for x in impacts:
            con.execute("INSERT OR REPLACE INTO news_impact"
                        " (channel,message_id,symbol,source,direction,magnitude,"
                        " confidence,reason,analysis,model)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (channel, key, x["symbol"], src, x["direction"],
                         x.get("magnitude", 0.5), x.get("confidence", 0.5),
                         x.get("reason", ""), x.get("analysis", ""), provenance))
            n += 1
        con.execute("INSERT OR REPLACE INTO news_impact_run"
                    " (channel,message_id,source,n_impacts,model) VALUES (?,?,?,?,?)",
                    (channel, key, src, len(impacts), provenance))
    con.commit()
    con.close()
    print(f"Imported {n} impacts from {len(preds)} headlines with source={src}, model={provenance}")


def import_forecast(out_dir: Path, model: str) -> None:
    """Store raw powerful-model forecast outputs for the local app's cache."""
    path = out_dir / "forecast_results.json"
    if not path.exists():
        print("No forecast_results.json to import")
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        print("forecast_results.json is not an object")
        return
    con = sqlite3.connect(str(DB_PATH))
    con.execute("CREATE TABLE IF NOT EXISTS kaggle_forecast ("
                "key TEXT PRIMARY KEY, model TEXT, symbol TEXT, horizon INTEGER,"
                " as_of TEXT, last_price REAL, raw TEXT,"
                " created_at TEXT DEFAULT (datetime('now','localtime')))")
    n = 0
    for key, item in data.items():
        if not isinstance(item, dict) or not str(item.get("raw") or "").strip():
            continue
        con.execute("INSERT OR REPLACE INTO kaggle_forecast"
                    " (key, model, symbol, horizon, as_of, last_price, raw)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (str(key), str(item.get("model") or model),
                     str(item.get("symbol") or ""), item.get("horizon"),
                     str(item.get("as_of") or ""), item.get("last_price"),
                     str(item["raw"])))
        n += 1
    con.commit()
    con.close()
    print(f"Imported {n} Kaggle forecast results with model={model}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("eval", "backlog", "forecast", "hybrid"),
                    default="eval")
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--limit", type=int, default=0,
                    help="max news headlines to process (0 = all)")
    ap.add_argument("--forecast-limit", type=int, default=8,
                    help="number of symbols for forecast cases")
    ap.add_argument("--kernel", choices=("main", "kimi"), default="main",
                    help="main = qwen3:14b, kimi = Kimi-Linear-48B-A3B on dual T4")
    ap.add_argument("--quant", default="Q4_K_M", help="Kimi GGUF quantization")
    ap.add_argument("--dataset-exists", action="store_true")
    ap.add_argument("--import", dest="do_import", action="store_true",
                    help="import results into local news_impact / kaggle_forecast")
    ap.add_argument("--poll", action="store_true", help="wait for kernel completion")
    ap.add_argument("--poll-timeout", type=int, default=7200,
                    help="seconds to wait for kernel completion (default 7200)")
    ap.add_argument("--accelerator", default=os.environ.get(
        "KAGGLE_ACCELERATOR", "NvidiaTeslaT4"),
        help="Kaggle GPU shape (NvidiaTeslaT4 or NvidiaTeslaP100)")
    ap.add_argument("--dry-run", action="store_true",
                    help="only prepare dataset/metadata without calling Kaggle")
    args = ap.parse_args()

    user = username()
    prepare_metadata(user, args.mode, args.model, args.limit, args.forecast_limit,
                     args.kernel, args.quant)
    print(f"Kaggle user: {user}, kernel: {args.kernel}, mode: {args.mode}, model: {args.model}")
    if args.dry_run:
        return
    push_dataset(user, exist_ok=args.dataset_exists or args.kernel == "kimi")
    job_dir = KIMI_JOB if args.kernel == "kimi" else JOB
    slug_name = KIMI_KERNEL_SLUG if args.kernel == "kimi" else KERNEL_SLUG
    run(["kernels", "push", "-p", str(job_dir), "--accelerator", args.accelerator])
    slug = f"{user}/{slug_name}"
    print(f"Pushed {slug} ({args.accelerator})")
    if args.poll:
        poll_kernel(slug, timeout=args.poll_timeout)
        out = ROOT / ("kaggle_output_kimi" if args.kernel == "kimi" else "kaggle_output")
        out.mkdir(exist_ok=True)
        run(["kernels", "output", slug, "-p", str(out)])
        print("Outputs in", out)
        if args.do_import:
            if args.mode in ("backlog", "hybrid"):
                import_backlog(out, args.model)
            if args.mode in ("forecast", "hybrid"):
                import_forecast(out, args.model)


if __name__ == "__main__":
    main()
