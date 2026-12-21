"""The runtime's watchdog: a consumer group that owns no partition for too long gets new
consumers (no Kafka needed; the threads and the clock are stand-ins)."""

from prometheus_client import REGISTRY

from payments.runtime import Runtime, Slot
from payments.worker import Worker


class Alive:
    """A worker thread that is still running."""

    def is_alive(self) -> bool:
        return True


def runtime(*consumers: tuple[str, int, set[int]]) -> Runtime:
    """A runtime that was never started, with one slot per (group, level, partitions)."""
    rt = Runtime(services={}, stall_after=5)
    for n, (group, level, partitions) in enumerate(consumers):
        slot = Slot(f"{group}-{level}.{n}", group=group, level=level, thread=Alive())
        rt.slots.append(slot)
        rt.current[slot.name] = Worker(group, "topic", handler=lambda conn, payload: None,
                                       conn=None, kafka=None, producer=None, level=level,
                                       client_id=f"{group}.{level}.{n}",
                                       assigned=set(partitions))  # fmt: skip
    return rt


def worker(rt: Runtime, group: str, level: int = 0) -> Worker:
    return next(w for w in rt.workers if w.name == group and w.level == level)


def recreated(group: str, level: int = 0) -> float:
    labels = {"consumer": group, "level": str(level)}
    return REGISTRY.get_sample_value("payments_consumers_recreated_total", labels) or 0


def test_a_group_that_owns_no_partition_for_too_long_gets_new_consumers():
    rt = runtime(("t-orch", 0, set()), ("t-stock", 0, {0, 1, 2}))
    before = recreated("t-orch")
    rt._watch_assignments(now=100)
    rt._watch_assignments(now=104.9)
    assert not worker(rt, "t-orch").recreate  # under 5 s: a join can take that long
    rt._watch_assignments(now=105)
    assert worker(rt, "t-orch").recreate
    assert not worker(rt, "t-stock").recreate
    assert recreated("t-orch") - before == 1
    assert rt.events[-1]["kind"] == "recreated"
    assert rt.events[-1]["consumers"] == ["t-orch.0.0"]


def test_an_idle_extra_consumer_is_normal_when_another_owns_the_partitions():
    rt = runtime(("t-pool", 0, {0, 1, 2}), ("t-pool", 0, set()))  # more consumers than partitions
    rt._watch_assignments(now=0)
    rt._watch_assignments(now=60)
    assert not any(w.recreate for w in rt.workers)


def test_partitions_arriving_in_time_restart_the_clock():
    rt = runtime(("t-late", 1, set()))
    late = worker(rt, "t-late", 1)
    rt._watch_assignments(now=0)
    late.assigned = {0}  # joined after 4 s, e.g. while a broker was down
    rt._watch_assignments(now=4)
    late.assigned = set()  # lost them in a rebalance
    rt._watch_assignments(now=6)
    rt._watch_assignments(now=10.9)
    assert not late.recreate
    rt._watch_assignments(now=11)
    assert late.recreate


def test_every_consumer_of_a_stalled_group_is_replaced():
    rt = runtime(("t-both", 0, set()), ("t-both", 0, set()))
    rt._watch_assignments(now=0)
    rt._watch_assignments(now=5)
    assert all(w.recreate for w in rt.workers)
