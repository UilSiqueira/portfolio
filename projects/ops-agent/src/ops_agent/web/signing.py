"""Signed values the page keeps between requests, so the server stores no transcript.

The session token says which demo session and persona the page acts as. The history is
the conversation so far (the loop's messages), compressed and signed together with its
session id: the page cannot edit it, add tool results the backend never produced, or move
it to another session. The key comes from SSM (app.py); a tampered or expired value is
refused, never repaired.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import zlib
from dataclasses import dataclass
from typing import Any


class BadSignature(Exception):
    """The value was not signed with our key, was changed, or has expired."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class Session:
    session_id: str
    persona: str
    expires_at: int  # epoch seconds, the store's TTL for this session
    turns: int = 0  # customer messages so far


class Signer:
    def __init__(self, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("the signing key must have at least 32 bytes")
        self._key = key

    def _mac(self, purpose: str, payload: bytes) -> str:
        return _b64(hmac.new(self._key, purpose.encode() + b"|" + payload, hashlib.sha256).digest())

    def _seal(self, purpose: str, payload: bytes) -> str:
        return f"{_b64(payload)}.{self._mac(purpose, payload)}"

    def _open(self, purpose: str, value: object) -> bytes:
        if not isinstance(value, str) or value.count(".") != 1 or len(value) > 400_000:
            raise BadSignature("malformed")
        body, mac = value.split(".")
        try:
            payload = _unb64(body)
        except ValueError as e:
            raise BadSignature("malformed") from e
        if not hmac.compare_digest(mac, self._mac(purpose, payload)):
            raise BadSignature("bad signature")
        return payload

    def session(self, s: Session) -> str:
        data = {"s": s.session_id, "p": s.persona, "e": s.expires_at, "t": s.turns}
        return self._seal("session", json.dumps(data, separators=(",", ":")).encode())

    def open_session(self, value: object, now: int) -> Session:
        data = json.loads(self._open("session", value))
        s = Session(data["s"], data["p"], int(data["e"]), int(data["t"]))
        if s.expires_at <= now:
            raise BadSignature("expired")
        return s

    def history(self, session_id: str, messages: list[dict[str, Any]]) -> str:
        raw = json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode()
        return self._seal(f"history|{session_id}", zlib.compress(raw, 9))

    def open_history(self, session_id: str, value: object) -> list[dict[str, Any]]:
        if value in (None, ""):
            return []
        packed = self._open(f"history|{session_id}", value)
        messages = json.loads(zlib.decompress(packed, bufsize=1 << 20))
        if not isinstance(messages, list):
            raise BadSignature("not a history")
        return messages

    def ip_key(self, day: str, ip: str) -> str:
        """A keyed hash of the visitor's IP for one day: counts visits, cannot be reversed
        without the key, and a new day gives a new value."""
        return self._mac(f"ip|{day}", ip.encode())[:32]
