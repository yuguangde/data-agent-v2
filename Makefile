PY ?= .venv/bin/python
PORT ?= 8000

.PHONY: install seed run test lint clean web-install web-dev web-build

install:
	uv venv --python 3.12 .venv
	uv pip install -e ".[dev]"

seed:
	$(PY) scripts/seed_db.py
	$(PY) scripts/seed_csvs.py

run:
	.venv/bin/uvicorn data_agent.api.app:app --port $(PORT) --reload

test:
	$(PY) -m pytest -q

lint:
	.venv/bin/ruff check src tests scripts

# --- frontend (Ant Design) ---
web-install:
	cd frontend && npm install

web-dev:
	cd frontend && npm run dev

web-build:
	cd frontend && npm run build

clean:
	rm -rf data/sample.db data/checkpoints.sqlite data/uploads/*.csv
