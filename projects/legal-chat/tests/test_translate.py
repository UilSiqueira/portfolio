"""An English page: the answer is written and checked in Portuguese, then translated."""

import pytest

from legal_chat import app
from legal_chat.answer import Generation
from legal_chat.translate import SYSTEM, translate

PT = "O CDC prevê que «o consumidor pode desistir do contrato» (CDC, art. 49)."
EN = 'The CDC provides that "the consumer may withdraw from the contract" (CDC, art. 49).'
EN_MARKED = 'The CDC provides that "the consumer may withdraw from the contract" [C1].'


def model(reply=EN_MARKED, stop="end_turn", seen=None):
    def generate(system, user):
        if seen is not None:
            seen.append((system, user))
        return Generation(reply, stop, usage={"output_tokens": 12})

    return generate


def test_a_translation_keeps_the_leading_space():
    seen = []
    result = translate(" " + PT, model(seen=seen))
    assert (result.text, result.reason) == (" " + EN, None)
    marked = "O CDC prevê que «o consumidor pode desistir do contrato» [C1]."
    assert seen == [(SYSTEM, f"<text>\n{marked}\n</text>")]  # the model never sees it


@pytest.mark.parametrize(
    ("generate", "allow", "reason"),
    [
        (model(), lambda: "daily-cap", "daily-cap"),
        (model(stop="max_tokens"), None, "stopped:max_tokens"),
        (model(reply=""), None, "stopped:end_turn"),
        (model(reply="The consumer may withdraw."), None, "citation-lost"),
        (model(reply="The consumer may withdraw [C1] [C1]."), None, "citation-lost"),
        (model(reply="The consumer may withdraw [C2]."), None, "citation-lost"),
        (model(reply=EN_MARKED + " See https://x.io"), None, "link"),
    ],
)
def test_anything_but_a_clean_translation_shows_the_portuguese(generate, allow, reason):
    result = translate(PT, generate, allow)
    assert (result.text, result.reason) == (PT, reason)


def test_a_model_error_shows_the_portuguese():
    def broken(system, user):
        raise TimeoutError

    assert translate(PT, broken).reason == "model-error:TimeoutError"


# --- the service: the same answer and checks, then the translation -------------------

needs_corpus = pytest.mark.skipif(
    not (app.DATA_DIR / "chunks.jsonl").exists(), reason="run `make ingest` first"
)
QUESTION = "Comprei pela internet e me arrependi, posso devolver?"
ANSWER = "O CDC prevê que «o consumidor pode desistir do contrato» [cdc:art-49]."


@pytest.fixture
def service():
    calls = []

    def generate(system, user):
        calls.append(system)
        if system == SYSTEM:
            return Generation(EN_MARKED, "end_turn")
        return Generation(ANSWER, "end_turn")

    service = app.Service(app.DATA_DIR, generate=generate)
    service.allow_model = lambda: None
    service.ground = None
    return service, calls


@needs_corpus
def test_english_page_shows_the_checked_answer_translated(service):
    service, calls = service
    data = service.ask(QUESTION, "en")
    assert data["kind"] == "generated" and data["text"] == EN
    assert calls[0] != SYSTEM and calls[1] == SYSTEM  # answer first, in Portuguese


@needs_corpus
def test_portuguese_page_makes_no_translation(service):
    service, calls = service
    data = service.ask(QUESTION, "pt")
    assert data["text"].startswith("O CDC prevê") and SYSTEM not in calls


@needs_corpus
def test_english_stream_sends_translated_parts_and_a_matching_end(service):
    service, calls = service
    events = list(service.ask_stream(QUESTION, "en"))
    parts = [e["text"] for e in events if e["type"] == "part"]
    assert parts == [EN]
    assert events[-1]["type"] == "end" and events[-1]["text"] == "".join(parts)
