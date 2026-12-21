"""The worker's offset commit around a rebalance, and its exit when the watchdog replaces it
(no Kafka needed)."""

import threading

import pytest
from confluent_kafka import KafkaError, KafkaException
from prometheus_client import REGISTRY

from payments.worker import Worker


class Refusing:
    """A consumer whose commit fails with `code`."""

    def __init__(self, code: int) -> None:
        self.code = code

    def commit(self, **_kwargs) -> None:
        raise KafkaException(KafkaError(self.code))


def worker(code: int) -> Worker:
    return Worker("t-commit", "saga.payment.commands", handler=lambda conn, payload: None,
                  conn=None, kafka=Refusing(code), producer=None)  # fmt: skip


def lost() -> float:
    return REGISTRY.get_sample_value("payments_commits_lost_total", {"consumer": "t-commit"}) or 0


@pytest.mark.parametrize("code", [KafkaError.ILLEGAL_GENERATION, KafkaError.REBALANCE_IN_PROGRESS,
                                  KafkaError._ASSIGNMENT_LOST])  # fmt: skip
def test_a_commit_refused_by_a_rebalance_is_not_a_crash(code):
    before = lost()
    moved = worker(code)
    moved._commit(message=None)  # the new owner gets the message again; the inbox drops it
    assert moved.stats.uncommitted == 1
    assert lost() - before == 1


def test_any_other_commit_failure_still_stops_the_worker():
    with pytest.raises(KafkaException):
        worker(KafkaError._TRANSPORT)._commit(message=None)


class Idle:
    """A consumer that never gets a partition, like one whose join was lost."""

    def __init__(self, worker_box: list) -> None:
        self.calls: list[str] = []
        self.box = worker_box

    def subscribe(self, _topics, **_callbacks) -> None:
        self.calls.append("subscribe")

    def poll(self, _timeout):
        self.calls.append("poll")
        if self.calls.count("poll") == 3:
            self.box[0].recreate = True  # what the runtime's watchdog does
        return None

    def unsubscribe(self) -> None:
        self.calls.append("unsubscribe")

    def close(self) -> None:
        self.calls.append("close")


def test_a_worker_marked_for_recreation_leaves_and_closes_its_consumer():
    box: list[Worker] = []
    idle = Idle(box)
    box.append(Worker("t-idle", "saga.replies", handler=lambda conn, payload: None,
                      conn=None, kafka=idle, producer=None))  # fmt: skip
    box[0].run(threading.Event(), poll=0)  # returns: the supervisor starts a new worker
    assert idle.calls == ["subscribe", "poll", "poll", "poll", "unsubscribe", "close"]
