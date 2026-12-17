"""Where the legal texts come from.

Primary source: the ctresb/leis repository on GitHub (texts in the public domain, Lei
9.610/1998, art. 8). It is large (~8.5 GB), so it is never cloned: each file is downloaded
through its raw URL, pinned to a commit, and its SHA-256 goes into the manifest.
"""

from dataclasses import dataclass
from urllib.parse import quote

REPO = "ctresb/leis"
COMMIT = "c9f21b4ab11aa0d7ca6fe861d75028e94219c2d6"  # main on 2026-11-02
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}"

STJ_SUMULAS_DIR = "jurisprudencia/stj/sumulas"
STJ_SUMULA_COUNT = 649  # files in STJ_SUMULAS_DIR at COMMIT


@dataclass(frozen=True)
class Norm:
    """A statute or decree in the corpus."""

    key: str  # short id used in chunk ids, e.g. "cdc"
    name: str  # how answers cite it, e.g. "CDC"
    title: str  # official title
    path: str  # path in the source repository
    planalto_url: str  # official consolidated text, for citations


NORMS = (
    Norm(
        key="cdc",
        name="CDC",
        title="Lei nº 8.078, de 11 de setembro de 1990 (Código de Defesa do Consumidor)",
        path="federal/leis-ordinarias/1990/lei-8078-1990-09-11.md",
        planalto_url="https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm",
    ),
    Norm(
        key="dec-7962",
        name="Decreto 7.962/2013",
        title="Decreto nº 7.962, de 15 de março de 2013 (comércio eletrônico)",
        path="federal/decretos/2013/dec-7962-2013-03-15.md",
        planalto_url="https://www.planalto.gov.br/ccivil_03/_ato2011-2014/2013/decreto/d7962.htm",
    ),
    Norm(
        key="dec-11034",
        name="Decreto 11.034/2022",
        title="Decreto nº 11.034, de 5 de abril de 2022 (Serviço de Atendimento ao Consumidor)",
        path="federal/decretos/2022/dec-11034-2022-04-05.md",
        planalto_url="https://www.planalto.gov.br/ccivil_03/_ato2019-2022/2022/decreto/d11034.htm",
    ),
)

NORMS_BY_KEY = {norm.key: norm for norm in NORMS}


def raw_url(path: str) -> str:
    return f"{RAW_BASE}/{path}"


# How the Planalto's compiled CDC page writes the headings of articles 1 to 9 (degree sign
# or ordinal indicator, page as of 2026-12-09); from art. 10 on it is "Art. 10.".
CDC_HEADING_MARK = {1: "°", 2: "°", 3: "°", 4: "º", 5: "°", 6: "º", 7: "°", 8: "°", 9: "°"}


def article_url(norm: Norm, chunk_id: str) -> str:
    """The citation link. For the CDC it carries a text fragment with the article's
    heading, so supporting browsers scroll to it (the page has no per-article anchors);
    others ignore the fragment and open the page. Each heading's first match on the page
    is the heading itself: checked by `scripts/crosscheck_planalto.py`."""
    if norm.key != "cdc":
        return norm.planalto_url
    number, _, suffix = chunk_id.split(":art-")[1].partition("-")
    heading = f"Art. {number}" + (f"-{suffix.upper()}" if suffix else "")
    heading += CDC_HEADING_MARK.get(int(number), ".") if not suffix else "."
    # "-" and "," are syntax in a text directive; spaces and the mark are percent-encoded.
    encoded = quote(heading, safe="").replace("-", "%2D")
    return f"{norm.planalto_url}#:~:text={encoded}"
