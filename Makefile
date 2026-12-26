.PHONY: setup setup-research check check-live audit data features labels train risk allocate backtest baselines report frontend backup

RUN_ID ?= base_gold

# Keep these in sync with .github/workflows/ci.yml.
RUFF_STRICT = live/auth.py live/user_store.py live/orderbook_recorder.py live/time_machine.py live/knowledge_graph.py live/codal_detective.py live/radar.py live/debate.py live/behavioral_coach.py live/macro_regime.py live/data_copilot.py live/api_labs.py live/messenger_bot.py tests/test_security.py tests/test_labs_features.py

setup:
	pip install -e ".[dev]"

setup-research:
	pip install -e ".[research]"

check:
	ruff check live src tests
	python scripts/build_frontend.py --check
	pytest tests/ -q -m "not slow and not realdata"

frontend:
	python scripts/build_frontend.py

backup:
	python scripts/backup_runtime.py

# CI-equivalent check for the live web app (make check only covers src/tsegold).
check-live:
	ruff check --select=E9,F63,F7,F82 live/ tests/ scripts/build_panel_5m.py
	ruff check $(RUFF_STRICT)
	python scripts/build_frontend.py --check
	pytest -q tests/ -m "not realdata and not slow"

audit:
	tsegold inspect --write-data-notes

data:
	tsegold data

features:
	tsegold features

labels:
	tsegold labels

train:
	tsegold train

risk:
	tsegold risk

allocate:
	tsegold allocate

backtest:
	tsegold backtest --baseline gold --run-id default

baselines:
	tsegold baselines --prefix base

report:
	tsegold report --run-id $(RUN_ID)
