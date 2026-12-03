SHELL := /bin/bash
PY := .venv/bin/python
-include .env
export
.PHONY: init setup dev build test lint contracts migrate seed demo logs down compose worker clean-cache renderer
init:
	python3 scripts/setup_env.py
setup: init
	python3 -m venv .venv
	$(PY) -m pip install -r requirements.lock
	npm ci --prefix apps/dashboard
	npm ci --prefix apps/video-renderer
	$(MAKE) build migrate seed
renderer:
	npm ci --prefix apps/video-renderer
build:
	npm run build --prefix apps/dashboard
dev: migrate seed build
	$(PY) scripts/dev.py
worker:
	$(PY) -m studio.worker
test:
	$(PY) -m pytest -q
lint:
	.venv/bin/ruff check studio scripts tests migrations
	.venv/bin/ruff format --check studio scripts tests migrations
	npm run typecheck --prefix apps/dashboard
contracts:
	PYTHONPATH=. $(PY) scripts/client.py
migrate:
	$(PY) -m studio.cli migrate
seed:
	$(PY) -m studio.cli seed
demo: migrate seed
	$(PY) -m studio.cli demo
compose: init
	docker compose up --build -d
logs:
	docker compose logs --tail=100 -f
down:
	docker compose down
clean-cache:
	$(PY) -m studio.cli cleanup
