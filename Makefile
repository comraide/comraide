SHELL := /bin/sh

COMRAIDE_TEST_DATABASE_URL ?= postgresql+psycopg://postgres@localhost:5432/comraide_test
export COMRAIDE_TEST_DATABASE_URL

COMRAIDE_ENV_FILE ?= .env.dev
export COMRAIDE_ENV_FILE

.PHONY: setup migrate schema-docs test check security eval compose-config bot web dev-admin-ui dev

setup:
	uv python install 3.15
	uv sync --frozen

migrate:
	uv run alembic upgrade head

schema-docs:
	uv run python scripts/generate_schema_docs.py

test:
	uv run pytest

check:
	uv run ruff check .
	uv run mypy
	uv run lint-imports
	uv run coverage erase
	uv run coverage run -m pytest
	uv run coverage report --fail-under=80
	DATABASE_URL='$(COMRAIDE_TEST_DATABASE_URL)' uv run alembic check

security:
	@set -e; \
	requirements_file=.security-requirements.txt; \
	trap 'rm -f "$$requirements_file"' EXIT; \
	uv export --frozen --no-emit-project --format requirements-txt --output-file "$$requirements_file"; \
	uv run pip-audit -r "$$requirements_file" --strict
	./scripts/run_gitleaks.sh

eval:
	uv run python scripts/evaluate_model.py --live

compose-config:
	docker compose config --quiet

bot:
	uv run python -m comraide.telegram

web:
	uv run python -m comraide.admin

dev-admin-ui:
	cd admin-ui && npm run dev

dev:
	uv run python scripts/dev.py
