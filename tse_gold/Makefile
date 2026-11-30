PY ?= python

.PHONY: setup check audit data features labels train risk allocate backtest report test

setup:
	$(PY) -m pip install -r requirements.txt
	$(PY) -m pip install -e .

check:
	ruff check src tests
	$(PY) -m pytest -q -m "not slow"

test:
	$(PY) -m pytest -q

audit:
	tsegold audit

data:
	tsegold data

features:
	tsegold features

labels:
	tsegold labels

train:
	tsegold train --stage A --run-id dev

risk:
	tsegold risk

allocate:
	tsegold allocate

backtest:
	tsegold backtest

report:
	tsegold report
