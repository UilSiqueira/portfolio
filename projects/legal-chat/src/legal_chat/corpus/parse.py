"""Parse the ctresb/leis Markdown into chunks: one per article, one per STJ súmula.

The law files look like this:

    ### TÍTULO I — DOS DIREITOS DO CONSUMIDOR
    #### CAPÍTULO I — DISPOSIÇÕES GERAIS
    **Art. 2º** Consumidor é toda pessoa ...
    **Parágrafo único.** Equipara-se a consumidor ...
    **Art. 4º** A Política ... *(“Caput” do artigo com redação dada pela Lei nº 9.008, ...)*

Headings give the hierarchy, `**Art. N**` starts an article, and italic notes in
parentheses are amendment notes, which go to metadata instead of the indexed text.
"""

import re

from legal_chat.corpus.schema import LegalChunk, ParseReport
from legal_chat.corpus.sources import Norm, article_url

HEADING = re.compile(r"^(#{3,6})\s+(.+?)\s*$")
ARTICLE = re.compile(
    r"^\*\*Art\.\s*(?P<num>\d+)\s*[º°o]?\s*(?:-\s*(?P<suffix>[A-Z]))?\s*\.?\s*\*\*\s*(?P<rest>.*)$"
)
NOTE = re.compile(r"\s*\*\((.+?)\)\*")
# Same note with the opening asterisk misplaced: "concorrentemente*: (note)*"
MISPLACED_NOTE = re.compile(r"\*([.:;])\s*\((.+?)\)\*")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"\*([^*]+)\*")  # *caput*, *in natura*
ITEM_LABEL = re.compile(r"^(?:[IVXLC]+\s*[-–]|[a-z]\)|§\s*\d+\s*[º°o]?\.?|Parágrafo único\.)\s*")
# An item whose whole content is italic is an editorial note, e.g.
# "XI - *Dispositivo acrescido pela* *Medida Provisória ...*, *transformado em inciso XIII ...*"
ALL_ITALIC = re.compile(r"(?:\s*\*[^*]+\*[,.;]?)+\s*")
VETOED_OR_REVOKED = re.compile(r"\((?:VETADO|Vetado|REVOGADO|Revogado)[^)]*\)\s*[.;:]?")
# A line left with only a label ("IX -", "a)", "§ 1º", "Parágrafo único.") carries no content.
EMPTY_LABEL = re.compile(
    r"^(?:[IVXLC]+\s*[-–]|[a-z]\)|§\s*\d+\s*[º°o]?\.?(?:-[A-Z])?|Parágrafo único\.?)?\s*[.;:]?\s*$"
)
DEGREE_ORDINAL = re.compile(r"(?<=[\dnN])°")
SIGNATURE = re.compile(r"^(?:Brasília|Rio de Janeiro),\s")
STRIKETHROUGH = "~~"


class CorpusError(ValueError):
    """The source text breaks an assumption the parser relies on."""


def split_frontmatter(markdown: str) -> tuple[dict[str, str], str]:
    """Return the YAML-like frontmatter (flat `key: value` pairs) and the body."""
    if not markdown.startswith("---\n"):
        raise CorpusError("missing frontmatter")
    end = markdown.index("\n---\n", 4)
    meta = {}
    for line in markdown[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip().strip('"')
    return meta, markdown[end + 5 :]


def _ordinal(num: int) -> str:
    return f"{num}º" if num < 10 else str(num)


def _clean_line(line: str, notes: list[str]) -> str:
    """Move amendment notes to `notes`, drop vetoed/revoked markers and the markup."""
    line = BOLD.sub(r"\1", line)
    for _punctuation, note in MISPLACED_NOTE.findall(line):
        notes.append(note.strip())
    line = MISPLACED_NOTE.sub(r"\1", line)
    notes.extend(match.strip() for match in NOTE.findall(line))
    line = NOTE.sub("", line)
    label = ITEM_LABEL.match(line)
    rest = line[label.end() :] if label else line
    if rest and ALL_ITALIC.fullmatch(rest):
        notes.append(ITALIC.sub(r"\1", rest).strip())
        line = line[: label.end()] if label else ""
    line = ITALIC.sub(r"\1", line)
    line = VETOED_OR_REVOKED.sub("", line)
    line = DEGREE_ORDINAL.sub("º", line)  # "§ 1°" and "n°" use a degree sign
    return line.strip()


def _heading_text(raw: str) -> str:
    # "CAPÍTULO VI — DA PROTEÇÃO CONTRATUAL" -> "Capítulo VI — Da proteção contratual"
    head, sep, tail = raw.partition(" — ")
    head = head.capitalize() if head.isupper() else head
    roman = head.split(" ", 1)
    if len(roman) == 2:
        head = f"{roman[0]} {roman[1].upper()}"
    tail = tail.capitalize() if tail.isupper() else tail
    return f"{head}{sep}{tail}"


def parse_norm(markdown: str, norm: Norm, snapshot: str) -> tuple[list[LegalChunk], ParseReport]:
    """Split one law or decree into article chunks."""
    if STRIKETHROUGH in markdown:
        raise CorpusError(f"{norm.key}: struck-through text found; the file may keep old wording")
    meta, body = split_frontmatter(markdown)
    if meta.get("revogada", "false") != "false":
        raise CorpusError(f"{norm.key}: the source marks this norm as revoked")

    report = ParseReport(norm=norm.key)
    chunks: list[LegalChunk] = []
    hierarchy: list[tuple[int, str]] = []
    current: dict | None = None

    def close_article() -> None:
        nonlocal current
        if current is None:
            return
        lines = [line for line in current["lines"] if not EMPTY_LABEL.match(line)]
        chunk_id = current["id"]
        if not lines:
            report.skipped.append(chunk_id)
        else:
            chunks.append(
                LegalChunk(
                    id=chunk_id,
                    kind="article",
                    norm=norm.key,
                    label=current["label"],
                    hierarchy=current["hierarchy"],
                    text="\n".join(lines),
                    url=article_url(norm, chunk_id),
                    snapshot=snapshot,
                    notes=tuple(current["notes"]),
                )
            )
        current = None

    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if heading := HEADING.match(line):
            close_article()
            level = len(heading.group(1))
            hierarchy = [(lvl, text) for lvl, text in hierarchy if lvl < level]
            hierarchy.append((level, _heading_text(heading.group(2))))
            continue
        if article := ARTICLE.match(line):
            close_article()
            report.articles_seen += 1
            num = int(article.group("num"))
            suffix = article.group("suffix") or ""
            notes: list[str] = []
            first = _clean_line(article.group("rest"), notes)
            current = {
                "id": f"{norm.key}:art-{num}" + (f"-{suffix.lower()}" if suffix else ""),
                "label": f"{norm.name}, art. {_ordinal(num)}" + (f"-{suffix}" if suffix else ""),
                "hierarchy": tuple(text for _, text in hierarchy),
                "lines": [first] if first else [],
                "notes": notes,
            }
            continue
        if SIGNATURE.match(line):
            close_article()
            break
        if current is not None:
            cleaned = _clean_line(line, current["notes"])
            if cleaned:
                current["lines"].append(cleaned)
    close_article()

    ids = [chunk.id for chunk in chunks] + report.skipped
    if len(ids) != len(set(ids)):
        raise CorpusError(f"{norm.key}: duplicate article ids")
    return chunks, report


# --- STJ súmulas ---------------------------------------------------------------------------

CDC_REFERENCE = re.compile(r"LEG:FED LEI:008078 ANO:1990")
# The source keeps the court's later decision inside the statement, e.g. "... Julgando o
# REsp 1.074.799-MG, ..., a Primeira Seção deliberou pela REVOGAÇÃO da súmula 357."
COURT_DECISION = re.compile(r"deliberou\s+pel[ao]\s+(?P<action>[A-ZÇÃÉ]+)", re.IGNORECASE)
COURT_NOTE_START = re.compile(
    r"(?:Julgando o |A (?:Primeira|Segunda|Terceira) Seção|A Corte Especial)"
)
REF_ARTICLE = re.compile(r"ART:(\d{5})(?:\s+(?:LET|INC|PAR):\S+)*")
SECTION_TITLES = (
    "Enunciado",
    "Órgão Julgador",
    "Data da Decisão",
    "Fonte",
    "Referências Legislativas",
    "Excerto dos Precedentes Originários",
    "Precedentes",
)


def _sections(body: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"_head": []}
    name = "_head"
    for raw in body.splitlines():
        line = raw.strip()
        if line in SECTION_TITLES:
            name = line
            sections.setdefault(name, [])
            continue
        if line:
            sections[name].append(line)
    return sections


def cdc_articles_cited(references: list[str]) -> list[int]:
    """CDC article numbers in a súmula's "Referências Legislativas" block."""
    articles: list[int] = []
    in_cdc = False
    for line in references:
        if line.startswith("LEG:"):
            in_cdc = bool(CDC_REFERENCE.match(line))
            continue
        if in_cdc:
            for match in REF_ARTICLE.finditer(line):
                number = int(match.group(1))
                if number not in articles:
                    articles.append(number)
    return articles


def parse_sumula(markdown: str, snapshot: str) -> LegalChunk | None:
    """Return the chunk for a consumer-law súmula, or None if it is out of the niche."""
    meta, body = split_frontmatter(markdown)
    sections = _sections(body)
    statement = " ".join(sections.get("Enunciado", []))
    head = [line for line in sections["_head"] if not line.startswith("#")]
    area = head[1] if len(head) > 1 else ""
    cited = cdc_articles_cited(sections.get("Referências Legislativas", []))

    if meta.get("revogada", "false") != "false" or "CANCELADA" in statement.upper():
        return None
    if "CONSUMIDOR" not in area.upper() and not cited:
        return None  # out of the niche
    notes: tuple[str, ...] = ()
    if decision := COURT_DECISION.search(statement):
        if decision.group("action").upper() in ("REVOGAÇÃO", "CANCELAMENTO"):
            return None
        # Amended: keep the current wording, which comes before the court's note.
        starts = [m.start() for m in COURT_NOTE_START.finditer(statement, 0, decision.start())]
        if not starts:
            raise CorpusError(f"súmula {meta.get('numero')}: court note without a start")
        statement, notes = statement[: starts[-1]].strip(), (statement[starts[-1] :].strip(),)
    if not statement:
        raise CorpusError(f"súmula {meta.get('numero')}: empty statement")

    number = meta["numero"]
    return LegalChunk(
        id=f"stj:sumula-{number}",
        kind="sumula",
        norm="stj",
        label=f"Súmula {number} do STJ",
        hierarchy=(area,) if area else (),
        text=statement,
        url=meta.get("fonte", ""),
        snapshot=snapshot,
        notes=notes,
        references=tuple(f"cdc:art-{n}" for n in cited),
        area=area,
    )
