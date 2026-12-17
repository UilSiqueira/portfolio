"""The "take down an AZ" button: the zones service's rules over a fake Docker, the route
the page calls, and a whole run that loses a broker mid-run on the real cluster."""

import json
import os
import subprocess
import time

import httpx
import psycopg
import pytest
from confluent_kafka import ConsumerGroupTopicPartitions, TopicPartition
from confluent_kafka.admin import AdminClient, OffsetSpec

from payments import api, load
from payments.runtime import Runtime
from payments.saga import Status
from payments.serving import Background
from payments.zones import DockerAPI, Refused, Zones, create_app


class FakeDocker:
    def __init__(self) -> None:
        self.containers = {az: {"id": f"id-{az}", "running": True, "health": "healthy"}
                           for az in ("az-a", "az-b", "az-c")}  # fmt: skip
        self.calls: list[tuple[str, str]] = []

    def brokers(self) -> dict[str, dict]:
        return {az: dict(c) for az, c in self.containers.items()}

    def _find(self, container_id: str) -> dict:
        return next(c for c in self.containers.values() if c["id"] == container_id)

    def kill(self, container_id: str) -> None:
        self.calls.append(("kill", container_id))
        self._find(container_id).update(running=False, health="none")

    def start(self, container_id: str) -> None:
        self.calls.append(("start", container_id))
        self._find(container_id).update(running=True, health="starting")


class Timers:
    """Timers that fire when the test says so."""

    def __init__(self) -> None:
        self.pending: list[tuple[float, object]] = []

    def __call__(self, delay, action):
        self.pending.append((delay, action))

    def fire(self) -> None:
        pending, self.pending = self.pending, []
        for _, action in pending:
            action()


def zones() -> tuple[Zones, FakeDocker, Timers]:
    docker, timers = FakeDocker(), Timers()
    return Zones(docker, restore_after=60, timer=timers), docker, timers


def test_a_zone_goes_down_and_comes_back_by_itself():
    service, docker, timers = zones()
    assert service.state() == {"az-a": "up", "az-b": "up", "az-c": "up"}
    assert service.down("az-b")["az-b"] == "down"
    assert docker.calls == [("kill", "id-az-b")]
    assert [delay for delay, _ in timers.pending] == [60]

    timers.fire()  # 60 s later
    assert docker.calls[-1] == ("start", "id-az-b")
    assert service.state()["az-b"] == "starting"  # up once its healthcheck passes
    docker.containers["az-b"]["health"] = "healthy"
    assert service.state()["az-b"] == "up"


def test_only_one_zone_is_down_at_a_time():
    """Two brokers down would stop every write (min ISR 2) and lose the KRaft quorum."""
    service, docker, _ = zones()
    service.down("az-b")
    with pytest.raises(Refused, match="one zone"):
        service.down("az-a")
    service.up("az-b")  # running again, but not healthy yet
    with pytest.raises(Refused, match="one zone"):
        service.down("az-a")
    docker.containers["az-b"]["health"] = "healthy"
    service.down("az-a")
    assert [call for call, _ in docker.calls] == ["kill", "start", "kill"]


def test_unknown_zones_are_refused_and_the_restore_spares_a_zone_already_back():
    service, docker, timers = zones()
    with pytest.raises(Refused, match="no zone"):
        service.down("az-z")
    service.down("az-c")
    service.up("az-c")  # the visitor brought it back first
    timers.fire()
    assert docker.calls == [("kill", "id-az-c"), ("start", "id-az-c")]


def test_the_service_answers_409_when_it_refuses():
    service, _, _ = zones()
    server = Background(create_app(service)).start()
    try:
        client = httpx.Client(base_url=server.url, timeout=5)
        assert client.post("/zones/az-b/down").json()["az-b"] == "down"
        refused = client.post("/zones/az-a/down")
        assert refused.status_code == 409 and "one zone" in refused.json()["error"]
        assert client.get("/zones").json()["az-b"] == "down"
    finally:
        server.stop()


def test_the_controller_lets_only_the_owner_press_it_and_only_on_a_zone():
    controller = load.LoadController("postgresql://unused", runtime=None,
                                     zones_url="http://zones.invalid")  # fmt: skip
    with pytest.raises(load.Forbidden):
        controller.zone("no-run-yet", "az-b", "down")
    controller.run = load.Run("r1", "the-token", 10, 10, 0, time.time())
    with pytest.raises(load.Forbidden):
        controller.zone("not-the-token", "az-b", "down")
    for az, action in (("../../containers", "down"), ("az-b", "remove"), ("AZ-B", "down")):
        with pytest.raises(ValueError):
            controller.zone("the-token", az, action)


class EventRuntime:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def _event(self, kind: str, **detail) -> None:
        self.events.append({"kind": kind, "at": time.time()} | detail)


def test_the_run_records_who_took_a_zone_down_and_who_brought_it_back():
    """The visitor presses the button; the zones service's timer brings the zone back
    while nobody is looking; the run notices on its next look and records it."""
    service, docker, timers = zones()

    def fake(request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")
        if request.method == "GET":
            return httpx.Response(200, json=service.state())
        return httpx.Response(200, json=getattr(service, parts[2])(parts[1]))

    runtime = EventRuntime()
    controller = load.LoadController("postgresql://unused", runtime, zones_url="http://zones")
    controller._http = httpx.Client(transport=httpx.MockTransport(fake))
    controller.run = load.Run("r1", "the-token", 10, 10, 0, time.time())
    assert controller.zone("the-token", "az-b", "down")["az-b"] == "down"
    assert controller.zones()["az-b"] == "down"  # from the cache the button refreshed
    timers.fire()  # 60 s later, the zones service brings it back
    controller._zones = (0.0, controller._zones[1])  # the cache has expired
    assert controller.zones()["az-b"] == "starting"
    controller.zones()
    assert [(e["kind"], e["zone"], e["by"]) for e in runtime.events] == [
        ("zone_down", "az-b", "visitor"), ("zone_up", "az-b", "timer")]  # fmt: skip


def _stalled(postgres_url: str, customer: str) -> dict[str, int]:
    """Unsettled sagas by status, step in flight and attempt: where a run is stuck."""
    with psycopg.connect(postgres_url) as db:
        rows = db.execute(
            "select s.state->>'status', s.state->>'in_flight', s.state->>'attempt', count(*)"
            " from orders o join sagas s using (order_id) where o.customer_ref = %s"
            " and s.state->>'status' not in (%s, %s, %s) group by 1, 2, 3",
            (customer, Status.COMPLETED, Status.CANCELLED, Status.NEEDS_ATTENTION),
        ).fetchall()
    return {f"{status}/{step}/attempt {attempt}": n for status, step, attempt, n in rows}


def _short_partitions(admin: AdminClient, prefix: str) -> set[str]:
    """The test's partitions with no leader or fewer than 2 in-sync replicas."""
    try:
        topics = admin.list_topics(timeout=3).topics
    except Exception as error:  # the metadata itself is part of the evidence
        return {f"metadata: {error}"}
    return {f"{name}[{pid}] leader={p.leader} isr={sorted(p.isrs)}"
            for name, topic in topics.items() if name.startswith(prefix)
            for pid, p in topic.partitions.items() if p.leader < 0 or len(p.isrs) < 2}  # fmt: skip


def _unsent(postgres_url: str) -> dict[str, int]:
    """Outbox rows the relay has not published yet, by topic."""
    with psycopg.connect(postgres_url) as db:
        rows = db.execute("select topic, count(*) from outbox where published_at is null"
                          " group by 1").fetchall()  # fmt: skip
    return dict(rows)


def _groups(admin: AdminClient, rt: Runtime) -> dict[str, dict]:
    """What the brokers say about each service's main group: its state, its coordinator,
    who owns which partition, and per partition the leader and how far behind the group
    is. Shows whether a stalled step lost its coordinator, its leader or its owner. A
    broker that does not answer is part of the evidence, so errors are kept, not raised."""
    try:
        metadata = admin.list_topics(timeout=5).topics
    except Exception as error:
        return {"metadata": repr(error)}
    found = {}
    for name, (topic, _handler) in rt.routes.items():
        group, source = rt.prefix + name, rt.prefix + topic
        try:
            info = admin.describe_consumer_groups([group], request_timeout=5)[group].result()
            ask = [ConsumerGroupTopicPartitions(group)]
            committed = admin.list_consumer_group_offsets(ask, request_timeout=5)[group].result()
        except Exception as error:
            found[name] = {"error": repr(error)}
            continue
        done = {tp.partition: tp.offset for tp in committed.topic_partitions
                if tp.topic == source}  # fmt: skip
        owners = {tp.partition: m.client_id for m in info.members
                  for tp in m.assignment.topic_partitions}  # fmt: skip
        # The end offsets come from the admin client: a throwaway consumer asking for
        # watermarks while a broker was down aborted the whole process (librdkafka).
        partitions = sorted(metadata[source].partitions.items())
        ends = admin.list_offsets({TopicPartition(source, pid): OffsetSpec.latest()
                                   for pid, _ in partitions}, request_timeout=5)  # fmt: skip
        lag = {}
        for (pid, partition), end in zip(partitions, ends.values(), strict=True):
            where = f"leader={partition.leader} owner={owners.get(pid)}"
            try:
                high = end.result().offset
            except Exception as error:
                high, where = -1, f"{where} ({error})"
            if high < 0:  # the partition's leader did not answer
                lag[pid] = f"end offset unknown {where}"
                continue
            if behind := high - max(done.get(pid, 0), 0):
                lag[pid] = f"behind={behind} {where}"
        found[name] = {"state": str(info.state), "coordinator": info.coordinator.id,
                       "members": len(info.members), "lagging": lag}  # fmt: skip
    return found


def _consumers(rt: Runtime) -> dict[str, str]:
    """Each main-topic consumer: the partitions it owns, what it handled, its last error."""
    return {w.client_id: f"partitions={sorted(w.assigned)} handled={w.stats.handled}"
            + (f" error={w.stats.errors[-1]}" if w.stats.errors else "")
            for w in rt.workers if w.level == 0}  # fmt: skip


@pytest.mark.kafka
@pytest.mark.postgres
def test_a_run_loses_the_az_b_broker_mid_run_and_still_scores_clean(
    kafka_bootstrap, postgres_url, prefix, conn, stack
):
    """120 orders in 4 s; the owner takes AZ-b's broker down while they arrive. With
    3 replicas and min ISR 2, the two brokers left keep taking writes; the run brings
    AZ-b back before the scoreboard, which finds every order settled exactly once."""
    socket = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")
    docker = DockerAPI(socket, project="payments")
    assert set(docker.brokers()) == {"az-a", "az-b", "az-c"}
    service = Zones(docker, restore_after=600)  # the run's end brings it back, not the timer
    zones_server = Background(create_app(service)).start()
    try:
        with Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=(0.3, 0.6),
                     partitions=6, services=stack.services) as rt:  # fmt: skip
            controller = load.LoadController(
                postgres_url, rt, sims_url=stack.sims, drain_limit=120, zones_url=zones_server.url
            )
            server = Background(api.create_app(postgres_url, "whsec_unused", controller)).start()
            client = httpx.Client(base_url=server.url, timeout=15)
            started = client.post("/demo/runs", json={"orders": 120, "seconds": 4})
            token = {"X-Run-Token": started.json()["control_token"]}
            while controller.run.sent < 20:
                time.sleep(0.05)
            down = client.post("/demo/runs/current/zone", json={"zone": "az-b", "action": "down"},
                               headers=token)  # fmt: skip
            assert down.status_code == 200, down.text
            assert down.json()["result"]["az-b"] == "down"
            again = client.post("/demo/runs/current/zone", json={"zone": "az-a", "action": "down"},
                                headers=token)  # fmt: skip
            assert again.status_code == 400 and "one zone" in again.text

            # When the run fails, say where it stalled: the sagas still open as the drain
            # ends, any partition that lost its leader or its in-sync quorum meanwhile, the
            # outbox rows not yet published, and what each consumer owns and handled.
            admin, stalled, short = AdminClient({"bootstrap.servers": kafka_bootstrap}), {}, set()
            unsent, consumers, groups, asked = {}, {}, {}, 0.0
            deadline = time.monotonic() + 180
            while (status := client.get("/demo/runs/current").json())["state"] != "done":
                assert time.monotonic() < deadline, status
                if status["state"] == "draining":
                    stalled = _stalled(postgres_url, controller.run.customer)
                    short |= _short_partitions(admin, prefix)
                    unsent, consumers = _unsent(postgres_url), _consumers(rt)
                    if stalled and time.monotonic() - asked > 15:  # the slow, broker-side view
                        groups, asked = _groups(admin, rt), time.monotonic()
                time.sleep(0.5)
            server.stop()
    finally:
        zones_server.stop()
        subprocess.run(["docker", "compose", "up", "-d", "--wait", "kafka-2"], check=True,
                       capture_output=True, timeout=180)  # fmt: skip

    board = status["scoreboard"]
    evidence = {"timed_out": status["timed_out"], "orders": board["orders"],
                "open as the drain ended": stalled, "short partitions": sorted(short),
                "unsent outbox": unsent, "consumers": consumers, "groups": groups}  # fmt: skip
    # a string, so pytest prints all of it (it shortens any other message to one line)
    report = json.dumps({"checks": board["checks"], **evidence}, indent=1, default=str)
    assert board["passed"], report
    assert board["orders"]["completed"] == 118 == board["charged"]
    zone_events = [(e["kind"], e["by"]) for e in status["events"] if e["kind"].startswith("zone")]
    assert zone_events == [("zone_down", "visitor"), ("zone_up", "run")]
    assert docker.brokers()["az-b"]["running"]
