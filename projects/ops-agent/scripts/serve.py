"""The page on http://localhost:8082, against an in-process DynamoDB (moto).

    uv run python scripts/serve.py                     # a stand-in model, no AWS, free
    uv run python scripts/serve.py --model gpt-oss-120b  # the real model on Bedrock (paid)

The stand-in looks the orders up and answers with what it found, so the page, the side
panel and the limits can be tried without tokens.
"""

from __future__ import annotations

import argparse
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ops_agent.agent.model import ModelReply, Usage
from ops_agent.dynamodb import DynamoDBGateway
from ops_agent.evals.local_store import local_dynamodb
from ops_agent.web.app import PROJECT_DIR, App
from ops_agent.web.limits import Limits
from ops_agent.web.signing import Signer


class StandIn:
    """list_orders, then a text with the statuses: enough to exercise the page."""

    name = "gpt-oss-120b"

    def reply(self, system: str, messages: list[dict[str, Any]], tools: list[Any]) -> ModelReply:
        last = messages[-1]["content"]
        if last and last[0].get("type") == "tool_result":
            orders = json.loads(last[0]["content"]).get("orders", [])
            found = ", ".join(f"{o['order_id']} ({o['status']})" for o in orders)
            text = f"(stand-in model) I found these orders: **{found}**."
            return ModelReply([{"type": "text", "text": text}], "end_turn", Usage(900, 40))
        use = {"type": "tool_use", "id": "tooluse_" + secrets.token_hex(6),
               "name": "list_orders", "input": {}}  # fmt: skip
        return ModelReply([use], "tool_use", Usage(800, 20))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="stand-in")
    parser.add_argument("--port", type=int, default=8082)
    parser.add_argument("--messages-per-ip", type=int, default=10)
    parser.add_argument("--cap", type=float, default=0.10, help="daily cap in US$")
    args = parser.parse_args()

    with local_dynamodb("ops-agent-local") as db:
        if args.model == "stand-in":
            model: Any = StandIn()
        elif args.model == "off":
            model = None
        else:
            from ops_agent.agent.bedrock import BedrockModel, client

            model = BedrockModel.named(args.model, client())
        app = App(
            DynamoDBGateway(db, "ops-agent-local"),
            Limits(db, "ops-agent-local", messages_per_ip=args.messages_per_ip,
                   daily_cap_usd=args.cap),
            Signer(secrets.token_bytes(32)),
            model,
            (PROJECT_DIR / "prompts" / "system-v2.md").read_text("utf-8"),
            contact="contato@example.com",
        )  # fmt: skip

        class Handler(BaseHTTPRequestHandler):
            def _event(self, method: str) -> dict[str, Any]:
                size = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(size).decode() if size else None
                return {
                    "rawPath": self.path.split("?")[0],
                    "requestContext": {"http": {"method": method,
                                                "sourceIp": self.client_address[0]}},
                    "body": body,
                }  # fmt: skip

            def _send(self, method: str) -> None:
                reply = app.handle(self._event(method))
                body = reply["body"].encode()
                self.send_response(reply["statusCode"])
                for k, v in reply["headers"].items():
                    self.send_header(k, v)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                self._send("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._send("POST")

        print(f"http://localhost:{args.port}  (model: {args.model})")
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
