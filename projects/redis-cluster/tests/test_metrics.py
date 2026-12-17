"""Metrics: the dashboard and the alert rules (platform/observability), checked against
what the exporter really exports and what Prometheus really computes."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from rcluster import NODES, chaos, recording
from rcluster.topology import zone_of

OBSERVABILITY = Path(__file__).resolve().parents[3] / "platform" / "observability"
DASHBOARD = OBSERVABILITY / "grafana" / "dashboards" / "redis-cluster.json"
RULES = OBSERVABILITY / "prometheus" / "rules" / "redis.yml"
METRIC = re.compile(r"\b(redis_[a-z_]+)\b")
PROMETHEUS_IMAGE = ("prom/prometheus:v3.16.0@sha256:"
                    "e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06")  # fmt: skip
EXPORTER = os.environ.get("RCLUSTER_EXPORTER", "http://10.77.0.6:9121")
PROMETHEUS = os.environ.get("RCLUSTER_PROMETHEUS", "http://127.0.0.1:9091")
STORM = os.environ.get("RCLUSTER_STORM", "http://127.0.0.1:8081")


def panels() -> list[dict]:
    return json.loads(DASHBOARD.read_text())["panels"]


def queries() -> list[tuple[str, str]]:
    found = [(p["title"], t["expr"]) for p in panels() for t in p["targets"]]
    lines = RULES.read_text().splitlines()
    for n, line in enumerate(lines):
        if line.strip().startswith("expr:"):
            expr = line.split("expr:", 1)[1].strip()
            if expr == ">-":  # folded: the indented lines that follow
                indent = len(lines[n + 1]) - len(lines[n + 1].lstrip())
                body = []
                for following in lines[n + 1 :]:
                    if following.strip() and len(following) - len(following.lstrip()) < indent:
                        break
                    body.append(following.strip())
                expr = " ".join(body)
            found.append((f"rules line {n + 1}", expr))
    return found


def test_the_dashboard_is_well_formed():
    dash = json.loads(DASHBOARD.read_text())
    assert dash["uid"] == "redis-cluster" and not dash["editable"]
    ids = [p["id"] for p in dash["panels"]]
    assert len(ids) == len(set(ids))
    cells = set()
    for p in dash["panels"]:
        assert p["datasource"]["uid"] == "prometheus" and p["targets"]
        assert all(t["datasource"]["uid"] == "prometheus" for t in p["targets"])
        g = p["gridPos"]
        assert g["x"] + g["w"] <= 24, p["title"]
        xs, ys = range(g["x"], g["x"] + g["w"]), range(g["y"], g["y"] + g["h"])
        mine = {(x, y) for x in xs for y in ys}
        assert not cells & mine, f"{p['title']} overlaps another panel"
        cells |= mine


def test_queries_were_found():
    assert len(queries()) >= 20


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


def test_alert_rules_pass_their_promtool_tests(promtool):
    checked = promtool("check", "rules", "rules/redis.yml")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    tested = promtool("test", "rules", "redis.test.yml", workdir="/w/tests")
    assert tested.returncode == 0, tested.stdout + tested.stderr


def test_the_shared_prometheus_config_is_valid(promtool):
    checked = promtool("check", "config", "prometheus.yml")
    assert checked.returncode == 0, checked.stdout + checked.stderr


def scrape(addr: str) -> str:
    return httpx.get(f"{EXPORTER}/scrape", params={"target": f"redis://{addr}"}, timeout=10).text


@pytest.mark.cluster
def test_every_metric_the_queries_use_is_exported(formed):
    """A primary and a replica together export every redis_* name the dashboard and the
    rules use: a renamed metric breaks this test, not a panel in front of a visitor."""
    exported = set()
    for addr in ("10.77.0.11:6379", "10.77.0.21:6379"):
        exported |= {m.group(1) for m in re.finditer(r"^(redis_[a-z_]+)", scrape(addr), re.M)}
    used = {(where, name) for where, expr in queries() for name in METRIC.findall(expr)}
    missing = sorted((where, name) for where, name in used if name not in exported)
    assert not missing, f"queries use metrics the exporter does not export: {missing}"


@pytest.mark.cluster
def test_each_node_reports_its_own_az_through_the_exporter(formed):
    roles = []
    for addr in NODES:
        info = next(line for line in scrape(addr).splitlines()
                    if line.startswith("redis_instance_info{"))  # fmt: skip
        labels = dict(re.findall(r'(\w+)="([^"]*)"', info))
        assert labels["availability_zone"] == zone_of(addr)
        roles.append(labels["role"])
    assert sorted(roles) == ["master"] * 3 + ["slave"] * 3


@pytest.fixture(scope="module")
def prometheus(formed):
    """Prometheus from `make demo`; skipped without it, except in CI."""
    try:
        ready = httpx.get(f"{PROMETHEUS}/-/ready", timeout=3).status_code == 200
    except httpx.HTTPError as error:
        ready, why = False, repr(error)
    else:
        why = "not ready"
    if not ready:
        message = f"prometheus not running ({why}): `make demo`"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    deadline = time.monotonic() + 30  # right after start: until every node was scraped
    while time.monotonic() < deadline and len(query("redis_up == 1")) < 6:
        time.sleep(1)
    return PROMETHEUS


def query(expr: str) -> list[dict]:
    body = httpx.get(f"{PROMETHEUS}/api/v1/query", params={"query": expr}, timeout=10).json()
    assert body["status"] == "success", (expr, body)
    return body["data"]["result"]


@pytest.mark.cluster
def test_prometheus_scrapes_every_node_and_loads_the_rules(prometheus):
    assert {r["metric"]["instance"] for r in query('up{job="redis"} == 1')} == set(NODES)
    assert query('up{job="redis-storm"} == 1'), "the storm is not scraped"
    groups = httpx.get(f"{PROMETHEUS}/api/v1/rules", timeout=10).json()["data"]["groups"]
    rules = [r for g in groups for r in g["rules"]]
    assert len(rules) == 7 and all(r["health"] == "ok" for r in rules), rules


@pytest.mark.cluster
def test_every_dashboard_query_returns_data(prometheus):
    """On a healthy cluster every panel has data, except where the panel says what an
    empty result means (`noValue`: the hit ratio before any read)."""
    time.sleep(2)  # the recording rules have had an evaluation since the nodes came up
    empty = [p["title"] for p in panels() for t in p["targets"]
             if not query(t["expr"]) and "noValue" not in p["fieldConfig"]["defaults"]]  # fmt: skip
    assert not empty, f"panels with no data on a healthy cluster: {empty}"


@pytest.mark.cluster
@pytest.mark.chaos
def test_a_dead_replica_raises_the_alerts_and_the_dashboard_shows_it(prometheus, rc):
    """Kill the replica of A (az-b): the node-down alert goes pending for it, the
    one-copy alert for A's primary, and the "primaries without a replica" stat reads 1."""
    replica_of_a, primary_a = "10.77.0.22:6379", "10.77.0.11:6379"

    def pending_or_firing() -> dict[str, set[str]]:
        alerts = httpx.get(f"{PROMETHEUS}/api/v1/alerts", timeout=10).json()["data"]["alerts"]
        found: dict[str, set[str]] = {}
        for a in alerts:
            found.setdefault(a["labels"]["alertname"], set()).add(a["labels"].get("instance"))
        return found

    stat = next(t["expr"] for p in panels() if p["title"] == "Primaries without a replica"
                for t in p["targets"])  # fmt: skip
    assert query(stat)[0]["value"][1] == "0"
    try:
        chaos.kill(replica_of_a)
        chaos.wait_for(lambda: replica_of_a in pending_or_firing().get("RedisNodeDown", ()),
                       30, "RedisNodeDown for the replica")  # fmt: skip
        alone = "RedisPrimaryWithoutReplica"
        chaos.wait_for(lambda: primary_a in pending_or_firing().get(alone, ()), 30,
                       "RedisPrimaryWithoutReplica for A")  # fmt: skip
        assert query(stat)[0]["value"][1] == "1"
    finally:
        chaos.restore()
    chaos.wait_for(lambda: not pending_or_firing().get("RedisNodeDown"), 30, "the alert to clear")


@pytest.mark.cluster
def test_every_metric_the_storm_recording_uses_exists(prometheus):
    """Each query of a recording (what the demo page draws) is valid PromQL, and every
    metric it names is exported: redis_* by the exporter, rcluster_* by the storm, even
    before its first run (the page's replay must not show an empty chart for a typo)."""
    exported = {m.group(1) for m in re.finditer(r"^(redis_[a-z_]+)", scrape(NODES[0]), re.M)}
    storm = httpx.get(f"{STORM}/metrics", timeout=10).text
    exported |= {m.group(1) for m in re.finditer(r"^# TYPE (rcluster_[a-z_]+)", storm, re.M)}
    missing = []
    for name, expr in recording.QUERIES.items():
        query(expr)  # parses and runs
        for metric in re.findall(r"\b((?:redis|rcluster)_[a-z_]+)\b", expr):
            base = re.sub(r"_(bucket|sum|count)$", "", metric)
            if metric not in exported and base not in exported:
                missing.append((name, metric))
    assert not missing, f"recording queries use metrics nobody exports: {missing}"
