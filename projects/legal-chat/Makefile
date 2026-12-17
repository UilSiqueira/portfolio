.PHONY: help fetch ingest test test-web lint model embed embed-bedrock eval record-inside check package smoke-claude eval-answers judge-page judge-report judge-rejudge who-tried

help:
	@echo "fetch   download the legal texts into data/ (network; refreshes the snapshot)"
	@echo "ingest  build build/chunks.jsonl from the snapshot (offline)"
	@echo "test    run the tests"
	@echo "test-web  the logic of the /demos/chat page (node)"
	@echo "lint    ruff check and format check"
	@echo "model   download the pinned local embedding model (~2.3 GB, outside the repo)"
	@echo "embed   fill evals/vectors/ with the local model (needs make model)"
	@echo "embed-bedrock  fill evals/vectors/ with Titan and Cohere on Bedrock (aws login; about US$ 0.01)"
	@echo "eval    retrieval and input-gate evals, compared with their baselines"
	@echo "record-inside  re-record the /demos/chat samples (aws login; Bedrock, about US$ 0.005)"
	@echo "check   lint + ingest + test + test-web + eval (the app tests need the chunks)"
	@echo "package build/lambda.zip for the preview Lambda (after ingest)"
	@echo "smoke-claude  one answer through Claude Platform on AWS (aws login; WORKSPACE=wrkspc_... MODEL=claude-...)"
	@echo "who-tried  who signed up in the last 7 days (aws login; reads the access table)"

fetch:
	uv run python -m legal_chat.corpus.fetch

ingest:
	uv run python -m legal_chat.corpus.build

test:
	uv run pytest -q

test-web:
	node --test tests/web/*.test.mjs

lint:
	uv run ruff check .
	uv run ruff format --check .

model:
	uv run python -m legal_chat.embeddings.download

embed:
	uv run --group local-embeddings python -m legal_chat.embeddings.embed

# aws login credentials need botocore[crt] in boto3; exported as env vars they do not
embed-bedrock:
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE uv run --group bedrock python -m legal_chat.embeddings.embed titan-v2-1024 titan-v2-512 cohere-v4-1536 cohere-v4-1024

# What happens inside the sample answers, for the /demos/chat page (Cohere on Bedrock).
record-inside: ingest eval
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE LEGAL_CHAT_DATA_DIR=build uv run --group bedrock python scripts/record_inside.py

eval:
	uv run python -m legal_chat.evals.retrieval
	uv run python -m legal_chat.evals.scope

# Answer models compared on the golden set through the app's path (Bedrock, paid; about
# US$ 1-2 for every model and the judge). ARGS="--limit 8" for a pilot.
# GPT models (ARGS="--models gpt-6-luna") read the OpenAI key from SSM; store it once,
# without echoing it, in your own terminal:
#   read -rs "k?OpenAI key: " && aws ssm put-parameter --profile portfolio --region us-east-2 \
#     --name /portfolio/evals/openai-api-key --type SecureString --value "$k"; unset k
eval-answers: ingest
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE LEGAL_CHAT_DATA_DIR=build uv run --group bedrock --group openai python -m legal_chat.evals.answers $(ARGS)

# Judge calibration (offline): the labeling page over the committed sample
# (evals/judge/answers-v1.jsonl), then the judge's agreement with the exported labels.
judge-page: ingest
	uv run python -m legal_chat.evals.judge_calibration page

judge-report:
	uv run python -m legal_chat.evals.judge_calibration report $(if $(LABELS),--labels $(LABELS))

# A judge prompt on one split (Bedrock, paid: a few cents). Tune on dev, measure once on test:
#   make judge-rejudge PROMPT=evals/judge/faithful-v2.md SPLIT=dev
judge-rejudge: ingest
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE uv run --group bedrock python -m legal_chat.evals.judge_calibration rejudge --prompt $(PROMPT) --split $(SPLIT)

check: lint ingest test test-web eval

package: ingest
	uv run python scripts/package_lambda.py

# One answer written by Claude through Claude Platform on AWS (ADR-0017), before switching
# it on in infra/legal-chat. The trace line it prints is masked like the Lambda's.
smoke-claude: ingest
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE AWS_REGION=us-east-2 ANTHROPIC_AWS_WORKSPACE_ID="$(WORKSPACE)" \
	LEGAL_CHAT_MODEL="$(MODEL)" LEGAL_CHAT_DATA_DIR=build uv run python scripts/smoke_claude.py

# Who tried the chat in the last 7 days (ADR-0022): a read-only scan of the access table.
who-tried:
	eval "$$(aws configure export-credentials --profile portfolio --format env)" && \
	env -u AWS_PROFILE uv run --group bedrock python scripts/who_tried.py
