"""Records one real run of each ready-made case, in both languages, for the page to play
when today's live limit is used up (src/ops_agent/web/static/recordings.json).

    make record     # the real model on Bedrock: about US$ 0.02 (aws login)

Each run goes through the same App the Lambda serves, with an in-process DynamoDB (moto),
so the recording is exactly what a visitor would have seen: the reply, every tool call
with the backend's decision, and the orders after the turn.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path

from ops_agent.agent.bedrock import BedrockModel, client
from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.evals.local_store import local_dynamodb
from ops_agent.web.app import PROJECT_DIR, WEB_DIR, App
from ops_agent.web.limits import Limits
from ops_agent.web.scenarios import SCENARIOS
from ops_agent.web.signing import Signer

MODEL = "gpt-oss-120b"
OUT = WEB_DIR / "recordings.json"


def call(app: App, path: str, body: dict) -> dict:
    event = {
        "rawPath": path,
        "requestContext": {"http": {"method": "POST", "sourceIp": "127.0.0.1"}},
        "body": json.dumps(body),
    }
    reply = app.handle(event)
    data = json.loads(reply["body"])
    if reply["statusCode"] != 200:
        raise RuntimeError(f"{path}: {reply['statusCode']} {data}")
    return data


def main() -> None:
    runs: dict[str, dict[str, object]] = {}
    total = 0.0
    with local_dynamodb("ops-agent-record") as db:
        app = App(
            DynamoDBGateway(db, "ops-agent-record"),
            Limits(db, "ops-agent-record", messages_per_ip=1000, daily_cap_usd=1.0),
            Signer(secrets.token_bytes(32)),
            BedrockModel.named(MODEL, client()),
            (PROJECT_DIR / "prompts" / "system-v2.md").read_text("utf-8"),
        )
        for s in SCENARIOS:
            runs[s.id] = {}
            for lang, text in (("pt", s.text_pt), ("en", s.text_en)):
                started = call(app, "/api/start", {"scenario": s.id})
                turn = call(app, "/api/message", {"token": started["token"], "history": "",
                                                  "text": text, "lang": lang})  # fmt: skip
                total += turn["usd"]
                runs[s.id][lang] = {
                    "orders_before": started["orders"],
                    "turns": [{k: turn[k] for k in ("reply", "stop", "handoff", "events",
                                                    "orders", "usd", "seconds")}
                              | {"text": text}],
                }  # fmt: skip
                decisions = [e["decision"] for e in turn["events"] if e["decision"]]
                print(f"{s.id} {lang}: {turn['stop']} {decisions} US$ {turn['usd']:.5f}")
    doc = {
        "model": MODEL,
        "prompt": "system-v2.md",
        "recorded_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "runs": runs,
    }
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(Path.cwd()) if OUT.is_relative_to(Path.cwd()) else OUT}: "
          f"{len(runs)} cases, US$ {total:.4f}")  # fmt: skip


if __name__ == "__main__":
    main()
