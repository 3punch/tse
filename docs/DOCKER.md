# Docker Compose — three-service setup

The stack has three services:

| service | role | network |
|---|---|---|
| `web` | FastAPI workbench on `http://localhost:8000` | `frontend` (internal) + `egress` |
| `ollama` | local `qwen3.5:4b` used for news event extraction | `frontend` only |
| `sandbox` | HTTP wrapper around the restricted-subprocess runner | `frontend` only, no published port |

The web port is published on `127.0.0.1` by default. The API has no
authentication, so do not expose it on a LAN address unless an authenticated
reverse proxy is in front of it. To override deliberately:

```bash
BIND_HOST=0.0.0.0 docker compose up -d web
```

`frontend` is an **internal** bridge: no container on it can reach the internet.
`web` alone joins `egress` because the market-data collector fetches public
TSETMC pages. The sandbox container additionally runs with `cap_drop: ALL`,
a read-only root filesystem, 512 MB memory, 1 CPU and 64 pids.

## First run

The image deliberately contains **no research data** (`data/processed` is ~257 MB
and `tg_events.parquet` alone is ~230 MB). Data is bind-mounted.

```bash
cd C:/Users/goatt/OneDrive/Desktop/tse_project

# 1. Make sure these exist on the host (they are already present in this checkout):
#    data/processed/panel_v2.parquet
#    data/raw/gold_daily.csv
#    data/processed/oos_proba_h3.parquet

# 2. Optional: carry over local state so the container starts where the local
#    app left off. Without this, the app creates a fresh paper DB and backfills
#    bars from data/ (decisions/positions start empty).
mkdir -p runtime_db runtime_config
cp live/paper.db runtime_db/paper.db 2>/dev/null || true
cp live/paper.db-wal runtime_db/paper.db-wal 2>/dev/null || true
cp live/paper.db-shm runtime_db/paper.db-shm 2>/dev/null || true
cp configs/user_settings.json runtime_config/user_settings.json 2>/dev/null || true

# 3. Build and start
docker compose up --build -d

# 4. Open
#    http://localhost:8000
```

The Ollama service bind-mounts a **host** folder to `/root/.ollama`. The path
comes from `OLLAMA_HOST_DIR` in `.env` (default `./ollama_models`), so already-downloaded models such as `qwen3.5:4b` are visible
immediately — no `ollama pull` inside the container (that would fail: the
container has no egress). If the host folder has no models, the workbench
degrades to the lexicon extractor (`news_backend=auto`).

## What persists where

| host path | container path | content |
|---|---|---|
| `./data` | `/app/data` (read-only) | parquet panels, gold CSV |
| `./models` | `/app/models` (read-only) | `h3.cbm`, unused in image |
| `./runtime_db` | `/app/runtime` | `paper.db` + WAL sidecars |
| `./runtime_config` | `/app/runtime_config` | `user_settings.json` |
| `./configs/user_artifacts` | same | saved DSL rules and Python scripts |
| `./reports` | same | reports + `user_scripts/audit.jsonl` |
| `$OLLAMA_HOST_DIR` (default `./ollama_models`) | `/root/.ollama` | host Ollama models, bind-mounted |

Restarting or rebuilding the images does not lose any of this.

## Honest limitations

* The image installs `requirements-web.txt`, **not** `requirements.txt`.
  `catboost` is absent, so `scorer.available()` may declare `h3` while
  `scorer.usable()` actually runs `momentum`. The UI shows both values.
* A Python script submitted from the UI runs in a child process. On Linux the
  child gets real rlimits (CPU, address space, file descriptors, zero-size
  writes). On a Windows host running the app without Docker, only timeout +
  isolated interpreter + environment scrubbing + an AST guard apply — that is
  defence-in-depth, **not** a security boundary. Use the sandbox container
  when execution of untrusted scripts matters.
* The DSL supports only `top1` weight mode in v1; other modes are rejected
  rather than silently emulated. Every user artifact is forced to
  `status=research` / `verdict=UNVALIDATED`.

## Useful commands

```bash
docker compose ps
docker compose logs -f web
docker compose logs -f sandbox
docker compose exec web python -m live.benchmark --window 1y
docker compose restart web
docker compose down              # keeps volumes and bind-mounted state
```

## Local, without Docker

`start_workbench.bat` still starts Ollama and uvicorn directly on Windows and
opens `http://127.0.0.1:8000`. Use it for development; use Compose when you
need the isolated script sandbox or reproducible service wiring.
