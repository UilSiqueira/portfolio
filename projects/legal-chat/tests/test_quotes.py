"""Quotes from the law: every excerpt between guillemets is the law's own words."""

import pytest
from test_answer import CHUNKS, fake, run

from legal_chat.guardrails import quotes
from legal_chat.guardrails.grounding import Grounded

SENT = ["cdc:art-49", "dec-7962:art-5"]


@pytest.mark.parametrize(
    "answer",
    [
        "O CDC prevê que «o consumidor pode desistir do contrato, no prazo de 7 dias» "
        "[cdc:art-49].",
        # case, spaces and the closing punctuation do not matter
        "Segundo o CDC, «O Consumidor  pode desistir do contrato.» [cdc:art-49].",
        # a cut inside the excerpt: each piece, in order
        "O CDC prevê «o consumidor pode desistir […] sempre que a contratação ocorrer fora "
        "do estabelecimento comercial» [cdc:art-49].",
        # no marker after it in the sentence: any source sent
        "«deve informar os meios» vale para o comércio eletrônico. Veja [dec-7962:art-5].",
    ],
)
def test_an_exact_excerpt_passes(answer):
    result = quotes.check(answer, SENT, CHUNKS)
    assert result.ok and result.quotes == result.verified == 1


@pytest.mark.parametrize(
    "answer",
    [
        # a number changed
        "O CDC prevê que «o consumidor pode desistir do contrato, no prazo de 30 dias» "
        "[cdc:art-49].",
        # a word added that reverses the rule
        "O CDC prevê que «o consumidor não pode desistir do contrato» [cdc:art-49].",
        # an exception the source does not make
        "O CDC prevê que «o consumidor pode desistir, salvo acordo» [cdc:art-49].",
    ],
)
def test_an_excerpt_with_a_number_or_negation_its_source_lacks_is_misquoted(answer):
    result = quotes.check(answer, SENT, CHUNKS)
    assert not result.ok and result.misquoted and not result.demoted


@pytest.mark.parametrize(
    "answer",
    [
        # the verb fitted to the sentence (seen: "exigir" written "exija")
        "O CDC prevê que o consumidor «desista do contrato» [cdc:art-49].",
        # real words, but from another source than the one cited
        "O decreto prevê «o consumidor pode desistir do contrato» [dec-7962:art-5].",
        # the pieces of a cut out of order
        "«fora do estabelecimento comercial … o consumidor pode desistir» [cdc:art-49].",
        # a source that was not sent
        "«Os fornecedores respondem pelos vícios de qualidade» [cdc:art-49].",
    ],
)
def test_an_excerpt_otherwise_changed_is_demoted(answer):
    result = quotes.check(answer, SENT, CHUNKS)
    assert result.ok and result.verified == 0 and len(result.demoted) == 1
    assert "«" not in quotes.demote(answer, result.demoted)


def test_typographic_quotes_are_not_checked():
    result = quotes.check(
        "O termo “arrependimento” aparece no decreto [dec-7962:art-5].", SENT, CHUNKS
    )
    assert result.ok and result.quotes == 0


def test_an_open_quote_is_detected():
    assert quotes.is_open("O CDC prevê «o consumidor pode")
    assert not quotes.is_open("O CDC prevê «o consumidor pode» [cdc:art-49]. Ele")


def test_a_misquote_shows_the_sources_only_and_an_exact_quote_is_shown():
    bad = run(generate=fake("O CDC prevê «prazo de 30 dias» [cdc:art-49]."))
    assert (bad.kind, bad.reason) == ("sources_only", "misquote")
    assert bad.trace["quotes"] == {"quotes": 1, "verified": 0, "misquoted": ["prazo de 30 dias"],
                                   "demoted": []}  # fmt: skip

    good = run(generate=fake("O CDC prevê «no prazo de 7 dias» [cdc:art-49]."))
    assert good.kind == "generated"
    assert good.text == "O CDC prevê «no prazo de 7 dias» (CDC, art. 49)."
    assert good.trace["quotes"]["verified"] == 1


def test_a_demoted_excerpt_is_shown_and_checked_without_guillemets():
    seen = []

    def ground(question, text, cited, others):
        seen.append(text)
        return Grounded(True, 0, {})

    text = "O CDC prevê que o consumidor «desista do contrato» [cdc:art-49]."
    response = run(generate=fake(text), ground=ground)
    assert response.kind == "generated"
    assert response.text == "O CDC prevê que o consumidor desista do contrato (CDC, art. 49)."
    assert seen == ["O CDC prevê que o consumidor desista do contrato [cdc:art-49]."]
    assert response.trace["quotes"]["demoted"] == ["desista do contrato"]
