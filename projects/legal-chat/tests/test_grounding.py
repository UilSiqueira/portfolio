"""The grounding check (ADR-0019): what the checker sees, and how its reply becomes a verdict."""

from legal_chat.answer import Generation
from legal_chat.corpus.schema import LegalChunk
from legal_chat.guardrails.grounding import Grounded, GroundingCheck, check_input, parse_verdict


def chunk(chunk_id: str, text: str) -> LegalChunk:
    return LegalChunk(id=chunk_id, kind="article", norm=chunk_id.split(":")[0], label=chunk_id,
                      hierarchy=(), text=text, url="https://www.planalto.gov.br/x",
                      snapshot="test")  # fmt: skip


CHUNKS = {c.id: c for c in (
    chunk("dec-11034:art-13", "sete dias corridos"),
    chunk("dec-11034:art-1", "SAC dos serviços regulados"),
    chunk("dec-11034:art-5", "atendimento por humano"),
    chunk("cdc:art-49", "7 dias"),
)}  # fmt: skip


def reply(text, stop="end_turn"):
    seen = []

    def generate(system, user):
        seen.append((system, user))
        return Generation(text, stop, usage={"output_tokens": 5})

    return generate, seen


def test_the_checker_sees_texts_by_role_and_each_decree_scope():
    text = check_input("Quanto tempo?", "Sete dias [dec-11034:art-13].", ["dec-11034:art-13"],
                       ["dec-11034:art-5", "dec-11034:art-13", "nao:existe"],
                       lambda i: CHUNKS[i].text if i in CHUNKS else None)  # fmt: skip
    assert "<trechos_citados>\n[dec-11034:art-13] sete dias corridos\n</trechos_citados>" in text
    assert "<outros_trechos>\n[dec-11034:art-5] atendimento por humano\n</outros_trechos>" in text
    assert "<ambito>\n[dec-11034:art-1] SAC dos serviços regulados\n</ambito>" in text
    assert text.endswith("<resposta>\nSete dias [dec-11034:art-13].\n</resposta>")
    assert "nao:existe" not in text


def test_the_claims_decide():
    good = '{"claims": [{"claim": "a", "supported": true}], "faithful": false}'
    bad = 'x {"claims": [{"claim": "a", "supported": true}, {"claim": "b", "supported": false}]}'
    assert parse_verdict(good)[0] is True
    assert parse_verdict(bad)[0] is False
    assert parse_verdict('{"faithful": true}')[0] is True  # no claims: the summary decides
    assert parse_verdict("[1, 2]")[0] is None and parse_verdict("sem json")[0] is None


def test_a_check_returns_the_verdict_and_counts_unsupported_claims():
    generate, seen = reply('{"claims": [{"claim": "revogado", "supported": false}], '
                           '"faithful": false}')  # fmt: skip
    check = GroundingCheck(generate, CHUNKS)
    result = check("q [CPF]", "Foi revogado [cdc:art-49].", ["cdc:art-49"], [])
    assert result == Grounded(False, 1, {"output_tokens": 5})
    system, user = seen[0]
    assert system == check.prompt.system and check.prompt.ref == "grounding-v3"
    assert "<pergunta>\nq [CPF]\n</pergunta>" in user


def test_no_usable_reply_is_no_verdict():
    for text, stop in (('{"faithful": true}', "max_tokens"), ("não sei", "end_turn")):
        generate, _ = reply(text, stop)
        assert GroundingCheck(generate, CHUNKS)("q", "a", [], []).ok is None


def test_an_answer_about_what_the_law_does_not_say_goes_to_the_careful_checker():
    fast, fast_seen = reply('{"claims": [{"claim": "a", "supported": true}]}')
    careful, careful_seen = reply('{"claims": [{"claim": "a", "supported": false}]}')
    check = GroundingCheck(fast, CHUNKS, careful=careful)
    assert check("q", "O prazo é de 7 dias [cdc:art-49].", ["cdc:art-49"], []).careful is False
    result = check("q", "O CDC não especifica isso [cdc:art-49].", ["cdc:art-49"], [])
    assert (result.ok, result.careful) == (False, True)
    assert (len(fast_seen), len(careful_seen)) == (1, 1)
    assert GroundingCheck(fast, CHUNKS)("q", "A lei não prevê isso.", [], []).careful is False


def test_a_supported_answer_about_another_situation_fails_with_grounding_v3():
    from legal_chat.generation.prompt import load

    off = '{"claims": [{"claim": "a", "supported": true}], "faithful": true, "responde": false}'
    generate, _ = reply(off)
    check = GroundingCheck(generate, CHUNKS, prompt=load("grounding-v3"))
    assert "responde" in check.prompt.system
    result = check("Quanto tempo a loja tem?", "Sete dias [cdc:art-49].", ["cdc:art-49"], [])
    assert (result.ok, result.unsupported, result.answers) == (False, 0, False)
    on, _ = reply('{"claims": [{"claim": "a", "supported": true}], "responde": true}')
    assert GroundingCheck(on, CHUNKS)("q", "a", [], []).ok is True
    odd, _ = reply('{"claims": [{"claim": "a", "supported": true}], "responde": "sim"}')
    assert GroundingCheck(odd, CHUNKS)("q", "a", [], []).answers is None  # not a verdict
