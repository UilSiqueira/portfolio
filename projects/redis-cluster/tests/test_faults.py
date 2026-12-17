"""The fault service's rules, against a fake Docker: one fault at a time, only nodes of
this project, and everything back by itself after the time limit."""

import pytest

from rcluster.faults import Faults, Node, Refused, create_app

LAYOUT = {"a1": ("az-a", 11), "b1": ("az-b", 12), "c1": ("az-c", 13),
          "a2": ("az-a", 21), "b2": ("az-b", 22), "c2": ("az-c", 23)}  # fmt: skip


class FakeDocker:
    def __init__(self) -> None:
        self.running = dict.fromkeys(LAYOUT, True)
        self.on_bus = dict.fromkeys(LAYOUT, True)
        self.calls: list[tuple] = []

    def nodes(self) -> dict[str, Node]:
        return {name: Node(name, f"id-{name}", az, f"10.77.0.{n}:6379", f"10.77.1.{n}",
                           self.running[name], self.on_bus[name])
                for name, (az, n) in LAYOUT.items()}  # fmt: skip

    def kill(self, container: str) -> None:
        self.calls.append(("kill", container))
        self.running[container.removeprefix("id-")] = False

    def start(self, container: str) -> None:
        self.calls.append(("start", container))
        self.running[container.removeprefix("id-")] = True

    def disconnect(self, container: str) -> None:
        self.calls.append(("disconnect", container))
        self.on_bus[container.removeprefix("id-")] = False

    def connect(self, container: str, ip: str) -> None:
        self.calls.append(("connect", container, ip))
        self.on_bus[container.removeprefix("id-")] = True


class Timers:
    """Holds the restore timers instead of running them, so a test fires them."""

    def __init__(self) -> None:
        self.pending: list[tuple[float, object]] = []

    def __call__(self, delay: float, action) -> None:
        self.pending.append((delay, action))

    def fire(self) -> None:
        for _, action in self.pending:
            action()
        self.pending.clear()


@pytest.fixture
def docker() -> FakeDocker:
    return FakeDocker()


@pytest.fixture
def timers() -> Timers:
    return Timers()


@pytest.fixture
def faults(docker, timers) -> Faults:
    return Faults(docker, restore_after=60, timer=timers)


def states(faults: Faults) -> dict[str, str]:
    return {name: n["state"] for name, n in faults.nodes().items()}


def test_a_kill_takes_one_node_down_and_schedules_its_return(faults, docker, timers):
    faults.kill("b1")
    assert states(faults)["b1"] == "down"
    assert [s for s in states(faults).values() if s != "up"] == ["down"]
    assert [delay for delay, _ in timers.pending] == [60]
    timers.fire()
    assert set(states(faults).values()) == {"up"}


def test_an_isolated_node_comes_back_on_the_bus_at_its_own_address(faults, docker, timers):
    faults.isolate("b1")
    assert states(faults)["b1"] == "isolated"
    assert docker.running["b1"]  # cut off, not dead: clients still reach it
    faults.restore()
    assert ("connect", "id-b1", "10.77.1.12") in docker.calls
    assert set(states(faults).values()) == {"up"}


def test_a_zone_down_kills_both_nodes_of_that_zone(faults):
    faults.zone_down("az-b")
    assert {n for n, s in states(faults).items() if s != "up"} == {"b1", "b2"}


def test_only_one_fault_at_a_time(faults):
    faults.kill("b1")
    for fault, target in (("kill", "c1"), ("isolate", "a1"), ("zone_down", "az-c")):
        with pytest.raises(Refused, match="one fault at a time"):
            getattr(faults, fault)(target)
    faults.restore()
    faults.kill("c1")  # all up again: allowed


@pytest.mark.parametrize("node", ["x9", "B1", "a3", "../containers", ""])
def test_unknown_nodes_and_zones_are_refused(faults, docker, node):
    with pytest.raises(Refused, match="no node"):
        faults.kill(node)
    with pytest.raises(Refused, match="no zone"):
        faults.zone_down(f"az-{node}")
    assert docker.calls == []


def test_a_restore_cancels_the_timer_of_the_fault_it_undid(faults, docker, timers):
    """Killed, restored by hand, killed again: the first fault's timer must not end the
    second fault early."""
    faults.kill("b1")
    first = timers.pending.pop()
    faults.restore()
    faults.kill("c1")
    first[1]()
    assert states(faults)["c1"] == "down"
    timers.fire()
    assert states(faults)["c1"] == "up"


def test_the_http_api(faults, serve):
    http = serve(create_app(faults))
    assert http.get("/nodes").json()["a1"] == {"az": "az-a", "addr": "10.77.0.11:6379",
                                               "state": "up"}  # fmt: skip
    assert http.post("/nodes/b1/kill").json()["b1"]["state"] == "down"
    assert http.post("/nodes/c1/isolate").status_code == 409
    assert http.post("/zones/az-q/down").status_code == 409
    assert http.post("/restore").json()["b1"]["state"] == "up"
    assert http.get("/nodes/b1/kill").status_code == 405  # a fault is never a GET
