COMPOSE := docker compose -f infra/docker-compose.yml
API := cd apps/api && uv run

.PHONY: install up down test test-api test-web test-mobile lint format typecheck \
	migrate check-migrations rebuild-projections verify-chain simulate

install:
	uv sync

up:
	$(COMPOSE) up --build --detach --wait postgres object-storage mosquitto api

down:
	$(COMPOSE) down

test: test-api test-web test-mobile

test-api:
	uv run pytest

test-web:
	@echo "apps/web starts in Phase 1; nothing to test yet"

test-mobile:
	@echo "apps/mobile starts in Phase 1; nothing to test yet"

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy apps/api tools/simulator conftest.py

migrate:
	$(API) alembic upgrade head

check-migrations:
	$(API) alembic check

rebuild-projections:
	uv run cloneledger rebuild-projections

verify-chain:
	uv run cloneledger verify-chain

simulate:
	uv run cloneledger-simulate
