"""Run a "Black Friday" from the terminal against a running app (`make demo` or `make run`):
start a run, add consumers part-way, optionally kill one or take AZ-b's broker down, print
the lag as it drains and the scoreboard at the end.

    python -m payments.blackfriday --orders 600 --seconds 60 --scale-at 30 --consumers 6
"""

import argparse
import json
import sys
import time

import httpx


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    parser.add_argument("--orders", type=int, default=600)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--scale-at", type=float, default=30, help="seconds into the run")
    parser.add_argument("--consumers", type=int, default=6, help="per service, 1 to 8")
    parser.add_argument("--kill-at", type=float, help="kill a payment consumer at this second")
    parser.add_argument(
        "--zone-down-at",
        type=float,
        help="take AZ-b's broker down at this second (needs the zones service)",
    )
    args = parser.parse_args(argv)

    api = httpx.Client(base_url=args.api, timeout=10)
    started = api.post("/demo/runs", json={"orders": args.orders, "seconds": args.seconds})
    if started.status_code != 201:
        print(f"could not start: {started.status_code} {started.text}", file=sys.stderr)
        return 1
    token = {"X-Run-Token": started.json()["control_token"]}
    begin, actions = time.monotonic(), []
    if args.scale_at is not None:
        actions.append((args.scale_at, "consumers", {"count": args.consumers}))
    if args.kill_at is not None:
        actions.append((args.kill_at, "kill", {}))
    if args.zone_down_at is not None:
        actions.append((args.zone_down_at, "zone", {"zone": "az-b", "action": "down"}))
    actions.sort(key=lambda action: action[0])
    shown = -5.0
    while True:
        status = api.get("/demo/runs/current").json()
        elapsed = time.monotonic() - begin
        while actions and elapsed >= actions[0][0]:
            _, path, body = actions.pop(0)
            answer = api.post(f"/demo/runs/current/{path}", json=body, headers=token)
            said = answer.json()
            print(f"{elapsed:5.0f}s  {path} {body or ''}: {said.get('result', said.get('error'))}")
        if status["state"] == "done":
            break
        if elapsed - shown >= 5:
            busy = {group: sum(1 for m in members if m["partitions"])
                    for group, members in status["consumers"].items()}  # fmt: skip
            print(f"{elapsed:5.0f}s  {status['state']:<10} sent {status['sent']:>5}"
                  f"  payment consumers with partitions: {busy.get('payment', 0)}")  # fmt: skip
            shown = elapsed
        time.sleep(1)
    print(json.dumps(status["scoreboard"], indent=2))
    if status["recording"]:
        print(f"recording: {args.api}/demo/recordings/{status['run_id']}")
    return 0 if status["scoreboard"] and status["scoreboard"]["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
