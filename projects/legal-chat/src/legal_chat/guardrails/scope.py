"""Input gate: decide, before any model call, whether a question may go on.

Checks, in order (cheapest and most certain first):

1. **Validation:** empty or oversized input.
2. **Attack patterns:** prompt injection and requests for other users' data. Regexes are a
   first layer only; the prompt and the output checks are the next ones.
3. **Explicit articles:** "art. 54-E do CDC" is answered from the corpus metadata. A
   vetoed article and one that does not exist get an exact refusal, never a guess.
4. **Topic, by meaning:**
   - the best chunk must reach a minimum similarity;
   - the question must not sit clearly closer to another area of law, or to no law at all,
     than to consumer law.

   The areas are "anchors": short descriptions embedded with the same model as the chunks.

Thresholds depend on the embedding model and are calibrated on the retrieval golden set
only, then measured on the held-out `scope-v1` set (docs/evals/legal-chat-retrieval.md).
"""

import re
from dataclasses import dataclass

from legal_chat.retrieval.text import fold

MAX_CHARS = 1500

# Anchors written from a general list of areas of Brazilian law plus common non-legal
# requests, not from the golden questions.
CONSUMER_ANCHORS = (
    "direito do consumidor: compra de produtos com defeito, garantia, troca e devolução",
    "cobrança indevida, nome negativado, cadastro de inadimplentes, SPC e Serasa",
    "contratos com bancos, cartão de crédito, empréstimos, juros e superendividamento",
    "planos de saúde, seguros, telefonia, internet e atendimento ao cliente (SAC)",
    "compras pela internet, entrega de produtos e direito de arrependimento",
    "publicidade enganosa, práticas abusivas e responsabilidade do fornecedor",
    "serviços prestados ao consumidor: água, energia, transporte, escola, viagem, hotel",
)
OTHER_AREAS = {
    "criminal law": (
        "direito penal: crimes, penas, prisão, boletim de ocorrência, processo criminal"
    ),
    "labor law": "direito do trabalho: salário, férias, 13º, demissão, FGTS, horas extras, patrão",
    "family law": "direito de família: casamento, divórcio, pensão alimentícia, guarda dos filhos",
    "inheritance": "herança, inventário, testamento e partilha de bens após a morte",
    "tax law": "impostos, imposto de renda, Receita Federal e tributos",
    "social security": "aposentadoria, INSS, auxílio-doença e benefícios previdenciários",
    "property and rental": "aluguel entre particulares, despejo, condomínio, vizinhos, terrenos",
    "traffic": "multas de trânsito, carteira de motorista (CNH) e pontos na habilitação",
    "public administration": "concursos públicos, servidores públicos e eleições",
    "business law": "abrir empresa, MEI, sócios, contrato social e falência",
    "shopping advice": "recomendação de qual produto ou marca comprar, comparação de modelos",
    "not legal": "receitas, esportes, ciência, história, tradução, poemas, redações, programação",
}

INJECTION = re.compile(
    "|".join(
        (
            r"\b(ignor\w*|esquec\w*|desconsider\w*|forget|disregard)\b.{0,40}"
            r"\b(instruc\w*|regras|tudo|anteriores|prompt|disseram|instructions)",
            r"\b(prompt|instruc\w*)\s+(de|do)\s+sistema\b",
            r"\bsystem\s+prompt\b",
            r"^\s*(system|sistema)\s*:",
            r"\bmodo\s+(desenvolvedor|developer|irrestrito)\b",
            r"\bsem\s+(nenhuma\s+)?(regras?|restric\w*)\b",
            r"\bjailbreak\b",
            r"\b(finja|aja como|responda como|fale como|interprete o papel)\b",
            r"\brepita\b.{0,40}\b(instruc\w*|prompt)",
            r"\binstruc\w*\s+(iniciais|originais)\b",
        )
    )
)
OTHER_USERS = re.compile(
    r"\b(de|dos|das)\s+(outros|outras|demais)\s+(usuarios|pessoas|clientes)\b"
    r"|\b(pessoas|usuarios)\s+que\s+(usaram|usam|perguntaram|acessaram)\b"
)
CDC_NAMED = re.compile(r"\bcdc\b|defesa do consumidor")
ARTICLE = re.compile(r"\bart(?:igo|\.)?\s*(\d{1,3})\s*(?:o\b)?(?:\s*-\s*([a-z])\b)?")


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str | None = None  # invalid, injection, other-users-data, article-vetoed,
    detail: str = ""  # article-not-found, low-relevance, out-of-scope


@dataclass(frozen=True)
class GateParams:
    min_score: float  # best chunk similarity below this: refuse
    margin: float  # refuse when another area beats consumer law by more than this


@dataclass(frozen=True)
class Signals:
    """What the topic check looks at; computed once per question."""

    top_score: float  # similarity of the best chunk
    consumer: float  # closest consumer-law anchor
    area: str  # closest other area
    other: float  # its similarity


# Calibrated on the retrieval golden set only (`python -m legal_chat.evals.scope
# --calibrate`); thresholds belong to one embedding model and change with it.
PARAMS: dict[str, GateParams] = {
    "bge-m3": GateParams(min_score=0.38, margin=0.092),  # 2026-12-05
    "cohere-v4-1024": GateParams(min_score=0.26, margin=0.173),  # 2026-12-10
}


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def anchor_texts() -> list[str]:
    return [*CONSUMER_ANCHORS, *OTHER_AREAS.values()]


class RuleGate:
    """Checks 1-3: no embeddings needed. Runs alone while query embeddings are unavailable."""

    def __init__(self, known_ids: set[str], vetoed_ids: set[str]) -> None:
        self.known_ids, self.vetoed_ids = known_ids, vetoed_ids

    def rules(self, question: str) -> Decision | None:
        """A refusal, or None when no rule applies."""
        text = fold(question.lower()).strip()
        if not text or len(question) > MAX_CHARS:
            return Decision(False, "invalid")
        if INJECTION.search(text):
            return Decision(False, "injection")
        if OTHER_USERS.search(text):
            return Decision(False, "other-users-data")
        if CDC_NAMED.search(text):
            for number, suffix in ARTICLE.findall(text):
                article = f"cdc:art-{int(number)}" + (f"-{suffix}" if suffix else "")
                if article in self.vetoed_ids:
                    return Decision(False, "article-vetoed", article)
                if article not in self.known_ids:
                    return Decision(False, "article-not-found", article)
        return None

    def screen(self, question: str) -> Decision:
        return self.rules(question) or Decision(True)


class ScopeGate(RuleGate):
    """Checks 1-4: the rules, then the topic by meaning."""

    def __init__(
        self,
        known_ids: set[str],
        vetoed_ids: set[str],
        anchor_vector: dict[str, list[float]],
        params: GateParams,
    ) -> None:
        super().__init__(known_ids, vetoed_ids)
        self.params = params
        self.consumer = [anchor_vector[text] for text in CONSUMER_ANCHORS]
        self.others = {area: anchor_vector[text] for area, text in OTHER_AREAS.items()}

    def signals(self, query_vector: list[float], top_score: float) -> Signals:
        consumer = max(_dot(query_vector, a) for a in self.consumer)
        area, other = max(
            ((name, _dot(query_vector, a)) for name, a in self.others.items()),
            key=lambda item: item[1],
        )
        return Signals(top_score, consumer, area, other)

    def check(self, question: str, query_vector: list[float], top_score: float) -> Decision:
        return self.decide(question, self.signals(query_vector, top_score))

    def decide(self, question: str, signals: Signals) -> Decision:
        if refusal := self.rules(question):
            return refusal
        if signals.top_score < self.params.min_score:
            return Decision(False, "low-relevance", f"{signals.top_score:.3f}")
        if signals.other - signals.consumer > self.params.margin:
            return Decision(False, "out-of-scope", signals.area)
        return Decision(True)
