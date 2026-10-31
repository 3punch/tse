.PHONY: setup check audit data features labels train risk allocate backtest baselines report

RUN_ID ?= base_gold

setup:
	pip install -r requirements.txt

check:
	ruff check src/tsegold tests
	pytest tests/ -x -q -m "not slow"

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