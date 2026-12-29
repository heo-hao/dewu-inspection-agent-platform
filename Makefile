.PHONY: install lint format type test test-unit test-integration test-e2e cov run eval build-image frontend-install frontend-build check

install:
	uv pip install --python .venv/Scripts/python.exe -e ".[dev]" || pip install -e ".[dev]"

lint:
	.venv/Scripts/ruff check src tests
	.venv/Scripts/ruff format --check src tests

format:
	.venv/Scripts/ruff check --fix src tests
	.venv/Scripts/ruff format src tests

type:
	.venv/Scripts/mypy src

test-unit:
	.venv/Scripts/pytest -m unit --no-cov

test-integration:
	.venv/Scripts/pytest -m integration --no-cov

test-e2e:
	.venv/Scripts/pytest -m e2e --no-cov

cov:
	.venv/Scripts/pytest

run:
	.venv/Scripts/python -m inspection_agent.cli serve

eval:
	.venv/Scripts/python -m inspection_agent.cli eval --dataset config/eval/labeled_samples.jsonl

frontend-install:
	cd frontend && npm ci --no-audit --no-fund

frontend-build:
	cd frontend && npm run build

build-image:
	docker build -t inspection-agent-platform:0.1.0 .

check: lint type cov frontend-build
