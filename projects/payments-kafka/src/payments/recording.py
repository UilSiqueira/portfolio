"""Record a run for the replay mode: the series the demo page draws, read back from
Prometheus at a 1 s step, in one JSON file.

With the machine off, the page plays the latest good recording (served from S3 once
deployed). Times are seconds from the start of the run, so the file does not depend on
when it was recorded. Each query is one chart or indicator of the page.
"""

import json
import math
from pathlib import Path

import httpx

LANES = 'group="payment", topic="saga.payment.commands"'
QUERIES = {  # name -> PromQL; every name here is drawn by the page
    "orders_in": 'sum(rate(payments_orders_created_total{replayed="false"}[5s]))',
    "settled": "sum by (status) (rate(payments_sagas_settled_total[5s]))",
    "lag_by_group": 'sum by (group) (payments_kafka_consumer_lag{group!~".*retry.*"})',
    "lag_by_partition": f"sum by (partition) (payments_kafka_consumer_lag{{{LANES}}})",
    "partition_owner": f"max by (partition, owner) (payments_kafka_partition_owner{{{LANES}}})",
    "consumers": "max by (consumer) (payments_pool_consumers)",
    "in_flight": "sum by (step) (payments_sagas_in_flight)",
    "time_to_charge_p50": "histogram_quantile(0.5, sum by (le) "
                          "(rate(payments_time_to_charge_seconds_bucket[15s])))",
    "time_to_charge_p99": "histogram_quantile(0.99, sum by (le) "
                          "(rate(payments_time_to_charge_seconds_bucket[15s])))",
    "messages": 'sum by (consumer, outcome) (rate(payments_messages_total{level="0"}[5s]))',
    "dead_letters": "sum(payments_dlq_waiting)",
    "brokers_up": "max by (rack) (payments_kafka_broker_up)",
    "min_isr": "min(payments_kafka_partition_isr)",
    "circuits": "max by (provider) (payments_circuit_state)",
}  # fmt: skip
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
