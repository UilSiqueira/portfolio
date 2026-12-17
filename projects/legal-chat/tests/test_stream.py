"""The streamed answer: sentences released only once checked (fake model and checker)."""

import pytest
from test_answer import CHUNKS, HITS

from legal_chat.answer import Generation, Response
from legal_chat.guardrails.grounding import Grounded
from legal_chat.guardrails.scope import Decision
from legal_chat.stream import CUT, as_stream, respond_stream, sentence_end

FIRST = "O CDC prevê que o consumidor pode desistir em 7 dias [cdc:art-49]. "
SECOND = "O fornecedor deve informar os meios para isso [dec-7962:art-5]. "
THIRD = "Isso vale para compras fora da loja [cdc:art-49]."
ANSWER = FIRST + SECOND + THIRD


def model(text: str, pieces: int = 0, stop: str = "end_turn", fail_after: int | None = None):
    """A stream that writes `text` a few characters at a time."""
    size = pieces or 7

    def stream(system, user):
        for i in range(0, len(text), size):
            if fail_after is not None and i >= fail_after:
                raise TimeoutError
            yield text[i : i + size]
        yield Generation(text.strip(), stop, {"output_tokens": 9})

    return stream


def checker(verdicts=None):
    """Grounds each text it is asked about; `verdicts` maps a substring to a verdict."""
    calls = []

    def ground(question, text, cited, others):
        calls.append(text)
        ok = next((v for key, v in (verdicts or {}).items() if key in text), True)
        return Grounded(ok, 0 if ok else 1, {"output_tokens": 3})

    return ground, calls


def run(stream, ground=None, allow=None, max_checks=3, decision=None):
    events = list(respond_stream(
        "Posso desistir?",
        screen=lambda q: decision or Decision(True),
        search=lambda q, k: HITS,
        chunks=CHUNKS,
        stream=stream,
        allow_model=allow,
        ground=ground,
        max_checks=max_checks,
    ))  # fmt: skip
    parts = [e for e in events[:-1]]
    assert all(isinstance(p, str) for p in parts) and isinstance(events[-1], Response)
    return parts, events[-1]


@pytest.mark.parametrize(
    ("text", "upto"),
    [
        ("O CDC prevê 7 dias [cdc:art-49]. O fornecedor", "O CDC prevê 7 dias [cdc:art-49]."),
        ("Veja o art. 49 do CDC. Ele", "Veja o art. 49 do CDC."),
        ("Diz que. [cdc:art-39]  Quando", "Diz que. [cdc:art-39]"),
        ("1. O primeiro", ""),
        ("Sim. ", ""),  # the next sentence has not started: maybe "Sim. art." is not over
        ("O prazo é de 7 dias.", ""),
    ],
)
def test_a_sentence_ends_only_where_the_next_one_starts(text, upto):
    assert text[: sentence_end(text)] == upto


def test_checked_parts_are_released_and_the_last_check_reads_the_whole_answer():
    ground, calls = checker()
    parts, response = run(model(ANSWER), ground)
    assert parts[0] == "O CDC prevê que o consumidor pode desistir em 7 dias (CDC, art. 49)."
    assert "".join(parts).strip() == response.text and response.kind == "generated"
    assert len(calls) <= 3 and calls[-1] == ANSWER and calls[0].startswith(FIRST.strip())
    assert all(calls[i] in calls[i + 1] for i in range(len(calls) - 1))  # prefixes grow
    assert response.trace["checks"] == len(calls) and response.trace["first_ms"] >= 0
    assert [s.id for s in response.sources] == ["cdc:art-49", "dec-7962:art-5"]


def test_a_later_part_that_fails_stops_the_answer_there():
    ground, calls = checker({"fornecedor": False})
    parts, response = run(model(ANSWER), ground)
    assert parts == ["O CDC prevê que o consumidor pode desistir em 7 dias (CDC, art. 49)."]
    assert (response.kind, response.reason) == ("partial", "ungrounded")
    assert response.text.endswith(CUT["pt"]) and "fornecedor" not in response.text
    assert {s.id for s in response.sources} == {"cdc:art-49", "dec-7962:art-5"}


def test_a_first_part_that_fails_shows_the_sources_only():
    ground, _ = checker({"desistir": False})
    parts, response = run(model(ANSWER), ground)
    assert parts == [] and (response.kind, response.reason) == ("sources_only", "ungrounded")


def test_a_sentence_with_no_citation_is_left_out():
    ground, calls = checker()
    parts, response = run(model("Sim, é possível. " + ANSWER + " Portanto, a loja deve aceitar."),
                          ground)  # fmt: skip
    assert parts[0].startswith("O CDC prevê")
    assert response.kind == "generated" and response.trace["dropped"] == 2
    assert "Sim, é possível" not in response.text and "Portanto" not in response.text
    assert all("Portanto" not in call and "Sim, é" not in call for call in calls)


def test_an_answer_with_no_citation_at_all_is_never_shown():
    parts, response = run(model("Sim, é possível. O prazo é curto."), checker()[0])
    assert parts == [] and response.reason == "no-citation"


def test_code_checks_stop_the_stream_before_any_model_check():
    ground, calls = checker()
    parts, response = run(model(FIRST + "Você pode devolver [cdc:art-49]. " + THIRD), ground)
    assert (response.kind, response.reason) == ("partial", "advice") and len(parts) == 1


@pytest.mark.parametrize("text", ["SEM_BASE", FIRST + SECOND + "SEM_BASE"])
def test_the_no_basis_marker_is_never_shown(text):
    parts, response = run(model(text), checker()[0])
    assert "SEM_BASE" not in "".join(parts) + response.text
    assert response.reason == "no-basis"


def test_a_broken_stream_keeps_what_was_checked():
    parts, response = run(model(ANSWER, fail_after=len(FIRST) + 20), checker()[0])
    assert (response.kind, response.reason) == ("partial", "model-error") and len(parts) == 1


def test_an_incomplete_answer_is_cut():
    parts, response = run(model(ANSWER, stop="max_tokens"), checker()[0])
    assert response.kind == "partial" and response.reason == "stopped:max_tokens"


def test_each_check_takes_an_allowance_and_the_cap_stops_the_answer():
    taken = []

    def allow():
        taken.append(1)
        return "daily-cap" if len(taken) > 2 else None

    parts, response = run(model(ANSWER), checker()[0], allow=allow)
    assert len(parts) == 1 and (response.kind, response.reason) == ("partial", "daily-cap")


def test_checks_are_capped():
    ground, calls = checker()
    run(model(ANSWER, pieces=1), ground, max_checks=2)
    assert len(calls) == 2 and calls[-1] == ANSWER


def test_without_a_checker_each_sentence_is_released_as_written():
    parts, response = run(model(ANSWER))
    assert len(parts) == 3 and response.kind == "generated"


def test_refusals_and_no_model_end_at_once():
    _, refused = run(model(ANSWER), decision=Decision(False, "out-of-scope"))
    assert refused.kind == "refused"
    parts, none = run(None)
    assert parts == [] and none.reason == "no-model"


def test_a_model_without_a_stream_is_one_part():
    parts, response = run(as_stream(lambda s, u: Generation(ANSWER, "end_turn")), checker()[0])
    assert len(parts) == 1 and response.kind == "generated"


def test_a_quote_is_checked_only_once_closed():
    # The text arrives 5 characters at a time: the excerpt is checked once it is closed.
    text = "O CDC prevê «o consumidor pode desistir do contrato» [cdc:art-49]. " + SECOND
    ground, calls = checker()
    parts, response = run(model(text, pieces=5), ground)
    assert response.kind == "generated" and response.trace["quotes"]["verified"] == 1

    bad = "O CDC prevê «o consumidor pode desistir em 30 dias» [cdc:art-49]. " + SECOND
    parts, response = run(model(bad), checker()[0])
    assert parts == [] and response.reason == "misquote"
