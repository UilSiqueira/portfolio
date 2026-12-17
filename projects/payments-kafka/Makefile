.PHONY: help up demo down run sims black-friday test test-web test-unit test-kafka test-chaos lint check

help:
	@echo "up         start the 3-broker Kafka cluster and Postgres (compose.yaml), wait until healthy"
	@echo "demo       up + the app, Prometheus (:9090) and Grafana (:3000) in containers"
	@echo "down       stop everything and delete its data"
	@echo "run        the saga (relay + consumers), the orders API on :8080 and the simulators on :12111"
	@echo "sims       only the simulators (stripe-sim, nfe-sim, frete-sim) on :12111"
	@echo "black-friday  a load run against \`make demo\`: 600 orders in 60 s, AZ-b down at 20 s, 6 consumers at 30 s"
	@echo "test       all tests; Kafka tests need \`make up\` (skipped without it, failed in CI)"
	@echo "test-unit  no Docker: the state machine, the simulators, the Stripe contract test"
	@echo "test-kafka only the tests over the real cluster (chaos included)"
	@echo "test-chaos the chaos buttons: SEFAZ and Stripe down, consumer killed, AZ down"
	@echo "test-web   the demo page's logic (node --test, no packages)"
	@echo "lint       ruff check and format check"
	@echo "check      lint + test"

up:
	docker compose up -d --wait

demo:
	DOCKER_GID=$$(stat -c %g /var/run/docker.sock) docker compose --profile demo up -d --build --wait

down:
	docker compose --profile demo down -v

run:
	uv run python -m payments.runtime

sims:
	uv run python -m sims

black-friday:
	uv run python -m payments.blackfriday --orders 600 --seconds 60 --scale-at 30 --consumers 6 --kill-at 40 \
		--zone-down-at 20

test:
	uv run pytest -q

test-unit:
	uv run pytest -q -m "not postgres and not kafka and not docker"

test-kafka:
	uv run pytest -q -m kafka

test-chaos:
	uv run pytest -q tests/test_chaos.py

lint:
	uv run ruff check .
	uv run ruff format --check .

test-web:
	node --test tests/web/*.test.mjs

check: lint test test-web
