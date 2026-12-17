"""Compare the CDC chunks with the Planalto's compiled text, word by word.

    uv run python scripts/crosscheck_planalto.py path/to/l8078compilado.htm

The page is not fetched here: the Planalto site often refuses automated clients, so save
it by hand or from the Internet Archive (the `id_` form returns the original HTML), e.g.
https://web.archive.org/web/2026id_/https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm

Formatting is ignored (ordinals, "n.º", punctuation, case, amendment notes, struck-through
old wording); what is left are real differences in words. Prints one line per chunk line
that differs.

Also checks the citation links' text fragments (`corpus.sources.article_url`): the first
match of each heading on the page, struck-through text included, must be that article's
own heading, in article order. Exits 1 if a line differs or a fragment misses.
"""

import difflib
import html
import json
import re
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

CHUNKS = Path(__file__).resolve().parents[1] / "build" / "chunks.jsonl"
NOTES = re.compile(
    r"\((Reda[çc][ãa]o dada|Inclu[íi]d[oa]|Revogad[oa]|Vide|Vig[êe]ncia|Regulamento|"
    r"Promulga|VETADO|Vetado)[^)]*\)"
)


def words(text: str) -> list[str]:
    text = NOTES.sub(" ", unicodedata.normalize("NFKC", text)).lower()
    text = re.sub(r"(\d)\s*[º°o]\b", r"\1", text)  # "§ 1º", "§ 1 º", "§ 1o" -> "§ 1"
    text = re.sub(r"\bn\.?\s*[º°o]\b", "n", text)  # "n.º", "nº", "no" before a number
    return re.sub(r"[^\w§]+", " ", text).split()


def rendered(path: Path, struck: bool = True) -> str:
    """The page's text as a browser shows it, whitespace collapsed."""
    raw = path.read_bytes().decode("latin-1")  # the Planalto pages are Windows-1252/Latin-1
    if not struck:
        raw = re.sub(r"(?is)<strike>.*?</strike>", " ", raw)  # wording no longer in force
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw)))


def page_words(path: Path) -> str:
    return " ".join(words(rendered(path, struck=False)))


def fragment_misses(path: Path, chunks: list[dict]) -> list[str]:
    """CDC chunks whose link fragment does not land on their own heading, in order."""
    page = rendered(path).lower()
    misses, previous = [], -1
    for chunk in chunks:
        heading = unquote(chunk["url"].partition("#:~:text=")[2]).lower()
        at = page.find(heading) if heading else -1
        start = " ".join(words(page[at + len(heading) : at + len(heading) + 80]))
        if at <= previous or not start.startswith(" ".join(words(chunk["text"])[:3])):
            misses.append(f"{chunk['id']}: fragment {heading!r} lands at {at}")
        previous = max(previous, at)
    return misses


def differences(page: str, line: list[str]) -> list[tuple[str, str, str]]:
    """The word edits from our line to the page's closest passage ([] if identical)."""
    if " ".join(line) in page:
        return []
    start = page.find(" ".join(line[:6]))
    if start < 0:
        start = page.find(" ".join(line[-6:]))
    near = page[start:].split()[: len(line) + 6] if start >= 0 else []
    matcher = difflib.SequenceMatcher(a=line, b=near, autojunk=False)
    codes = matcher.get_opcodes()
    edits = [(tag, " ".join(line[a1:a2]), " ".join(near[b1:b2]))
             for tag, a1, a2, b1, b2 in codes if tag != "equal"]  # fmt: skip
    if edits and codes[-1][0] == "insert" and codes[-1][1] == len(line):
        edits.pop()  # the page simply goes on with the next provision
    return edits


def main(path: str) -> int:
    page = page_words(Path(path))
    found = 0
    records = [json.loads(line) for line in CHUNKS.read_text(encoding="utf-8").splitlines()]
    cdc = [chunk for chunk in records if chunk["id"].startswith("cdc:")]
    for chunk in cdc:
        for text in chunk["text"].split("\n"):
            line = words(text)
            if len(line) >= 4 and (edits := differences(page, line)):
                found += 1
                print(chunk["id"], "; ".join(f"ours '{a}' / Planalto '{b}'" for _, a, b in edits))
    print(f"{found} lines differ")
    misses = fragment_misses(Path(path), cdc)
    for miss in misses:
        print(miss)
    print(f"{len(cdc) - len(misses)} of {len(cdc)} link fragments land on their heading")
    return 1 if found or misses else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
