.PHONY: help test lint eval check

help:
	@echo "test   run the tests (DynamoDB simulated with moto; no AWS access)"
	@echo "lint   ruff check and format check"
	@echo "eval   agent scenarios with the scripted fake model, gated against the baseline"
	@echo "check  lint + test + eval"

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

eval:
	uv run python -m ops_agent.evals.run

check: lint test eval
