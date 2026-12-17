"""Portuguese text analysis for keyword search: lowercase, stopwords, stemming, no accents.

A lay question rarely uses the law's words ("devolver" vs "devolução"), so the analyzer
reduces both to the same stem. Stemming runs before the accents are stripped, because the
Snowball rules are written for accented Portuguese.
"""

import re
import unicodedata
from collections.abc import Callable
from functools import lru_cache

import snowballstemmer

TOKEN = re.compile(r"[^\W_]+")
ORDINAL = re.compile(r"[ºª°]")

# Function words and question words that carry no legal meaning. Kept short on purpose:
# "não", "sem", "prazo" and "dias" matter in this domain and stay.
_STOPWORD_TEXT = """
    a à às ao aos as o os um uma uns umas de da das do dos dum duma em na nas no nos num
    numa por pela pelas pelo pelos para pra pro com e ou que se é são ser foi era sou estou
    está estão eu me meu minha meus minhas mim você vocês voce ele ela eles elas lhe seu sua
    seus suas isso isto esse essa este esta aquele aquela aqui ali lá já mais muito muita
    como quando onde qual quais quanto quantos quanta quantas porque porquê então também
    só tem ter tenho tinha há pode posso podem sobre até entre depois antes
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def fold(text: str) -> str:
    """Strip accents: "devolução" -> "devolucao"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@lru_cache(maxsize=1)
def _stemmer():
    return snowballstemmer.stemmer("portuguese")


def tokens(text: str, stem: bool = True) -> list[str]:
    words = TOKEN.findall(ORDINAL.sub(" ", text.lower()))
    words = [word for word in words if word not in STOPWORDS]
    if stem:
        words = _stemmer().stemWords(words)
    return [fold(word) for word in words]


Analyzer = Callable[[str], list[str]]


def analyzer(stem: bool = True) -> Analyzer:
    return lambda text: tokens(text, stem=stem)
