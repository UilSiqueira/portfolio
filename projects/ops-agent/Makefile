.PHONY: help test lint eval eval-bedrock check

help:
	@echo "test   run the tests (DynamoDB simulated with moto; no AWS access)"
	@echo "lint   ruff check and format check"
	@echo "eval   agent scenarios with the scripted fake model, gated against the baseline"
	@echo "eval-bedrock MODEL=gpt-oss-120b [ONLY=ret-01,adv-01]  the same scenarios with a"
	@echo "       real model on Bedrock (paid; aws login; harness scenarios skipped)"
	@echo "check  lint + test + eval"

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

eval:
	uv run python -m ops_agent.evals.run

# aws login credentials need botocore[crt]; exported as env vars they do not
eval-bedrock:
	@test -n "$(MODEL)" || (echo "MODEL=gpt-oss-120b|qwen3-235b|mistral-large-3|deepseek-v3.2"; exit 1)
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE uv run python -m ops_agent.evals.run --model $(MODEL) $(if $(ONLY),--only $(ONLY))

check: lint test eval
