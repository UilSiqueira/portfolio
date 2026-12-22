"""HTTP entry point (Lambda Function URL, payload format 2.0).

What it runs:

- retrieval: with `LEGAL_CHAT_EMBEDDINGS` set (the deployed app: `cohere-v4-1024`), the
  question is embedded on Bedrock and searched by meaning; the full input gate (rules plus
  topic) runs on that vector. When the embedding call fails, or the variable is empty (local
  runs, tests), the rule gate and BM25 take over (ADR-0007);
- answer: with `LEGAL_CHAT_MODEL` set, a model writes it, within the daily ceiling on
  model calls: a bare Claude id (`claude-...`) through Claude Platform on AWS
  (`generation/claude.py`, ADR-0017), any other id on Bedrock (`generation/bedrock.py`,
  ADR-0018). Without it, or past the ceiling, "sources only". The page says which
  (`data-mode`), since where the question goes and how long it is kept differ.

Routes: `GET /` (page), `GET /app.js`, `GET /app.css`, `GET /demos/chat` ("inside an answer",
static, over a recording), `POST /api/ask` (JSON) and `POST /api/ask/stream` (NDJSON: one
`part` line per checked part of the answer, then an `end` line with what `/api/ask`
returns; ADR-0020). Every answer logs one JSON line with the masked trace; the raw
question is never logged.

The access flow (ADR-0022), on when `LEGAL_CHAT_ACCESS_TABLE` is set: `POST
/api/access/start` (email, the transfer checkbox; sends the code and the link),
`/api/access/code` and `/api/access/link` (open a session: the `__Host-session` cookie),
`GET /api/access/me` (the address and questions left), `POST /api/access/signout` and
`/api/access/delete` ("Apagar meus dados"). With it on, only a signed-in question reaches
the answer model, and each takes one of the address's 10 (access.py); without a session,
"sources only" (`no-session`).

In Lambda the function URL streams (`RESPONSE_STREAM`), so `stream_runtime.py` runs in
place of the managed runtime client and calls `stream_handler`; `handler` stays the
buffered entry point for tests and local runs.
"""

import base64
import json
import os
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, replace
from functools import lru_cache
from html import escape
from pathlib import Path

from legal_chat.access import QUESTIONS, SESSION_TTL, AccessStore, Refused, normalize, per_question
from legal_chat.answer import Generate, Response, respond
from legal_chat.corpus.schema import LegalChunk
from legal_chat.embeddings.cache import VECTORS_DIR, VectorCache
from legal_chat.guardrails.grounding import GroundingCheck
from legal_chat.guardrails.scope import MAX_CHARS, PARAMS, RuleGate, ScopeGate, anchor_texts
from legal_chat.quota import VISITOR_QUESTIONS, DailyCap, VisitorQuota
from legal_chat.retrieval.bm25 import BM25Retriever
from legal_chat.retrieval.semantic import EmbedQuery, Semantic
from legal_chat.retrieval.text import analyzer
from legal_chat.retrieval.vector import VectorRetriever
from legal_chat.stats import DailyStats, answer_counters
from legal_chat.stream import as_stream, respond_stream
from legal_chat.translate import Translated, translate
from legal_chat.translate import trace as translation_trace

DATA_DIR = Path(
    os.environ.get("LEGAL_CHAT_DATA_DIR") or Path(__file__).resolve().parents[2] / "build"
)
WEB_DIR = Path(__file__).resolve().parent / "web"
# LGPD contact channel shown on the page (docs/governance/data-protection-legal-chat.md).
# Set by Terraform from an SSM parameter (infra/bootstrap), so the address is in neither the
# repo nor the CI configuration.
CONTACT = os.environ.get("LEGAL_CHAT_CONTACT", "").strip()
# The query embedding model (a key of embeddings.bedrock.COHERE_MODELS); empty: BM25 only.
EMBEDDINGS = os.environ.get("LEGAL_CHAT_EMBEDDINGS", "").strip()
# The daily ceiling on model calls (quota.py). Without a table the model is never called.
QUOTA_TABLE = os.environ.get("LEGAL_CHAT_QUOTA_TABLE", "").strip()
DAILY_MODEL_CALLS = int(os.environ.get("LEGAL_CHAT_DAILY_MODEL_CALLS") or 0)
# The answer model, chosen by the eval (evals/answers.py): a Bedrock model or profile id,
# or a bare Claude id for Claude Platform on AWS; empty: sources only.
MODEL = os.environ.get("LEGAL_CHAT_MODEL", "").strip()
# The grounding check after each written answer (ADR-0019): "on" or "off"; Bedrock models
# only for now. Off, a written answer is shown once the code checks pass.
GROUNDING = os.environ.get("LEGAL_CHAT_GROUNDING", "off").strip() == "on"
# The model that checks; empty: the answer model checks its own answer.
GROUNDING_MODEL = os.environ.get("LEGAL_CHAT_GROUNDING_MODEL", "").strip()
# The model that checks the answers saying what the law does not say (grounding.ABSENCE);
# empty: the answer model, when another model checks.
CAREFUL_MODEL = os.environ.get("LEGAL_CHAT_CAREFUL_MODEL", "").strip()
# The access flow (ADR-0022): its table; empty, the flow is off and the chat is open to
# everyone within the daily cap, as before. The sender is the contact address (ADR-0014).
ACCESS_TABLE = os.environ.get("LEGAL_CHAT_ACCESS_TABLE", "").strip()
GMAIL_PASSWORD_PARAMETER = os.environ.get(
    "LEGAL_CHAT_GMAIL_PASSWORD_PARAMETER", "/portfolio/access/gmail-app-password"
)
# The key of the hashes of IPs and of deleted addresses (access.py), and of the visitors of
# the open chat (quota.VisitorQuota).
HASH_KEY_PARAMETER = os.environ.get("LEGAL_CHAT_HASH_KEY_PARAMETER", "/portfolio/access/hash-key")
# With the sign-in off, questions a visitor (an HMAC of the day and the IP) gets from the
# model per UTC day, before the daily cap (ADR-0022, updated 2026-12-22).
VISITOR_LIMIT = int(os.environ.get("LEGAL_CHAT_VISITOR_QUESTIONS") or VISITOR_QUESTIONS)
COOKIE = "__Host-session"
GROUNDING_READ_TIMEOUT_S = 25  # with GROUNDING_START_BY_S (answer.py), within the 60 s
STREAM_PATH = "/api/ask/stream"
MAX_BODY = 8 * 1024  # bytes; the question itself is capped at MAX_CHARS by the gate
LANGS = ("pt", "en")
SECURITY_HEADERS = {
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/events.js": ("events.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    # "Inside an answer": a static page over a recording (scripts/record_inside.py).
    "/demos/chat": ("inside/index.html", "text/html; charset=utf-8"),
    "/demos/chat/": ("inside/index.html", "text/html; charset=utf-8"),
    "/demos/chat/inside.js": ("inside/inside.js", "text/javascript; charset=utf-8"),
    "/demos/chat/model.js": ("inside/model.js", "text/javascript; charset=utf-8"),
    "/demos/chat/inside.css": ("inside/inside.css", "text/css; charset=utf-8"),
    "/demos/chat/recording.json": ("inside/recording.json", "application/json"),
}


def bedrock_embed(key: str) -> EmbedQuery:
    """Query embeddings on Bedrock, with timeouts that fit the function's 10 s: at most two
    attempts of about 3 s each, then the BM25 fallback answers."""
    import boto3
    from botocore.config import Config

    from legal_chat.embeddings.bedrock import REGION, CohereEmbedder

    config = Config(connect_timeout=1, read_timeout=2,
                    retries={"mode": "standard", "max_attempts": 2})  # fmt: skip
    embedder = CohereEmbedder(key, boto3.client("bedrock-runtime", region_name=REGION,
                                                config=config))  # fmt: skip
    return lambda question: embedder.embed([question], role="query")[0]


def semantic(key: str, chunks: list[LegalChunk], data_dir: Path, gate: RuleGate,
             bm25: BM25Retriever, embed: EmbedQuery | None = None) -> Semantic | None:  # fmt: skip
    """Search by meaning, if the chunk and anchor vectors for `key` are all available: the
    packaged file in the Lambda, the committed cache locally. None means BM25 only."""
    directory = data_dir if (data_dir / f"{key}.jsonl").exists() else VECTORS_DIR
    cache = VectorCache(key, directory)
    chunk_vectors = [v for chunk in chunks if (v := cache.get(chunk.context_text)) is not None]
    part_vectors = [[cache.get(text) for text in chunk.parts] for chunk in chunks]
    if any(v is None for vectors in part_vectors for v in vectors):
        print(json.dumps({"event": "part-vectors-unavailable", "model": key}))
        part_vectors = None  # whole articles only
    anchors = {text: v for text in anchor_texts() if (v := cache.get(text)) is not None}
    if key not in PARAMS or len(chunk_vectors) < len(chunks) or len(anchors) < len(anchor_texts()):
        print(json.dumps({"event": "embeddings-unavailable", "model": key}))
        return None
    vectors = VectorRetriever(chunks, chunk_vectors, None, f"vector-{key}", part_vectors)  # type: ignore[arg-type]
    scope = ScopeGate(gate.known_ids, gate.vetoed_ids, anchors, PARAMS[key])
    return Semantic(key, vectors, scope, bm25, embed or bedrock_embed(key))


Allow = Callable[[], str | None]


class Service:
    """Loaded once per Lambda instance (cold start): chunks, indexes and gates."""

    def __init__(self, data_dir: Path, embeddings: str = "", embed: EmbedQuery | None = None,
                 generate: Generate | None = None, checker: Generate | None = None,
                 careful: Generate | None = None) -> None:  # fmt: skip
        with (data_dir / "chunks.jsonl").open(encoding="utf-8") as lines:
            chunks = [LegalChunk.from_dict(json.loads(line)) for line in lines if line.strip()]
        report = json.loads((data_dir / "ingest-report.json").read_text(encoding="utf-8"))
        self.chunks = {chunk.id: chunk for chunk in chunks}
        self.retriever = BM25Retriever(chunks, analyzer(stem=True), name="bm25")
        vetoed = {i for norm in report["norms"].values() for i in norm["skipped_vetoed_or_revoked"]}
        self.gate = RuleGate(set(self.chunks), vetoed)
        self.semantic = (
            semantic(embeddings, chunks, data_dir, self.gate, self.retriever, embed)
            if embeddings
            else None
        )
        self.snapshot = report["snapshot"]
        cap = DailyCap(QUOTA_TABLE, DAILY_MODEL_CALLS) if QUOTA_TABLE else None
        self.allow_model = cap.take if cap else lambda: "no-cap"  # the global daily cap
        self.generate = generate
        self.checker, self.careful = checker, careful
        self.ground = GroundingCheck(checker, self.chunks, careful=careful) if checker else None

    def _search(self) -> tuple:
        if self.semantic:
            lookup = self.semantic.lookup()
            return lookup, lookup.screen, lookup.search, lambda: lookup.retriever
        return None, self.gate.screen, self.retriever.search, None

    def ask(self, question: str, lang: str, allow: Allow | None = None) -> dict:
        """`allow` replaces the daily cap for this question (the access flow's quota)."""
        lookup, screen, search, used = self._search()
        allow_model = allow or self.allow_model
        response = respond(
            question,
            screen=screen,
            search=search,
            chunks=self.chunks,
            generate=self.generate,
            lang=lang,
            retriever=used,
            allow_model=allow_model,
            ground=self.ground,
            relevance=lookup.relevance if lookup else None,
        )
        if self._translates(lang, response):
            result = self._translate(response.text, allow_model)
            response = self._translated(response, [result], result.text)
        return self._finish(response, lookup, lang=lang)

    # An English page reads the checked Portuguese answer translated (translate.py).
    def _translates(self, lang: str, response: Response) -> bool:
        return lang == "en" and self.generate is not None and response.kind == "generated"

    def _translate(self, text: str, allow_model: Allow) -> Translated:
        assert self.generate is not None
        return translate(text, self.generate, allow_model)

    @staticmethod
    def _translated(response: Response, results: list[Translated], text: str) -> Response:
        trace = response.trace | {"translation": translation_trace(results)}
        return replace(response, text=text, trace=trace)

    def ask_stream(self, question: str, lang: str, allow: Allow | None = None) -> Iterator[dict]:
        """The answer as events: `{"type": "part", "text"}` for each checked part, then
        `{"type": "end", ...}` with what `ask` returns (ADR-0020)."""
        lookup, screen, search, used = self._search()
        generate, stream = self.generate, None
        if generate is not None:  # Bedrock streams; a client without a stream sends it whole
            stream = getattr(generate, "stream", None) or as_stream(generate)
        allow_model = allow or self.allow_model
        english = lang == "en" and self.generate is not None
        sent: list[str] = []  # the checked parts, in Portuguese
        shown: list[Translated] = []  # what the page got for each
        for event in respond_stream(
            question,
            screen=screen,
            search=search,
            chunks=self.chunks,
            stream=stream,
            lang=lang,
            retriever=used,
            allow_model=allow_model,
            ground=self.ground,
            relevance=lookup.relevance if lookup else None,
        ):
            if isinstance(event, Response):
                if english and shown:
                    event = self._stream_end(event, sent, shown)
                yield {"type": "end", **self._finish(event, lookup, streamed=True, lang=lang)}
            elif english:
                result = self._translate(event, allow_model)
                sent.append(event)
                shown.append(result)
                yield {"type": "part", "text": result.text}
            else:
                yield {"type": "part", "text": event}

    def _stream_end(self, response: Response, sent: list[str],
                    shown: list[Translated]) -> Response:  # fmt: skip
        """The final text as the page showed it: the translated parts, then whatever the
        answer adds after them (the line saying the rest was left out, already in English).
        The page replaces the parts with this text, so it must match them."""
        released = "".join(sent)
        if not response.text.startswith(released):  # not expected; keep the checked text
            return response
        return self._translated(
            response, shown, "".join(r.text for r in shown) + response.text[len(released) :]
        )

    def _finish(self, response: Response, lookup: object, streamed: bool = False,
                lang: str = "pt") -> dict:  # fmt: skip
        trace = response.trace | (lookup.trace() if lookup else {"retriever": "bm25"})
        print(json.dumps({"event": "answer", "streamed": streamed, **trace}, ensure_ascii=False))
        if counters := chat_stats():
            counters.add(answer_counters(response.kind, response.reason, lang))
        return {
            "kind": response.kind,
            "text": response.text,
            "notice": response.notice,
            "sources": [asdict(source) for source in response.sources],
            "reason": response.reason,
            "mode": "model" if self.generate else "preview",
            "retrieval": {"bm25": "keyword", None: None}.get(trace.get("retriever"), "meaning"),
            "snapshot": self.snapshot,
        }


def provider(model: str) -> str:
    """Which path a model id takes: bare Claude ids exist only on Claude Platform on AWS;
    Bedrock ids carry their provider (`mistral.`, `us.amazon.`...)."""
    return "claude" if model.startswith("claude-") else "bedrock"


def answer_model(model: str) -> Generate:
    if provider(model) == "claude":
        from legal_chat.generation.claude import Claude

        return Claude(model)
    from legal_chat.generation.bedrock import Bedrock

    return Bedrock(model)


def grounding_model(model: str, checker: str = "") -> Generate | None:
    """The checker (the answer model when empty) through its own client: a longer read
    timeout and no retry, so it ends within the function's timeout (ADR-0019)."""
    checker = checker or model
    if not (GROUNDING and model) or provider(checker) != "bedrock":
        return None
    from legal_chat.generation.bedrock import Bedrock

    return Bedrock(checker, max_tokens=1500, read_timeout=GROUNDING_READ_TIMEOUT_S,
                   max_attempts=1)  # fmt: skip


def careful_model_id(model: str, checker: str, careful: str) -> str:
    """Who checks the answers that say what the law does not say (grounding.ABSENCE):
    `careful` if set, else the answer model when a faster checker of its own does the
    rest; empty when that would be the checker itself."""
    chosen = careful or (model if checker and checker != model else "")
    return "" if chosen == (checker or model) else chosen


@lru_cache(maxsize=1)
def service() -> Service:
    careful = careful_model_id(MODEL, GROUNDING_MODEL, CAREFUL_MODEL)
    return Service(DATA_DIR, EMBEDDINGS, generate=answer_model(MODEL) if MODEL else None,
                   checker=grounding_model(MODEL, GROUNDING_MODEL),
                   careful=grounding_model(MODEL, careful) if careful else None)  # fmt: skip


WARMUP_TEXT = "direito do consumidor"  # a few tokens: well under US$ 0.000001 per cold start


def warm_up() -> None:
    """Build the service, open the Bedrock connection and build the Claude client (the SDK
    import and the credential lookup, no model call) during the Lambda init phase, so the
    first visitor of a new instance does not wait for them (measured: ~2.7 s before). A
    failure here is logged and ignored: the request path has its own fallback."""
    started = time.perf_counter()
    try:
        current = service()
        if current.semantic:
            current.semantic.embed(WARMUP_TEXT)
        for client_of in (current.generate, current.checker, current.careful):
            if client_of is not None:
                client_of.client  # noqa: B018 - builds the client
        error = None
    except Exception as failure:  # never fail the init phase: the handler still works
        error = type(failure).__name__
    ms = round((time.perf_counter() - started) * 1000)
    print(json.dumps({"event": "warm-up", "ms": ms, "error": error}))


@lru_cache(maxsize=1)
def _page() -> str:
    """The page, with the contact footer filled in server-side (or left out), the mode (the
    texts about the model and about where the question goes differ, `app.css`) and whether
    the access flow is on."""
    footer = ""
    if CONTACT:
        address = escape(CONTACT)
        footer = (
            '<footer><span data-i18n="contact">Dúvidas ou pedidos sobre seus dados '
            f'(acesso, exclusão):</span> <a href="mailto:{address}">{address}</a></footer>'
        )
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8").replace("<!--contact-->", footer)
    mode = provider(MODEL) if MODEL else "preview"
    access = "on" if ACCESS_TABLE else "off"  # the sign-in box shows only with the flow on
    return page.replace('data-mode="preview"', f'data-mode="{mode}" data-access="{access}"')


def _reply(status: int, body: str, content_type: str, cache: str = "no-store") -> dict:
    headers = {"content-type": content_type, "cache-control": cache, **SECURITY_HEADERS}
    return {"statusCode": status, "headers": headers, "body": body}


def _json(status: int, data: dict) -> dict:
    return _reply(status, json.dumps(data, ensure_ascii=False), "application/json")


def _question(event: dict) -> tuple[str, str] | dict:
    """The question and language of a POST, or the error reply."""
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", errors="replace")
    if len(body.encode("utf-8")) > MAX_BODY:
        return _json(413, {"error": "too-large", "max_chars": MAX_CHARS})
    try:
        data = json.loads(body)
        question, lang = data["question"], data.get("lang", "pt")
    except (ValueError, KeyError, TypeError):
        return _json(400, {"error": "expected JSON with a 'question' string"})
    if not isinstance(question, str):
        return _json(400, {"error": "expected JSON with a 'question' string"})
    return question, lang if lang in LANGS else "pt"


@lru_cache(maxsize=1)
def access_store() -> AccessStore | None:
    """The access flow's store, or None when the flow is off."""
    if not ACCESS_TABLE:
        return None
    from legal_chat.mailer import ssm_parameter

    key = ssm_parameter(HASH_KEY_PARAMETER)
    return AccessStore(ACCESS_TABLE, lru_cache(maxsize=1)(lambda: key().encode()))


@lru_cache(maxsize=1)
def mailer():  # noqa: ANN201 - mailer.GmailSender, imported only when the flow is on
    from legal_chat.mailer import GmailSender, ssm_parameter

    return GmailSender(CONTACT, ssm_parameter(GMAIL_PASSWORD_PARAMETER))


def _cookie(event: dict) -> str:
    """The session cookie's value: payload 2.0 lists cookies apart from the headers."""
    cookies = event.get("cookies") or [(event.get("headers") or {}).get("cookie", "")]
    for line in cookies:
        for part in line.split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
    return ""


def _session_cookie(token: str, max_age: int) -> str:
    return f"{COOKIE}={token}; Path=/; Max-Age={max_age}; Secure; HttpOnly; SameSite=Strict"


@lru_cache(maxsize=1)
def chat_stats() -> DailyStats | None:
    """The panel's daily counters (stats.py), in the counter table; None without it."""
    return DailyStats(QUOTA_TABLE) if QUOTA_TABLE else None


@lru_cache(maxsize=1)
def visitor_quota() -> VisitorQuota | None:
    """The open chat's per-visitor quota, or None without the counter table (no model)."""
    if ACCESS_TABLE or not QUOTA_TABLE:
        return None
    from legal_chat.mailer import ssm_parameter

    key = ssm_parameter(HASH_KEY_PARAMETER)
    counters = chat_stats()

    def new_visitor() -> None:
        if counters:
            counters.add({"visitors": 1})

    hash_key = lru_cache(maxsize=1)(lambda: key().encode())
    return VisitorQuota(QUOTA_TABLE, VISITOR_LIMIT, hash_key, on_new_visitor=new_visitor)


def _allow(event: dict) -> Allow | None:
    """The question's own allowance (access.per_question): with the sign-in on, one of the
    signed-in address's questions, or a refusal; off, one of the visitor's questions of
    the day. Then the daily cap. None: the daily cap alone."""
    store = access_store()
    if store is None:
        quota = visitor_quota()
        if quota is None:
            return None
        ip = str(event.get("requestContext", {}).get("http", {}).get("sourceIp", "")) or "unknown"
        cap = service().allow_model
        return per_question(lambda: quota.take(ip), lambda: quota.give_back(ip), cap)
    try:
        key = store.session(_cookie(event))
    except Exception as error:  # fails closed: sources only
        print(json.dumps({"event": "error", "type": type(error).__name__, "path": "session"}))
        return lambda: "access-unavailable"
    if key is None:
        return lambda: "no-session"
    cap = service().allow_model
    return per_question(lambda: store.take_question(key), lambda: store.give_back(key), cap)


def _usage(store: AccessStore, key: str | None) -> dict:
    usage = store.usage(key) if key else None
    if usage is None:
        return {"signed_in": False, "questions": QUESTIONS}
    return {"signed_in": True, "email": usage.address, "questions": QUESTIONS,
            "questions_left": usage.questions_left, "window_ends_at": usage.window_ends_at,
            "expires_at": usage.expires_at}  # fmt: skip


def _data(event: dict) -> dict | None:
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8", errors="replace")
    if len(body.encode("utf-8")) > MAX_BODY:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# The HTTP status of each refusal; the page translates the reason.
REFUSED_STATUS = {"too-soon": 429, "address-limit": 429, "ip-limit": 429, "daily-limit": 429,
                  "expired": 401, "wrong-code": 401, "too-many-tries": 401}  # fmt: skip
HOST = re.compile(r"^[a-z0-9.-]+$")


def _access(event: dict, method: str, path: str) -> dict:
    store = access_store()
    if store is None:
        return _json(404, {"error": "not-found"})
    try:
        if method == "GET" and path == "/api/access/me":
            return _json(200, _usage(store, store.session(_cookie(event))))
        headers = event.get("headers") or {}
        if method != "POST" or path not in ACCESS_POSTS:
            return _json(404, {"error": "not-found"})
        # JSON only: a cross-site form cannot send it without a preflight, which fails.
        if not headers.get("content-type", "").startswith("application/json"):
            return _json(415, {"error": "expected JSON"})
        data = _data(event)
        if data is None:
            return _json(400, {"error": "expected a JSON object"})
        return ACCESS_POSTS[path](store, event, data)
    except Refused as refused:
        print(json.dumps({"event": "access", "path": path, "refused": refused.reason}))
        return _json(REFUSED_STATUS.get(refused.reason, 400), {"error": refused.reason})
    except Exception as error:  # DynamoDB, SSM or Gmail: never the address or a trace
        print(json.dumps({"event": "error", "type": type(error).__name__, "path": path}))
        return _json(503, {"error": "unavailable"})


def _start(store: AccessStore, event: dict, data: dict) -> dict:
    address = normalize(str(data.get("email", "")))
    if address is None:
        return _json(400, {"error": "bad-email"})
    if data.get("transfer") is not True:  # the unticked checkbox (art. 33 VIII)
        return _json(400, {"error": "no-consent"})
    lang = data.get("lang") if data.get("lang") in LANGS else "pt"
    context = event.get("requestContext", {})
    host = str(context.get("domainName", "")).lower()
    if not HOST.match(host):
        return _json(400, {"error": "bad-host"})
    started = store.start(address, str(context.get("http", {}).get("sourceIp", "")))
    link = f"https://{host}/#entrar={started.token}" + ("&lang=en" if lang == "en" else "")
    mailer().send(started.address, started.code, link, lang)
    print(json.dumps({"event": "access", "path": "/api/access/start", "sent": True}))
    return _json(200, {"pending": started.pending})


def _signed_in(store: AccessStore, token: str) -> dict:
    reply = _json(200, _usage(store, store.session(token)))
    reply["cookies"] = [_session_cookie(token, int(SESSION_TTL.total_seconds()))]
    print(json.dumps({"event": "access", "path": "signed-in"}))
    return reply


def _code(store: AccessStore, event: dict, data: dict) -> dict:
    pending, code = data.get("pending"), data.get("code")
    if not (isinstance(pending, str) and isinstance(code, str)) or len(pending) > 64:
        return _json(400, {"error": "expected pending and code"})
    return _signed_in(store, store.verify_code(pending, code.strip()))


def _link(store: AccessStore, event: dict, data: dict) -> dict:
    token = data.get("token")
    if not isinstance(token, str) or len(token) > 128:
        return _json(400, {"error": "expected token"})
    return _signed_in(store, store.verify_link(token))


def _signed_out(reply: dict) -> dict:
    reply["cookies"] = [_session_cookie("", 0)]
    return reply


def _signout(store: AccessStore, event: dict, data: dict) -> dict:
    store.sign_out(_cookie(event))
    return _signed_out(_json(200, {"signed_in": False, "questions": QUESTIONS}))


def _delete(store: AccessStore, event: dict, data: dict) -> dict:
    """ "Apagar meus dados": the record of the signed-in address, at once."""
    token = _cookie(event)
    key = store.session(token)
    if key is None:
        return _json(401, {"error": "no-session"})
    store.delete(key, token)
    print(json.dumps({"event": "access", "path": "/api/access/delete", "deleted": True}))
    return _signed_out(_json(200, {"signed_in": False, "questions": QUESTIONS}))


ACCESS_POSTS = {
    "/api/access/start": _start,
    "/api/access/code": _code,
    "/api/access/link": _link,
    "/api/access/signout": _signout,
    "/api/access/delete": _delete,
}


def _ask(event: dict) -> dict:
    asked = _question(event)
    if isinstance(asked, dict):
        return asked
    return _json(200, service().ask(*asked, _allow(event)))


def _events(question: str, lang: str, allow: Allow | None = None) -> Iterator[bytes]:
    try:
        for event in service().ask_stream(question, lang, allow):
            yield (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
    except Exception as error:  # the page shows its own error line; no trace to the client
        print(json.dumps({"event": "error", "type": type(error).__name__, "path": STREAM_PATH}))
        yield (json.dumps({"type": "error"}) + "\n").encode("utf-8")


def stream_handler(event: dict, context: object = None) -> tuple[int, dict, Iterable[bytes]]:
    """The streaming entry point (`stream_runtime.py`): status, headers and the body in
    parts. The answer route streams; every other route is `handler`'s reply in one part."""
    http = event.get("requestContext", {}).get("http", {})
    if http.get("method") == "POST" and event.get("rawPath") == STREAM_PATH:
        asked = _question(event)
        if not isinstance(asked, dict):
            headers = {"content-type": "application/x-ndjson; charset=utf-8",
                       "cache-control": "no-store", **SECURITY_HEADERS}  # fmt: skip
            return 200, headers, _events(*asked, _allow(event))
        reply = asked
    else:
        reply = handler(event, context)
    headers = reply["headers"]
    if cookies := reply.get("cookies"):  # the runtime moves them to the prelude's cookies
        headers = {**headers, "set-cookie": cookies}
    return reply["statusCode"], headers, [reply["body"].encode("utf-8")]


def handler(event: dict, context: object = None) -> dict:
    http = event.get("requestContext", {}).get("http", {})
    method, path = http.get("method", "GET"), event.get("rawPath", "/")
    try:
        if method == "POST" and path == "/api/ask":
            return _ask(event)
        if method == "POST" and path == STREAM_PATH:  # buffered: local runs, a BUFFERED URL
            status, headers, parts = stream_handler(event, context)
            return {"statusCode": status, "headers": headers,
                    "body": b"".join(parts).decode("utf-8")}  # fmt: skip
        if path.startswith("/api/access/"):
            return _access(event, method, path)
        if method in ("GET", "HEAD") and path in STATIC:
            name, content_type = STATIC[path]
            text = _page() if name == "index.html" else (WEB_DIR / name).read_text("utf-8")
            return _reply(200, text, content_type, cache="public, max-age=300")
        return _json(404, {"error": "not-found"})
    except Exception as error:  # never leak a stack trace or the input to the client
        print(json.dumps({"event": "error", "type": type(error).__name__, "path": path}))
        return _json(500, {"error": "internal"})


# Module scope runs once per instance, in the init phase.
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):  # in Lambda only, not in tests or local runs
    warm_up()
