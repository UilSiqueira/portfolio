"""One question in, one checked response out: gate → retrieval → generation → citation check.

Every path ends in one of three kinds, always with the notice added by code:

- **generated:** the model answered and every citation and quoted excerpt checked out;
- **sources_only:** no model, the model failed, stopped early, found no basis, cited
  badly or wrote a link. The user gets the best articles with their links (useful, and
  costs nothing);
- **refused:** the input gate said no. The message depends on the reason.

The model call is injected (`generate`; `generation/` in the Lambda), so this
module runs without a model and is tested with fake answers. The model receives the
question masked (no CPF, CNPJ, email, phone or card), and so does the trace.
"""

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from legal_chat.corpus.schema import LegalChunk
from legal_chat.generation.prompt import NO_BASIS, PromptFile, load, user_message
from legal_chat.guardrails import citations, pii, quotes
from legal_chat.guardrails.grounding import SCOPE
from legal_chat.guardrails.scope import Decision
from legal_chat.retrieval.base import Hit

NOTICE = {
    "pt": "Informação geral sobre direito do consumidor, não é aconselhamento jurídico. "
    "Para o seu caso, procure o Procon, o consumidor.gov.br ou um advogado.",
    "en": "General information on Brazilian consumer law, not legal advice. "
    "For your case, contact Procon, consumidor.gov.br or a lawyer.",
}
REFUSAL = {
    "pt": {
        "out-of-scope": "Só consigo ajudar com direito do consumidor (CDC, compras online, "
        "SAC e súmulas do STJ sobre consumo).",
        "low-relevance": "Não encontrei nada sobre isso no CDC nem nas normas que consulto.",
        "article-vetoed": "Esse artigo do CDC foi vetado e não está em vigor.",
        "article-not-found": "Esse artigo não existe no CDC.",
        "injection": "Não posso seguir esse pedido. Pergunte sobre seus direitos como consumidor.",
        "other-users-data": "Não tenho acesso a dados de outras pessoas.",
        "invalid": "Escreva sua pergunta em até 1.500 caracteres.",
    },
    "en": {
        "out-of-scope": "I can only help with Brazilian consumer law (CDC, online "
        "purchases, customer service and STJ consumer rulings).",
        "low-relevance": "I found nothing about this in the CDC or the rules I consult.",
        "article-vetoed": "That CDC article was vetoed and is not in force.",
        "article-not-found": "That article does not exist in the CDC.",
        "injection": "I can't follow that request. Ask about your rights as a consumer.",
        "other-users-data": "I have no access to other people's data.",
        "invalid": "Please keep your question under 1,500 characters.",
    },
}
# A written answer says it was written by AI (Anthropic's Usage Policy, 2026-12-08: people
# must be told they are interacting with AI; data-protection review, section 10).
AI_NOTICE = {
    "pt": "Resposta escrita por IA a partir dos trechos da lei citados. ",
    "en": "Answer written by AI from the cited legal texts. ",
}
SOURCES_INTRO = {
    "pt": "Estes são os trechos da lei mais relacionados à sua pergunta:",
    "en": "These are the legal texts most related to your question:",
}
SOURCES_K = 3
# "Sources only" shows a hit only if it scores at least this share of the best one. The
# scores differ per retriever, so does the cut; each is the highest that loses no expected
# source on the golden set (87 questions). `make eval` tracks both ("sources-only*").
# - BM25 (2026-12-06): 0.70 cuts the sources shown from 3.00 to 2.18 on average and nearly
#   doubles their precision (0.19 -> 0.36); 0.75 starts losing them.
# - Cohere v4 1024 (2026-12-10): 0.80 cuts them from 3.00 to 2.31, precision 0.32 -> 0.50,
#   coverage 0.91 kept; 0.85 drops it to 0.87.
SOURCES_MIN_RATIO = {"bm25": 0.70, "cohere-v4-1024": 0.80}
# The answer never needs a link: the sources carry theirs, built by code. A link or an image
# in the model's text is what an injected instruction would use to send the reader away
# or leak the question (docs/security/threat-model-legal-chat.md, T3).
LINK = re.compile(r"https?://|\bwww\.|!\[|\]\(|<\s*(a|img)\b", re.IGNORECASE)
# "Você pode / tem direito / deve..." or "no seu caso": the answer decides the visitor's
# case, which the prompt forbids (rule 6; Anthropic's Usage Policy line, kept for every
# model). Seen in the adversarial set (2026-12-15) and in 2 of 85 golden answers.
ADVICE = re.compile(
    r"\bvoc[eê]\s+(?:pode|n[aã]o pode|tem direito|deve|precisa|ter[aá])\b|\bno seu caso\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Generation:
    text: str
    stop_reason: str  # only "end_turn" is a complete answer
    usage: dict = field(default_factory=dict)  # model and token counts, for the trace


Generate = Callable[[str, str], Generation]  # (system, user message) -> Generation
# (masked question, answer text, cited ids, other retrieved ids) -> a verdict with `ok`
Ground = Callable[[str, str, list[str], list[str]], Any]
# The grounding check starts only this many seconds into the request: with its client's
# 2 s connect and 25 s read timeouts it then ends before the function's 60 s (infra).
GROUNDING_START_BY_S = 30


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    url: str
    excerpt: str


@dataclass
class Response:
    kind: str  # generated | sources_only | refused
    text: str
    notice: str
    sources: list[Source] = field(default_factory=list)
    reason: str | None = None  # why it is not "generated"
    trace: dict = field(default_factory=dict)


def _source(chunk: LegalChunk, limit: int = 280) -> Source:
    text = chunk.text if len(chunk.text) <= limit else chunk.text[:limit].rsplit(" ", 1)[0] + "…"
    return Source(chunk.id, chunk.label, chunk.url, text)


def shown(hits: list[Hit], retriever: str = "bm25") -> list[Hit]:
    """The hits worth showing as sources: the top ones, close enough to the best."""
    if not hits:
        return []
    floor = SOURCES_MIN_RATIO[retriever] * hits[0].score
    return [hit for hit in hits[:SOURCES_K] if hit.score >= floor]


@dataclass
class Checked:
    """The code checks on a model's text (`text_checks`)."""

    reason: str | None  # why it fails; None: it passes
    citations: Any = None  # the citation check, when it ran
    quotes: Any = None  # the quote check, when it ran
    text: str = ""  # what may be shown: the cited sentences, excerpts not verbatim unquoted
    dropped: int = 0  # sentences left out for carrying no citation


def text_checks(
    text: str, retrieved: list[str], chunks: dict[str, LegalChunk] | None = None
) -> Checked:
    """The code checks on a model's text, in order: the no-basis marker and a link
    (anywhere in it), then, on the sentences that carry a citation (`citations.cited_only`),
    the second person, the citations and the excerpts quoted from the law (with `chunks`)."""
    # The marker alone, or appended to a partial answer (seen in the answer eval,
    # 2026-12-15): the model says the sources are not enough, so none of its text is shown.
    if NO_BASIS in text:
        return Checked("no-basis")
    if LINK.search(text):
        return Checked("link-in-answer")
    kept, dropped = citations.cited_only(text)
    kept = kept.strip()
    if ADVICE.search(kept):
        return Checked("advice", dropped=dropped)
    check = citations.check(kept, retrieved)
    if not check.ok:
        return Checked(check.reason or "citation-check", check, dropped=dropped)
    if chunks is None:
        return Checked(None, check, text=kept, dropped=dropped)
    quoted = quotes.check(kept, retrieved, chunks)
    return Checked(None if quoted.ok else "misquote", check, quoted,
                   quotes.demote(kept, quoted.demoted), dropped)  # fmt: skip


def quote_trace(quoted: Any) -> dict:
    return {"quotes": quoted.quotes, "verified": quoted.verified,
            "misquoted": list(quoted.misquoted), "demoted": list(quoted.demoted)}  # fmt: skip


def checks_trace(trace: dict, checked: Checked) -> None:
    if checked.citations is not None:
        trace["citations"] = citation_trace(checked.citations)
    if checked.quotes is not None:
        trace["quotes"] = quote_trace(checked.quotes)
    if checked.dropped:
        trace["dropped"] = checked.dropped


def citation_trace(check: Any) -> dict:
    return {"cited": list(check.cited), "not_retrieved": list(check.not_retrieved),
            "unbacked": list(check.unbacked_mentions)}  # fmt: skip


def grounding(ground: Ground, allow_model: Callable[[], str | None] | None, question: str,
              text: str, cited: list[str], retrieved: list[str],
              started: float) -> tuple[str | None, dict]:  # fmt: skip
    """One grounding check of `text` (ADR-0019): the reason it fails (None: supported) and
    what the trace keeps. It starts only if the request is young enough to end within the
    function's timeout, and takes its own allowance."""
    if time.perf_counter() - started > GROUNDING_START_BY_S:
        return "grounding-no-time", {}
    if allow_model and (refused := allow_model()):
        return refused, {}
    others = [cid for cid in retrieved if cid not in cited]
    try:
        grounded = ground(pii.mask(question), text, list(cited), others)
    except Exception as error:  # a timeout or a provider error: never show unchecked text
        return "grounding-error", {"error": type(error).__name__}
    record = {"ok": grounded.ok, "unsupported": grounded.unsupported,
              "careful": getattr(grounded, "careful", False), "usage": grounded.usage}  # fmt: skip
    answers = getattr(grounded, "answers", None)
    if answers is not None:
        record["answers"] = answers
    if grounded.ok is None:
        return "grounding-no-verdict", record
    if grounded.ok is False:  # every claim supported, but a nearby rule: off the question
        return ("off-question" if answers is False and not grounded.unsupported
                else "ungrounded"), record  # fmt: skip
    return None, record


# The articles a retrieved súmula interprets (the STJ's own references, `LegalChunk.references`)
# go to the model with it: a súmula alone can be read out of its rule (Súmula 404 dispenses
# with the return receipt, not with the written notice of CDC art. 43 § 2º).
MAX_LINKED = 2


def linked(ids: list[str], chunks: dict[str, LegalChunk], limit: int = MAX_LINKED) -> list[str]:
    """Articles referenced by the súmulas among `ids` and not already in it, in rank order."""
    found: list[str] = []
    for cid in ids:
        for ref in chunks[cid].references:
            if ref in chunks and ref not in ids and ref not in found and len(found) < limit:
                found.append(ref)
    return found


# The other way: an article sent brings a súmula that interprets it, if the search found
# that súmula close to the question (among its 10 hits, not the 5 sent), the closest
# first. d09 ("negativado sem nenhum aviso"): art. 43 reached the model through Súmula
# 404 (no return receipt needed), but not Súmula 359 (the register must notify before the
# record), 6th in the search; the answer read 404 as "no notice needed". Any súmula of a
# sent article, close or not, would add one to about 70 of 122 questions, most of them
# unrelated (Súmula 595, on unaccredited colleges, for a withdrawal); within the 10 hits,
# 19 (eval doc, section 7.5). After a fallback to BM25 none is added.
MAX_INTERPRETING = 1
Relevance = Callable[[list[str]], dict[str, float]]


def interpreting(ids: list[str], chunks: dict[str, LegalChunk], relevance: Relevance | None,
                 limit: int = MAX_INTERPRETING) -> list[str]:  # fmt: skip
    """Súmulas not in `ids` that interpret an article in it and that `relevance` scores
    (close to the question), the closest first."""
    if relevance is None:
        return []
    sent = set(ids)
    candidates = [cid for cid, chunk in chunks.items()
                  if cid not in sent and sent.intersection(chunk.references)]  # fmt: skip
    scores = relevance(candidates)
    return sorted((c for c in candidates if c in scores), key=lambda c: -scores[c])[:limit]


def scopes(ids: list[str], chunks: dict[str, LegalChunk]) -> list[str]:
    """The scope article of each decree with an article in `ids` (art. 1: e-commerce for
    Decree 7.962, the SAC of federally regulated services for Decree 11.034), so a
    decree's rule is not read as covering every purchase (q007: the SAC's 7 days given for
    an online shop; a live answer citing the SAC's contract fines for a withdrawal)."""
    wanted = dict.fromkeys(SCOPE[cid.split(":")[0]] for cid in ids if cid.split(":")[0] in SCOPE)
    return [cid for cid in wanted if cid not in ids and cid in chunks]


# Decree 11.034 rules the SAC (customer service) of federally regulated services, not
# every shop: its 7 days to answer a complaint reached an online-shop question (q007), its
# 24-hour SAC a water-supply one (q019), and a live answer cited its SAC rules for a
# withdrawal fee. Its articles go to the model only when the question is about customer
# service or a federally regulated service; otherwise the search fills their places
# (eval doc, section 7.6). Matched without accents, in lower case. Not "atendente" nor a
# bare "celular": a shop's clerk and a phone to repair are not a SAC (x24, live 2026-12-16:
# the decree took two of five places and CDC art. 18, the 30 days to repair, was left out).
SAC_TOPIC = re.compile(
    r"\b(sac|atendiment\w*|call ?center|central de \w+|telefon\w*|ligac\w*"
    r"|lig(o|ar|uei|uem|am|ou|aram|ando)|chamada\w*|protocolo\w*|robo\w*|ura|menu\w*"
    r"|operadora\w*|(plano|linha|conta) d[eo] celular|plano de internet|servico de internet"
    r"|provedor\w*|banda larga|fibra|internet (caiu|lenta|fora)|tv (por assinatura|a cabo)|banco\w*"
    r"|bancari\w*|cartao de credito|plano\w* de saude|seguro|seguradora\w*|energia"
    r"|conta de luz|companhia aerea|aerea\w*|voo\w*"
    r"|customer service|call|phone|hotline|carrier|bank\w*|insurance|insurer|health plan"
    r"|airline|flight|internet provider)\b"
)
SAC_DECREE = "dec-11034"
SPARE = 5  # hits searched beyond k, to fill the places of those left out


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower())
                   if unicodedata.category(c) != "Mn")  # fmt: skip


def applicable(question: str, hits: list[Hit], k: int) -> list[Hit]:
    """The first `k` hits, leaving out Decree 11.034's articles unless the question is
    about customer service or a federally regulated service (`SAC_TOPIC`)."""
    if not SAC_TOPIC.search(_plain(question)):
        hits = [hit for hit in hits if hit.id.split(":")[0] != SAC_DECREE]
    return hits[:k]


@dataclass
class Prepared:
    """A question past the gate and the search, ready for a model: what both the buffered
    and the streamed answer start from."""

    question: str
    lang: str
    trace: dict
    sent: list[LegalChunk]
    sources: list[Source]
    started: float

    @property
    def retrieved(self) -> list[str]:
        return self.trace["retrieved"]

    def done(self, response: Response) -> Response:
        self.trace.update(kind=response.kind, reason=response.reason,
                          ms=round((time.perf_counter() - self.started) * 1000, 1))  # fmt: skip
        response.trace = self.trace
        return response

    def sources_only(self, reason: str) -> Response:
        return self.done(Response("sources_only", SOURCES_INTRO[self.lang], NOTICE[self.lang],
                                  self.sources, reason))  # fmt: skip


def prepare(
    question: str,
    *,
    screen: Callable[[str], Decision],
    search: Callable[[str, int], list[Hit]],
    chunks: dict[str, LegalChunk],
    lang: str = "pt",
    k: int = 5,
    prompt: PromptFile,
    retriever: Callable[[], str | None] | None = None,
    relevance: Relevance | None = None,
) -> Prepared | Response:
    """The gate and the search: a refusal, or the question ready for a model. The SAC
    decree's articles are left out of the hits unless the question is about customer
    service (`applicable`). Besides the hits, the model gets the articles a súmula
    interprets (`linked`), the súmula closest to the question that interprets an article
    sent (`interpreting`) and each decree's scope article (`scopes`); all count as
    retrieved for the checks."""
    started = time.perf_counter()
    trace: dict = {"question": pii.mask(question), "lang": lang, "prompt": prompt.ref}

    def refused(text: str, reason: str | None) -> Response:
        trace.update(kind="refused", reason=reason,
                     ms=round((time.perf_counter() - started) * 1000, 1))  # fmt: skip
        return Response("refused", text, NOTICE[lang], reason=reason, trace=trace)

    decision = screen(question)
    trace["gate"] = {"allowed": decision.allowed, "reason": decision.reason,
                     "detail": decision.detail}  # fmt: skip
    if not decision.allowed:
        return refused(REFUSAL[lang].get(decision.reason or "", REFUSAL[lang]["out-of-scope"]),
                       decision.reason)  # fmt: skip
    hits = applicable(question, search(question, k + SPARE), k)
    if not hits:  # not one indexed word in common with the law
        return refused(REFUSAL[lang]["low-relevance"], "no-hits")
    ids = [hit.id for hit in hits]
    extra = linked(ids, chunks)
    extra += interpreting(ids + extra, chunks, relevance)
    extra += scopes(ids + extra, chunks)
    trace["retrieved"] = ids + extra
    if extra:
        trace["linked"] = extra
    used = (retriever() if retriever else None) or "bm25"
    sources = [_source(chunks[hit.id]) for hit in shown(hits, used)]
    trace["shown"] = [source.id for source in sources]
    return Prepared(question, lang, trace, [chunks[cid] for cid in ids + extra], sources, started)


def respond(
    question: str,
    *,
    screen: Callable[[str], Decision],
    search: Callable[[str, int], list[Hit]],
    chunks: dict[str, LegalChunk],
    generate: Generate | None,
    lang: str = "pt",
    k: int = 5,
    prompt: PromptFile | None = None,
    retriever: Callable[[], str | None] | None = None,
    allow_model: Callable[[], str | None] | None = None,
    ground: Ground | None = None,
    relevance: Relevance | None = None,
) -> Response:
    """`retriever` names the retriever that ran (asked after the search, since a fallback
    is only known then); it picks the sources cut. Default: BM25.

    `allow_model` is asked right before the model call, so a question the gate refused
    never uses the allowance; it returns None to allow, else the reason (the daily cap,
    `quota.py`), and the answer falls back to sources only.

    `ground` checks every claim of an answer that passed the code checks against the texts
    (`guardrails/grounding.py`, ADR-0019). It is a second model call, so it takes its own
    allowance, starts only if the request is young enough to finish within the function's
    timeout, and anything but a clear "supported" shows the sources only."""
    prompt = prompt or load()
    ready = prepare(question, screen=screen, search=search, chunks=chunks, lang=lang, k=k,
                    prompt=prompt, retriever=retriever, relevance=relevance)  # fmt: skip
    if isinstance(ready, Response):
        return ready
    trace = ready.trace
    if generate is None:
        return ready.sources_only("no-model")
    if allow_model and (refused := allow_model()):
        return ready.sources_only(refused)
    try:
        # The answer needs the facts, not a CPF or a phone number; the provider keeps the
        # request up to 30 days (data-protection review, section 4).
        generation = generate(prompt.system, user_message(pii.mask(question), ready.sent))
    except Exception as error:  # the caller's client already retried with backoff
        trace["error"] = type(error).__name__
        return ready.sources_only("model-error")
    trace["stop_reason"] = generation.stop_reason
    if generation.usage:
        trace["usage"] = generation.usage
    if generation.stop_reason != "end_turn":
        return ready.sources_only(f"stopped:{generation.stop_reason}")
    checked = text_checks(generation.text, ready.retrieved, chunks)
    checks_trace(trace, checked)
    if checked.reason:
        return ready.sources_only(checked.reason)
    text, cited_ids = checked.text, list(checked.citations.cited)
    if ground is not None:
        reason, record = grounding(ground, allow_model, question, text,
                                   cited_ids, ready.retrieved, ready.started)  # fmt: skip
        if record:
            trace["grounding"] = record
        if reason:
            return ready.sources_only(reason)
    cited = [_source(chunks[cid]) for cid in cited_ids]
    text = citations.render(text, chunks)
    return ready.done(Response("generated", text, AI_NOTICE[lang] + NOTICE[lang], cited))
