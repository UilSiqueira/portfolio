"""The streaming runtime client against a fake Lambda Runtime API on localhost."""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from legal_chat.stream_runtime import PRELUDE_TYPE, SEPARATOR, Runtime, serve

EVENT = {"rawPath": "/api/ask/stream", "requestContext": {"http": {"method": "POST"}}}


class FakeApi(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):  # quiet
        pass

    def do_GET(self):
        body = json.dumps(EVENT).encode()
        self.send_response(200)
        self.send_header("Lambda-Runtime-Aws-Request-Id", "req-1")
        self.send_header("Lambda-Runtime-Trace-Id", "Root=1-abc")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        chunks, trailers = [], {}
        if self.headers.get("Transfer-Encoding") == "chunked":
            while True:
                size = int(self.rfile.readline().strip(), 16)
                if size == 0:
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            while line := self.rfile.readline().strip():
                name, _, value = line.decode().partition(": ")
                trailers[name] = value
        else:
            chunks.append(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        self.seen.append({"path": self.path, "headers": dict(self.headers), "chunks": chunks,
                          "trailers": trailers})  # fmt: skip
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def api():
    FakeApi.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Runtime(f"127.0.0.1:{server.server_address[1]}"), FakeApi.seen
    server.shutdown()


def test_a_response_streams_after_the_prelude(api):
    runtime, seen = api
    got = []

    def handler(event, context):
        got.append(event)
        return 200, {"content-type": "application/x-ndjson"}, iter([b'{"a":1}\n', b'{"b":2}\n'])

    serve(runtime, handler, invocations=1)
    post = seen[0]
    assert got == [EVENT] and post["path"].endswith("/runtime/invocation/req-1/response")
    assert post["headers"]["Lambda-Runtime-Function-Response-Mode"] == "streaming"
    assert post["headers"]["Content-Type"] == PRELUDE_TYPE
    prelude = json.loads(post["chunks"][0])
    assert prelude == {"statusCode": 200, "headers": {"content-type": "application/x-ndjson"},
                       "cookies": []}  # fmt: skip
    assert post["chunks"][1] == SEPARATOR
    assert post["chunks"][2:] == [b'{"a":1}\n', b'{"b":2}\n'] and post["trailers"] == {}


def test_a_cookie_goes_in_the_prelude_cookies_not_in_the_headers(api):
    runtime, seen = api
    cookie = "__Host-session=abc; Path=/; Secure; HttpOnly; SameSite=Strict"

    def handler(event, context):
        return 200, {"content-type": "application/json", "set-cookie": [cookie]}, [b"{}"]

    serve(runtime, handler, invocations=1)
    prelude = json.loads(seen[0]["chunks"][0])
    assert prelude == {"statusCode": 200, "headers": {"content-type": "application/json"},
                       "cookies": [cookie]}  # fmt: skip


def test_an_error_mid_stream_goes_in_the_trailers_not_to_the_client(api, capsys):
    runtime, seen = api

    def parts():
        yield b"first\n"
        raise RuntimeError("secret detail")

    serve(runtime, lambda event, context: (200, {}, parts()), invocations=1)
    post = seen[0]
    assert post["chunks"][2:] == [b"first\n"]
    assert post["trailers"]["Lambda-Runtime-Function-Error-Type"] == "Runtime.RuntimeError"
    body = json.loads(base64.b64decode(post["trailers"]["Lambda-Runtime-Function-Error-Body"]))
    assert body == {"errorType": "Runtime.RuntimeError"}
    assert "secret" not in repr(seen) + capsys.readouterr().out


def test_an_error_before_any_byte_uses_the_error_path(api):
    runtime, seen = api

    def handler(event, context):
        raise ValueError("secret detail")

    serve(runtime, handler, invocations=1)
    assert seen[0]["path"].endswith("/runtime/invocation/req-1/error")
    assert json.loads(seen[0]["chunks"][0]) == {"errorType": "Runtime.ValueError",
                                                 "errorMessage": "Runtime.ValueError"}  # fmt: skip


def test_the_app_handler_through_the_runtime(api, monkeypatch):
    from legal_chat import app

    if not (app.DATA_DIR / "chunks.jsonl").exists():
        pytest.skip("run `make ingest` first")
    runtime, seen = api
    page = {"rawPath": "/", "requestContext": {"http": {"method": "GET"}}}
    monkeypatch.setattr(runtime, "next", lambda: ("req-1", page))
    serve(runtime, app.stream_handler, invocations=1)
    prelude = json.loads(seen[0]["chunks"][0])
    assert prelude["statusCode"] == 200 and prelude["headers"]["content-type"].startswith(
        "text/html"
    )
    assert b"<html" in b"".join(seen[0]["chunks"][2:])
