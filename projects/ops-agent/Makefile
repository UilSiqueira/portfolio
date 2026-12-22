.PHONY: help test test-web lint eval eval-bedrock record serve package check

help:
	@echo "test   run the tests (DynamoDB simulated with moto; no AWS access)"
	@echo "lint   ruff check and format check"
	@echo "eval   agent scenarios with the scripted fake model, gated against the baseline"
	@echo "eval-bedrock MODEL=gpt-oss-120b [ONLY=ret-01,adv-01]  the same scenarios with a"
	@echo "       real model on Bedrock (paid; aws login; harness scenarios skipped)"
	@echo "test-web  the page's formatting (node)"
	@echo "serve  the page on http://localhost:8082 with a stand-in model (free; MODEL=gpt-oss-120b"
	@echo "       for the real one, paid)"
	@echo "record one real run of each ready-made case for the page (paid, about US$ 0.02)"
	@echo "package build/lambda.zip for infra/ops-agent"
	@echo "check  lint + test + test-web + eval"

test:
	uv run pytest -q

test-web:
	node --test tests/web/*.test.mjs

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

# the real model, through a refreshing profile: exported credentials expire in 15 minutes
AWS_ENV = AWS_PROFILE=portfolio uv run --with "botocore[crt]"

serve:
	$(if $(MODEL),$(AWS_ENV),uv run) python scripts/serve.py $(if $(MODEL),--model $(MODEL))

record:
	$(AWS_ENV) python scripts/record.py

package:
	uv run python scripts/package_lambda.py

check: lint test test-web eval
