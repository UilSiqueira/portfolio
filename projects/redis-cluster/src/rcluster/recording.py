"""Record a storm for the replay mode: the series the demo page draws, read back from
Prometheus at a 1 s step, in one JSON file (the same format as payments-kafka's).

With the machine off, the page plays the latest good recording. Times are seconds from
the start of the run, so the file does not depend on when it was recorded. Each query is
one chart or indicator of the page.
"""

import json
import math
from pathlib import Path

import httpx

NODES = 'job="redis"'
QUERIES = {  # name -> PromQL; every name here is drawn by the page
    "reads": "sum by (outcome) (rate(rcluster_reads_total[5s]))",
    "read_p50": "histogram_quantile(0.5, sum by (le) (rate(rcluster_read_seconds_bucket[5s])))",
    "read_p99": "histogram_quantile(0.99, sum by (le) (rate(rcluster_read_seconds_bucket[5s])))",
    "db_reads": "sum(rate(rcluster_db_reads_total[5s]))",
    "db_in_flight_peak": "max(rcluster_db_in_flight_peak)",
    "db_cap": "max(rcluster_db_cap)",
    "writes": "sum by (shard, outcome) (rate(rcluster_writes_total[5s]))",
    "limiter": "sum by (outcome) (rate(rcluster_limiter_total[5s]))",
    "redirects": "sum by (kind) (rate(rcluster_redirects_total[5s]))",
    "slots": "max by (node) (rcluster_slots)",
    "node_up": f"max by (instance, az) (redis_up{{{NODES}}} or up{{{NODES}}})",
    "role": f"max by (instance, az, role) (redis_instance_info{{{NODES}}})",
    "cluster_ok": f"min by (instance) (redis_cluster_state{{{NODES}}})",
    "ops": f"sum by (instance) (rate(redis_commands_processed_total{{{NODES}}}[5s]))",
}
MAX_POINTS = 11_000  # Prometheus refuses a range query above 11,000 points per series


def record(prometheus: str, start: float, end: float, step: float = 1.0,
           client: httpx.Client | None = None) -> dict:  # fmt: skip
    """Read every query over [start, end] (Unix seconds)."""
    step = max(step, math.ceil((end - start) / MAX_POINTS))
    http = client or httpx.Client(timeout=30)
    series = {}
    for name, query in QUERIES.items():
        window = {"start": start, "end": end, "step": step}
        answer = http.get(f"{prometheus}/api/v1/query_range", params={"query": query, **window})
        answer.raise_for_status()
        series[name] = [
            {"labels": result["metric"],
             "values": [[round(float(t) - start, 3), _number(v)] for t, v in result["values"]]}
            for result in answer.json()["data"]["result"]
        ]  # fmt: skip
    return {"version": 1, "started_at": start, "duration": round(end - start, 3), "step": step,
            "queries": QUERIES, "series": series}  # fmt: skip


def save(directory: Path, run_id: str, data: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"run-{run_id}.json"
    path.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False))
    return path


def _number(value: str) -> float | None:
    number = float(value)
    return None if math.isnan(number) or math.isinf(number) else number  # JSON has no NaN
