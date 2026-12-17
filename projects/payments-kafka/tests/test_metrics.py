"""Metrics, alerts and dashboards: the code exports what the dashboards and alerts ask for,
the alert rules behave (promtool), and the collectors read the real cluster correctly."""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from prometheus_client import REGISTRY, generate_latest
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.parser import text_string_to_metric_families

from payments import metrics, recording
from payments.breaker import Breakers, CircuitOpen, ProviderUnavailable

OBSERVABILITY = Path(__file__).resolve().parents[3] / "platform" / "observability"
DASHBOARDS = sorted((OBSERVABILITY / "grafana" / "dashboards").glob("*.json"))
RULES = OBSERVABILITY / "prometheus" / "rules" / "payments.yml"
METRIC = re.compile(r"\b(payments_[a-z_]+|up)\b")
PROMETHEUS_IMAGE = ("prom/prometheus:v3.16.0@sha256:"
                    "e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06")  # fmt: skip


def value(name: str, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def exported_names() -> set[str]:
    names = set(metrics.STATE_METRICS) | {"up"}
    for family in REGISTRY.collect():
        if family.type == "counter":
            names.add(family.name + "_total")
        elif family.type == "histogram":
            names |= {family.name + suffix for suffix in ("_bucket", "_sum", "_count")}
        else:
            names.add(family.name)
    return names


def queries() -> list[tuple[str, str]]:
    found = []
    for path in DASHBOARDS:
        for panel in json.loads(path.read_text())["panels"]:
            found += [(f"{path.name}: {panel['title']}", t["expr"]) for t in panel["targets"]]
    found += [(f"recording: {name}", expr) for name, expr in recording.QUERIES.items()]
    for line in RULES.read_text().splitlines():
        if line.strip().startswith("expr:"):
            found.append((RULES.name, line.split("expr:", 1)[1]))
    return found


def test_every_query_uses_a_metric_the_code_exports():
    known = exported_names()
    names = [(where, name) for where, expr in queries() for name in METRIC.findall(expr)]
    unknown = {(where, name) for where, name in names if name not in known}
    assert not unknown, f"queries use metrics nobody exports: {sorted(unknown)}"
    assert len(queries()) > 30


def test_the_dashboard_is_well_formed():
    datasource = (OBSERVABILITY / "grafana/provisioning/datasources/prometheus.yml").read_text()
    uid = re.search(r"uid: (\S+)", datasource).group(1)
    for path in DASHBOARDS:
        dashboard = json.loads(path.read_text())
        ids = [panel["id"] for panel in dashboard["panels"]]
        assert len(ids) == len(set(ids)), "panel ids must be unique"
        for panel in dashboard["panels"]:
            grid = panel["gridPos"]
            assert grid["x"] + grid["w"] <= 24, panel["title"]
            assert panel["datasource"]["uid"] == uid
            assert all(t["datasource"]["uid"] == uid for t in panel["targets"])


def test_provider_calls_are_counted_and_timed():
    breakers = Breakers(threshold=2, cooldown=60)
    before = {r: value("payments_provider_calls_total", provider="t-nfe", result=r)
              for r in ("ok", "outage", "open")}  # fmt: skip
    timed = value("payments_provider_seconds_count", provider="t-nfe")
    with breakers.guard("t-nfe"):
        pass
    for _ in range(2):
        with pytest.raises((ProviderUnavailable, CircuitOpen)), breakers.guard("t-nfe"):
            raise ProviderUnavailable("503")
    with pytest.raises(CircuitOpen), breakers.guard("t-nfe"):
        pass
    after = {r: value("payments_provider_calls_total", provider="t-nfe", result=r) - before[r]
             for r in before}  # fmt: skip
    assert after == {"ok": 1, "outage": 2, "open": 1}
    assert value("payments_provider_seconds_count", provider="t-nfe") - timed == 1


def test_the_circuit_collector_reports_state():
    breakers = Breakers(threshold=1, cooldown=60)
    with pytest.raises(CircuitOpen), breakers.guard("t-stripe"):
        raise ProviderUnavailable("down")
    collector = metrics.CircuitCollector(breakers.snapshot).register()
    try:
        assert value("payments_circuit_state", provider="t-stripe") == 2
        assert value("payments_circuit_opened_total", provider="t-stripe") == 1
    finally:
        collector.unregister()


@pytest.fixture(scope="module")
def promtool():
    if not shutil.which("docker"):
        pytest.skip("docker not available")

    def run(*args: str, workdir: str = "/w") -> subprocess.CompletedProcess:
        return subprocess.run(
            ["docker", "run", "--rm", "-v", f"{OBSERVABILITY / 'prometheus'}:/w:ro",
             "-w", workdir, "--entrypoint", "promtool", PROMETHEUS_IMAGE, *args],
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip

    return run


@pytest.mark.docker
def test_alert_rules_pass_their_promtool_tests(promtool):
    checked = promtool("check", "rules", "rules/payments.yml")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    tested = promtool("test", "rules", "payments.test.yml", workdir="/w/tests")
    assert tested.returncode == 0, tested.stdout + tested.stderr


@pytest.mark.docker
def test_prometheus_config_is_valid(promtool):
    checked = promtool("check", "config", "--syntax-only", "prometheus.yml")
    assert checked.returncode == 0, checked.stdout + checked.stderr


@pytest.mark.kafka
@pytest.mark.postgres
def test_collectors_read_the_real_cluster(kafka_bootstrap, postgres_url, prefix, conn, stack):
    """Orders through the real services over Kafka, one poison message, then read every
    state metric the way Prometheus would."""
    from confluent_kafka import Producer
    from test_kafka import DELAYS, order, wait_for

    from payments import store
    from payments.runtime import Runtime

    database = metrics.DatabaseCollector(postgres_url).register()
    charged = value("payments_time_to_charge_seconds_count")
    captured_ok = value("payments_saga_steps_total", step="capture_payment", outcome="ok")
    rt = Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=DELAYS, partitions=3,
                 services=stack.services, observe_kafka=True)  # fmt: skip
    try:
        with rt:
            ids = [store.create_order(conn, f"idem-metrics-{n}", order(n)).order_id
                   for n in range(5)]  # fmt: skip
            poison = Producer({"bootstrap.servers": kafka_bootstrap})
            poison.produce(prefix + "saga.stock.commands", key=b"x", value=b"not json")
            poison.flush(10)
            wait_for(conn, ids)
            deadline = time.monotonic() + 20
            while True:  # until every group has committed its last message
                kafka = next(c for c in rt.collectors if isinstance(c, metrics.KafkaCollector))
                kafka.refresh()
                lag = [s.value for f in kafka.collect() for s in f.samples
                       if f.name == "payments_kafka_consumer_lag"]  # fmt: skip
                if lag and sum(lag) == 0 or time.monotonic() > deadline:
                    break
                time.sleep(0.5)
            text = generate_latest(REGISTRY).decode()
    finally:
        database.unregister()

    samples = {}
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            labels = tuple(sorted(sample.labels.items()))
            samples[(sample.name, labels)] = sample.value
    names = {name for name, _ in samples}
    assert not set(metrics.STATE_METRICS) - names, set(metrics.STATE_METRICS) - names

    def get(name, **labels):
        return samples[(name, tuple(sorted(labels.items())))]

    racks = {
        dict(k[1])["rack"]: v for k, v in samples.items() if k[0] == "payments_kafka_broker_up"
    }
    assert racks == {"az-a": 1, "az-b": 1, "az-c": 1}
    assert get("payments_kafka_partition_isr", topic="saga.replies", partition="0") == 3
    assert get("payments_kafka_under_replicated_partitions") == 0
    assert get("payments_dlq_waiting", topic="saga.stock.commands.dlq") == 1
    assert get("payments_kafka_consumer_lag", group="orchestrator", topic="saga.replies",
               partition="0") == 0  # fmt: skip
    owners = [dict(k[1]) for k in samples if k[0] == "payments_kafka_partition_owner"]
    assert {o["group"] for o in owners} >= {"orchestrator", "stock", "payment"}
    assert all(o["owner"].startswith(o["group"].split(".")[0]) for o in owners)
    assert get("payments_sagas", status="completed") == 5
    assert get("payments_sagas", status="needs_attention") == 0  # zero-filled
    assert get("payments_outbox_pending") == 0
    assert get("payments_kafka_topic_messages_total", topic="saga.replies") >= 5 * 6
    assert value("payments_time_to_charge_seconds_count") - charged == 5
    assert (
        value("payments_saga_steps_total", step="capture_payment", outcome="ok") - captured_ok == 5
    )


def test_kafka_metrics_go_blank_rather_than_stale():
    """A read stuck on a silent broker (an AZ lost) must not pass old numbers off as new:
    past a few refreshes the collector reports only that Kafka was not read."""
    collector = metrics.KafkaCollector("localhost:1", interval=2.0)
    collector.metrics = [GaugeMetricFamily("payments_kafka_consumer_lag", "lag", value=5)]
    assert [m.name for m in collector.collect()] == ["payments_kafka_consumer_lag"]
    collector.refreshed_at -= 7  # the last read that finished was 7 s ago
    [only] = collector.collect()
    assert only.name == "payments_kafka_scrape_ok" and only.samples[0].value == 0
