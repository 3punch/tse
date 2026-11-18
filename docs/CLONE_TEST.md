# Clone and test (for teammates)

This is the short, clean path from a fresh Git clone to a running test suite
or web app. No research data, secrets, or credentials are stored in Git.

## 1. Python tests — works on a fresh clone

```bash
git clone https://gitlab.sinic.ir/sh.ebrahimi/boors.git
cd boors

python -m venv .venv
# Windows Git Bash:
source .venv/Scripts/activate
# Linux / macOS:
# source .venv/bin/activate

python -m pip install -r requirements-dev.txt
PYTHONPATH=src python -m pytest tests/ -q
```

`requirements-dev.txt` installs only the slim web stack plus pytest/ruff —
no catboost, torch or optuna. The scorer therefore honestly reports
`declared h3 / actual momentum`, which is the project's current state.

Most tests are hermetic. Ten tests are marked `realdata` and **skip with a
clear reason** when the local data dump is absent. To run them too, place
these gitignored files in the repo:

```
data/processed/panel_v2.parquet
data/raw/gold_daily.csv
data/processed/oos_proba_h3.parquet
live/paper.db
```

They are research artifacts (~300 MB), not source code, so they are shared
separately. A skip is not a failure.

## 2. Docker Compose — three services

```bash
cp .env.example .env
# Optional: point OLLAMA_HOST_DIR at an existing model cache.
# If unset, Compose uses ./ollama_models in the repo root.

docker compose up --build -d
# open http://localhost:8000
```

Services: `web` (FastAPI + UI), `ollama` (local model), `sandbox`
(restricted Python subprocess runner). The Ollama container has **no internet
egress**, so do not try `ollama pull` inside it — put the model files in the
host folder first. `web` publishes port 8000; `ollama` and `sandbox` stay on
the internal network.

Useful checks:

```bash
docker compose ps
docker compose exec ollama ollama list
curl http://localhost:8000/api/overview
```

## 3. Local app without Docker (Windows)

`start_workbench.bat` starts Ollama and uvicorn and opens the browser. It
expects Ollama on `127.0.0.1:11434` and uses `live/paper.db` directly.

## 4. What is intentionally NOT in Git

`data/`, `models/`, `*.parquet`, `*.db`, `configs/user_settings.json`,
`configs/user_artifacts/*`, `reports/user_scripts/`, `runtime_db/`,
`runtime_config/`, `ollama_models/` and `.env`. Templates are committed:
`configs/user_settings.json.example`, `configs/example_rule.json`,
`.env.example`.

## 5. Safety invariants

Paper trading only (`trading_enabled=false`); no broker credentials exist.
User-authored DSL rules and Python scripts are always labelled
`status=research / verdict=UNVALIDATED` and are written to an audit log.
They cannot mark themselves profitable or open real orders.
