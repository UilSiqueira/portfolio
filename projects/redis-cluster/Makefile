.PHONY: help up demo storm down test test-fast test-unit test-web lint check

help:
	@echo "up         start the 6 Valkey nodes and Postgres (compose.yaml), form the cluster: 3 primaries, 3 replicas, one per AZ"
	@echo "demo       up, plus the storm and its page (127.0.0.1:8081/demos/redis/), Prometheus (:9091), Grafana (:3001)"
	@echo "storm      a 60 s storm against \`make demo\`: primary B killed at 15 s, then the scoreboard"
	@echo "down       stop everything and delete the data"
	@echo "test       all tests; cluster tests need \`make up\` (skipped without it, failed in CI)"
	@echo "test-fast  all but the failure tests (marker chaos, about 100 s)"
	@echo "test-unit  no Docker: the placement plan and the topology checks"
	@echo "test-web   the demo page's logic (node --test, no packages)"
	@echo "lint       ruff check and format check"
	@echo "check      lint + test"

up:
	docker compose up -d --wait
	uv run python -m rcluster.bootstrap

demo:
	DOCKER_GID=$$(stat -c %g /var/run/docker.sock) docker compose --profile demo up -d --build --wait
	uv run python -m rcluster.bootstrap

storm:
	uv run python -m rcluster.stormcli --seconds 60 --at 15 --fault kill-primary --shard B

down:
	docker compose --profile demo down -v

test:
	uv run pytest -q

test-fast:
	uv run pytest -q -m "not chaos"

test-unit:
	uv run pytest -q -m "not cluster"

test-web:
	node --test tests/web/*.test.mjs

lint:
	uv run ruff check .
	uv run ruff format --check .

check: lint test test-web
