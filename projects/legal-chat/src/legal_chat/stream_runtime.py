"""A Lambda runtime client that streams responses, in the standard library (ADR-0020).

Lambda streams a response only from Node.js managed runtimes; other languages need a
custom runtime or the Lambda Web Adapter. This module is the custom runtime: the managed
Python runtime starts it through `AWS_LAMBDA_EXEC_WRAPPER` (`lambda/stream-runtime`), in
place of its own client, and it talks to the Runtime API itself:

1. `GET /runtime/invocation/next` gives the event (a function URL request, payload 2.0);
2. `app.stream_handler` returns the status, the headers and the body in parts;
3. `POST /runtime/invocation/{id}/response` with `Lambda-Runtime-Function-Response-Mode:
   streaming` and chunked transfer encoding (the Runtime API docs). For a function URL the
   body starts with a JSON prelude (`statusCode`, `headers`, `cookies`) and 8 NUL bytes,
   with the content type `application/vnd.awslambda.http-integration-response`: what the
   AWS Rust runtime (`lambda_runtime`, `streaming.rs`) and the Lambda Web Adapter send.
   Each part is written as it comes, so the page sees each checked sentence at once;
4. an error before the first part goes to `/error`; one after it ends the stream with the
   `Lambda-Runtime-Function-Error-Type` and `-Body` trailers (the Runtime API docs).

Nothing of the event, the error message or the stack is sent to the client.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import sys
from collections.abc import Callable, Iterable

API_VERSION = "2018-06-01"
PRELUDE_TYPE = "application/vnd.awslambda.http-integration-response"
SEPARATOR = b"\x00" * 8
ERROR_TYPE, ERROR_BODY = "Lambda-Runtime-Function-Error-Type", "Lambda-Runtime-Function-Error-Body"

Handler = Callable[[dict, object], "tuple[int, dict, Iterable[bytes]]"]


class Runtime:
    def __init__(self, api: str) -> None:
        host, _, port = api.partition(":")
        self.host, self.port = host, int(port or 80)

    def _connection(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self.host, self.port, timeout=None)

    def _post(self, path: str, body: bytes, headers: dict | None = None) -> None:
        connection = self._connection()
        connection.request("POST", f"/{API_VERSION}/runtime/{path}", body=body,
                           headers=headers or {})  # fmt: skip
        connection.getresponse().read()
        connection.close()

    def next(self) -> tuple[str, dict]:
        connection = self._connection()
        connection.request("GET", f"/{API_VERSION}/runtime/invocation/next")
        response = connection.getresponse()
        body = response.read()
        connection.close()
        if trace := response.getheader("Lambda-Runtime-Trace-Id"):
            os.environ["_X_AMZN_TRACE_ID"] = trace
        return response.getheader("Lambda-Runtime-Aws-Request-Id") or "", json.loads(body)

    def error(self, path: str, kind: str) -> None:
        body = json.dumps({"errorType": kind, "errorMessage": kind}).encode()
        self._post(path, body, {"Lambda-Runtime-Function-Error-Type": kind,
                                "content-type": "application/json"})  # fmt: skip

    def respond(self, request_id: str, status: int, headers: dict, body: Iterable[bytes]) -> None:
        """The prelude, then each part as its own chunk; an error mid-stream goes in the
        trailers. The parts iterator is read only here, so the handler's work happens as
        the response is written."""
        connection = self._connection()
        connection.putrequest("POST", f"/{API_VERSION}/runtime/invocation/{request_id}/response",
                              skip_accept_encoding=True)  # fmt: skip
        connection.putheader("Lambda-Runtime-Function-Response-Mode", "streaming")
        connection.putheader("Transfer-Encoding", "chunked")
        connection.putheader("Content-Type", PRELUDE_TYPE)
        connection.putheader("Trailer", f"{ERROR_TYPE}, {ERROR_BODY}")
        connection.endheaders()

        def chunk(data: bytes) -> None:
            if data:
                connection.send(f"{len(data):x}\r\n".encode() + data + b"\r\n")

        # A function URL takes cookies in their own field, not as a set-cookie header.
        headers = dict(headers)
        cookies = headers.pop("set-cookie", [])
        prelude = {"statusCode": status, "headers": headers,
                   "cookies": [cookies] if isinstance(cookies, str) else list(cookies)}  # fmt: skip
        chunk(json.dumps(prelude).encode())
        chunk(SEPARATOR)
        trailers = b""
        try:
            for part in body:
                chunk(part)
        except Exception as error:  # noqa: BLE001 - reported to Lambda, not to the client
            kind = f"Runtime.{type(error).__name__}"
            detail = base64.b64encode(json.dumps({"errorType": kind}).encode()).decode()
            trailers = f"{ERROR_TYPE}: {kind}\r\n{ERROR_BODY}: {detail}\r\n".encode()
            print(json.dumps({"event": "error", "type": type(error).__name__, "where": "stream"}))
        connection.send(b"0\r\n" + trailers + b"\r\n")
        connection.getresponse().read()
        connection.close()


def serve(runtime: Runtime, handler: Handler, invocations: int | None = None) -> None:
    """Answer invocations one at a time; `invocations` bounds the loop (tests)."""
    done = 0
    while invocations is None or done < invocations:
        request_id, event = runtime.next()
        try:
            status, headers, body = handler(event, None)
        except Exception as error:  # noqa: BLE001 - before any byte: Lambda's own error path
            print(json.dumps({"event": "error", "type": type(error).__name__, "where": "handler"}))
            runtime.error(f"invocation/{request_id}/error", f"Runtime.{type(error).__name__}")
        else:
            runtime.respond(request_id, status, headers, body)
        done += 1


def main() -> None:
    runtime = Runtime(os.environ["AWS_LAMBDA_RUNTIME_API"])
    try:
        from legal_chat import app  # the init phase: the module warms the service up
    except Exception as error:  # noqa: BLE001
        runtime.error("init/error", f"Runtime.{type(error).__name__}")
        sys.exit(1)
    serve(runtime, app.stream_handler)


if __name__ == "__main__":
    main()
