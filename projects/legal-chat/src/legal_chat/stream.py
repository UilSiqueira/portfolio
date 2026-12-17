"""The answer streamed sentence by sentence, each part shown only once checked (ADR-0020).

The buffered answer (`answer.respond`) shows nothing until the model has written all of it
and the grounding check has read it: about 5 s at the median. Here the model's text is read
as it is written (`ConverseStream`), cut at sentence ends, and released in parts:

1. a part is whole sentences only, and the text up to its end must pass the same code
   checks as a full answer (no-basis marker, link, second person, citations, quotes from
   the law), and a sentence with no citation is left out. Text with no citation yet, or
   with a quote still open, is held;
2. the grounding check reads **all the text up to the part's end**, not the part alone, so
   the last check is the one the buffered answer runs (ADR-0019, calibrated on whole
   answers). At most `MAX_CHECKS` checks: the first part as soon as it is complete, the
   ones written meanwhile, and the rest once the model stops;
3. what is released is never taken back. If a later part fails, the answer stops there:
   the visitor keeps the checked sentences, a line saying the rest was left out, and the
   sources (kind `partial`). If nothing was released yet, it is "sources only", as today.

The check runs while the model's stream waits in its connection: the text written during
a check is read right after it, so the parts grow with the check's latency.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator

from legal_chat.answer import (
    AI_NOTICE,
    NOTICE,
    Generation,
    Ground,
    Prepared,
    Relevance,
    Response,
    _source,
    checks_trace,
    grounding,
    prepare,
    text_checks,
)
from legal_chat.corpus.schema import LegalChunk
from legal_chat.generation.prompt import NO_BASIS, PromptFile, load, user_message
from legal_chat.guardrails import citations, pii, quotes
from legal_chat.guardrails.scope import Decision
from legal_chat.retrieval.base import Hit

# (system, user) -> the text as written, then the whole answer as a Generation.
GenerateStream = Callable[[str, str], Iterator["str | Generation"]]
MAX_CHECKS = 3
END = citations.SENTENCE_END  # shared with the per-sentence citation rule
THINK_OPEN = "<think>"
CUT = {
    "pt": "O restante da resposta não pôde ser conferido nos textos da lei e foi omitido. "
    "Veja os trechos abaixo.",
    "en": "The rest of the answer could not be checked against the legal texts and was "
    "left out. See the texts below.",
}


def sentence_end(text: str) -> int:
    """Where the last complete sentence of `text` ends (0: none yet)."""
    ends = [match.end() for match in END.finditer(text)]
    return ends[-1] if ends else 0


def visible(text: str) -> str:
    """The text without a reasoning block some models write inline."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    return text.split(THINK_OPEN, 1)[0] if THINK_OPEN in text else text


def as_stream(generate: Callable[[str, str], Generation]) -> GenerateStream:
    """A model without a stream (the Claude client): its whole text, then the answer."""

    def stream(system: str, user: str) -> Iterator[str | Generation]:
        generation = generate(system, user)
        yield generation.text
        yield generation

    return stream


def respond_stream(
    question: str,
    *,
    screen: Callable[[str], Decision],
    search: Callable[[str, int], list[Hit]],
    chunks: dict[str, LegalChunk],
    stream: GenerateStream | None,
    lang: str = "pt",
    k: int = 5,
    prompt: PromptFile | None = None,
    retriever: Callable[[], str | None] | None = None,
    allow_model: Callable[[], str | None] | None = None,
    ground: Ground | None = None,
    max_checks: int = MAX_CHECKS,
    relevance: Relevance | None = None,
) -> Iterator[str | Response]:
    """Yields each released part of the answer (rendered: "(CDC, art. 49)"), then the
    final `Response`, whose text is the whole answer as shown, as in `respond`."""
    prompt = prompt or load()
    ready = prepare(question, screen=screen, search=search, chunks=chunks, lang=lang, k=k,
                    prompt=prompt, retriever=retriever, relevance=relevance)  # fmt: skip
    if isinstance(ready, Response):
        yield ready
        return
    trace = ready.trace
    if stream is None:
        yield ready.sources_only("no-model")
        return
    if allow_model and (refused := allow_model()):
        yield ready.sources_only(refused)
        return
    run = _Run(ready, chunks, allow_model, ground, max_checks)
    text, generation = "", None
    try:
        for item in stream(prompt.system, user_message(pii.mask(question), ready.sent)):
            if isinstance(item, Generation):
                generation = item
                break
            # More text arrived, so the model is still writing: the text before it may go
            # out now (a model that sends everything at once gets one check, at the end).
            if text and run.checks < max_checks - 1:
                if part := run.release(visible(text), final=False):
                    yield part
                if run.failed:
                    break
            text += item
    except Exception as error:  # the client already retried; a broken stream ends here
        trace["error"] = type(error).__name__
        yield run.end("model-error")
        return
    if generation is not None:
        trace["stop_reason"] = generation.stop_reason
        if generation.usage:
            trace["usage"] = generation.usage
    if run.failed:
        yield run.end(run.failed)
        return
    if generation is None:
        yield run.end("stopped:no-end")
        return
    if generation.stop_reason != "end_turn":
        yield run.end(f"stopped:{generation.stop_reason}")
        return
    if generation.text.strip() in (NO_BASIS, ""):
        yield run.end("no-basis")
        return
    # The streamed text, not the Generation's (stripped), so the released offsets hold.
    if part := run.release(visible(text), final=True):
        yield part
    yield run.end(run.failed)


class _Run:
    """What one streamed answer has released and checked so far."""

    def __init__(self, ready: Prepared, chunks: dict[str, LegalChunk],
                 allow_model: Callable[[], str | None] | None, ground: Ground | None,
                 max_checks: int) -> None:  # fmt: skip
        self.ready, self.chunks = ready, chunks
        self.allow_model, self.ground, self.max_checks = allow_model, ground, max_checks
        self.released = 0  # characters of the model's text shown
        self.checks = 0
        self.failed: str | None = None
        self.cited: list[str] = []
        self.parts: list[str] = []
        self.first_ms: float | None = None
        self.ready.trace["grounding"] = []

    def release(self, text: str, *, final: bool) -> str | None:
        """The next part to show, if `text` has complete sentences past what was released
        and the text up to them passes every check; sets `failed` otherwise."""
        end = len(text.rstrip()) if final else sentence_end(text)
        if end <= self.released or self.failed:
            return None
        upto = text[:end]
        if quotes.is_open(upto) and not final:
            return None  # a quote from the law is still being written: hold it
        checked = text_checks(upto, self.ready.retrieved, self.chunks)
        checks_trace(self.ready.trace, checked)
        if checked.reason == "no-citation" and not final:
            return None  # no citation yet: hold the text until one arrives
        if checked.reason:
            self.failed = checked.reason
            return None
        # A part is whole sentences with no quote open, so the sentences it keeps and the
        # excerpts it unquotes are the ones the whole text keeps and unquotes.
        kept, _ = citations.cited_only(text[self.released : end])
        if not kept.strip():  # only sentences with no citation: nothing new to show or check
            self.released = end
            return None
        if self.ground is not None:
            self.checks += 1
            reason, record = grounding(self.ground, self.allow_model, self.ready.question,
                                       checked.text, list(checked.citations.cited),
                                       self.ready.retrieved, self.ready.started)  # fmt: skip
            if record:
                self.ready.trace["grounding"].append(record)
            if reason:
                self.failed = reason
                return None
        demoted = checked.quotes.demoted if checked.quotes else ()
        part = citations.render(quotes.demote(kept, demoted), self.chunks)
        part = part if self.parts else part.lstrip()
        self.released, self.cited = end, list(checked.citations.cited)
        self.parts.append(part)
        if self.first_ms is None:
            self.first_ms = round((time.perf_counter() - self.ready.started) * 1000, 1)
            self.ready.trace["first_ms"] = self.first_ms
        return part

    def end(self, reason: str | None) -> Response:
        """The final response: the whole answer, part of it, or sources only."""
        ready, lang = self.ready, self.ready.lang
        ready.trace["checks"] = self.checks
        if not self.released:
            return ready.sources_only(reason or "no-text")
        cited = [_source(self.chunks[cid]) for cid in self.cited]
        notice = AI_NOTICE[lang] + NOTICE[lang]
        shown = "".join(self.parts).strip()
        if reason is None:
            return ready.done(Response("generated", shown, notice, cited))
        extra = [s for s in ready.sources if s.id not in self.cited]
        return ready.done(Response("partial", f"{shown}\n\n{CUT[lang]}", notice, cited + extra,
                                   reason))  # fmt: skip
