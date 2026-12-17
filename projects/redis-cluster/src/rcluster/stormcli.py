"""Run a storm from the terminal against `make demo`: start it, break the cluster
part-way, print what the readers and writers see every few seconds and the scoreboard at
the end.

    python -m rcluster.stormcli --seconds 60 --at 15 --fault kill-primary --shard B
    python -m rcluster.stormcli --at 15 --fault zone-down --az az-b
    python -m rcluster.stormcli --reshard legacy --reshard-at 8 --at 30 --fault kill-primary
"""

import argparse
import json
import sys
import time

import httpx


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8081")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--no-wait", action="store_true", help="writes without WAIT 1")
    parser.add_argument("--at", type=float, help="seconds into the run: the fault")
    parser.add_argument("--fault", choices=["kill-primary", "partition-primary", "zone-down"])
    parser.add_argument("--shard", default="B", help="A, B or C (kill-primary, partition)")
    parser.add_argument("--az", default="az-b", help="zone-down")
    parser.add_argument("--reshard", choices=["legacy", "atomic"],
                        help="move B's top 1,000 slots to C, this way")  # fmt: skip
    parser.add_argument("--reshard-at", type=float, default=10, help="seconds into the run")
    args = parser.parse_args(argv)

    api = httpx.Client(base_url=args.api, timeout=30)
    started = api.post("/demo/runs", json={"seconds": args.seconds, "wait": not args.no_wait})
    if started.status_code != 201:
        print(f"could not start: {started.status_code} {started.text}", file=sys.stderr)
        return 1
    token = {"X-Run-Token": started.json()["control_token"]}
    begin, fault, printed = time.monotonic(), args.fault if args.at is not None else None, 0.0
    method = args.reshard
    while True:
        status = api.get("/demo/runs/current").json()
        elapsed = time.monotonic() - begin
        if method and elapsed >= args.reshard_at and status["state"] == "running":
            answer = api.post("/demo/runs/current/reshard", json={"method": method}, headers=token)
            print(f"{elapsed:5.1f}s  reshard {method}: {answer.status_code}")
            method = None
        if fault and elapsed >= args.at and status["state"] == "running":
            body = {"az": args.az} if fault == "zone-down" else {"shard": args.shard}
            answer = api.post(f"/demo/runs/current/{fault}", json=body, headers=token)
            print(f"{elapsed:5.1f}s  {fault} {body}: {answer.status_code}")
            fault = None
        if elapsed - printed >= 3 or status["state"] == "done":
            printed = elapsed
            print(f"{elapsed:5.1f}s  {status['state']:9}  reads {_short(status['reads'])}"
                  f"  writes {_short(status['writes'])}  db peak {status['db']['peak']}"
                  f"/{status['db']['cap']}  redirects {_short(status.get('redirects', {}))}"
                  f"  primaries {status.get('primaries')}")  # fmt: skip
        if status["state"] == "done":
            break
        time.sleep(0.5)
    board = status["scoreboard"]
    if board is None:
        print("the run failed before its scoreboard: see the storm's log", file=sys.stderr)
        return 1
    print(json.dumps({k: v for k, v in board.items() if k != "checks"}, indent=2))
    for check, ok in board["checks"].items():
        print(f"  {'PASS' if ok else 'FAIL'}  {check}")
    return 0 if board["passed"] else 1


def _short(counts: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "-"


if __name__ == "__main__":
    sys.exit(main())
