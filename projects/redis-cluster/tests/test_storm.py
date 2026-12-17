"""The storm: its pieces without Docker (the bulkhead, the API), then real runs against
the compose cluster with a fault in the middle, scored."""

import json
import re
import threading
from pathlib import Path

import pytest

from rcluster import chaos, recording
from rcluster.app import create_app
from rcluster.faults import Refused
from rcluster.storm import DB_CAP, Bulkhead, Busy, Forbidden, Shed, Storm


def test_the_bulkhead_refuses_at_once_when_full():
    bulkhead = Bulkhead(2)
    inside, release = threading.Barrier(3), threading.Event()

    def hold():
        with bulkhead.enter():
            inside.wait()
            release.wait()

    holders = [threading.Thread(target=hold) for _ in range(2)]
    for t in holders:
        t.start()
    inside.wait()
    with pytest.raises(Shed), bulkhead.enter():
        pass
    release.set()
    for t in holders:
        t.join()
    with bulkhead.enter():  # free again
        pass


class FakeRun:
    run_id, token = "0123abcd", "secret"

    def public(self) -> dict:
        return {"run_id": self.run_id, "state": "running"}


class FakeStorm:
    recordings = None

    def __init__(self) -> None:
        self.started: list[tuple] = []
        self.acts: list[tuple] = []

    def start(self, seconds, wait, placement):
        if self.started:
            raise Busy("run 0123abcd in progress")
        if not 5 <= seconds <= 120:
            raise ValueError("seconds: 5 to 120")
        if placement not in ("right", "wrong"):
            raise ValueError("placement: right or wrong")
        self.started.append((seconds, wait, placement))
        return FakeRun()

    def status(self):
        return FakeRun().public() if self.started else None

    def act(self, token, action, shard=None, az=None, method=None):
        if token != FakeRun.token:
            raise Forbidden()
        if shard == "C":
            raise Refused("one fault at a time")
        self.acts.append((action, shard, az, method))
        return {"b1": {"state": "down"}}

    def series(self):
        return None

    def latest(self):
        return None


def test_the_storm_api(serve):
    storm = FakeStorm()
    http = serve(create_app(storm))
    assert http.get("/demo/runs/current").status_code == 404
    assert http.post("/demo/runs", json={"seconds": 500}).status_code == 400
    assert http.post("/demo/runs", json={"seconds": 30, "wait": "yes"}).status_code == 400
    assert http.post("/demo/runs", json={"seconds": 30, "placement": "x"}).status_code == 400
    started = http.post("/demo/runs", json={"seconds": 30})
    assert started.status_code == 201 and started.json()["control_token"] == "secret"
    assert storm.started == [(30.0, True, "right")]
    assert http.post("/demo/runs", json={"seconds": 30}).status_code == 409
    owner = {"X-Run-Token": "secret"}
    kill = http.post("/demo/runs/current/kill-primary", json={"shard": "B"}, headers=owner)
    assert kill.status_code == 200 and storm.acts == [("kill-primary", "B", None, None)]
    stranger = http.post("/demo/runs/current/stop", headers={"X-Run-Token": "guess"})
    assert stranger.status_code == 403
    busy = http.post("/demo/runs/current/kill-primary", json={"shard": "C"}, headers=owner)
    assert busy.status_code == 409
    assert http.post("/demo/runs/current/reboot", headers=owner).status_code == 404
    assert http.post("/demo/runs/current/stop", json=[1], headers=owner).status_code == 400
    assert http.post("/demo/runs", content=b"x" * 2000).status_code == 400
    assert http.get("/demo/recordings/..%2Fetc").status_code == 404
    exported = http.get("/metrics").content  # every label at 0 from the start, for rate()
    assert b"rcluster_reads_total" in exported
    assert b'rcluster_redirects_total{kind="ask"} 0.0' in exported
    page = http.get("/demos/redis/")
    assert page.status_code == 200 and b"demo.js" in page.content
    assert http.get("/demos/redis/sample-run.json").json()["run"]["scoreboard"]["passed"]
    assert "javascript" in http.get("/demos/redis/theme.js").headers["content-type"]


def test_every_series_the_page_draws_is_recorded():
    """The page reads series by name (`rec.series.x`, `series(rec, "x", ...)`): each name
    must be a query of the recording, or a chart is empty in every replay."""
    web = Path(__file__).resolve().parents[1] / "src" / "rcluster" / "web" / "redis"
    code = (web / "model.js").read_text() + (web / "demo.js").read_text()
    used = set(re.findall(r"rec\.series\.(\w+)", code)) | set(
        re.findall(r"series\(rec, \"(\w+)\"", code)
    )
    assert used, "no series found: the pattern is out of date"
    assert used <= set(recording.QUERIES), used - set(recording.QUERIES)
    sample = json.loads((web / "sample-run.json").read_text())
    assert set(sample["queries"]) == set(recording.QUERIES), "re-record the sample"


@pytest.fixture
def storm(formed, database):
    """An in-process storm whose faults go straight to Docker (no faults container), on
    the right placement; put back afterwards whatever happened."""
    from rcluster.faults import DockerAPI, Faults

    chaos.restore("right")
    made = []

    def make(**options) -> Storm:
        made.append(Storm(faults=Faults(DockerAPI(), restore_after=90), **options))
        return made[-1]

    yield make
    for s in made:
        s.close()
    chaos.restore("right")


def storm_with_a_killed_primary(storm: Storm):
    run = storm.start(seconds=25, wait=True)
    chaos.wait_for(lambda: run.writes["confirmed"] > 200 and run.reads["cache"] > 200, 15,
                   "traffic")  # fmt: skip
    with pytest.raises(Forbidden):
        storm.act("not the token", "kill-primary", shard="B")
    storm.act(run.token, "kill-primary", shard="B")
    with pytest.raises(Refused, match="one fault at a time"):
        storm.act(run.token, "zone-down", az="az-c")
    return storm.wait_done(180)


@pytest.mark.cluster
@pytest.mark.chaos
def test_a_storm_with_a_killed_primary_holds_every_promise(storm):
    """Primary B dies mid-run. Its writes fail until the replica takes over; reads of its
    keys go to the database, through the bulkhead; the limiter lets requests through
    without Redis. Afterwards: nothing confirmed lost, the database never above its cap,
    every node back, B's primary in az-b again."""
    controller = storm()
    run = storm_with_a_killed_primary(controller)
    board = run.scoreboard
    assert board["passed"], board
    assert board["writes"]["lost_confirmed"] == 0
    assert board["outage_seconds"]["B"] > 3  # node timeout, then the election
    assert board["reads"].get("fallback", 0) > 0  # Redis did not answer: the database did
    assert board["database"]["peak_in_flight"] <= DB_CAP
    assert board["limiter"].get("fail_open", 0) > 0
    assert board["rebalanced"] == "failover"
    kinds = [e["kind"] for e in run.events]
    assert kinds[0] == "run_started" and kinds[-1] == "run_ended" and "kill-primary" in kinds
    with pytest.raises(Forbidden):  # the run is over: its token is spent
        controller.act(run.token, "stop")


@pytest.mark.cluster
@pytest.mark.chaos
def test_without_the_bulkhead_the_database_takes_what_redis_cannot(storm):
    """The same storm with the bulkhead wide open: while B is down every reader that
    misses goes to the database at once, and the scoreboard says so."""
    run = storm_with_a_killed_primary(storm(db_cap=1_000))
    board = run.scoreboard
    assert board["database"]["peak_in_flight"] > DB_CAP, board["database"]
    failed = [name for name, ok in board["checks"].items() if not ok]
    assert failed == [f"the database never had more than {DB_CAP} reads at once"], board


@pytest.mark.cluster
@pytest.mark.chaos
def test_a_storm_on_the_wrong_placement_loses_every_shard_with_one_az(storm):
    """Started with placement "wrong", the run first re-forms the cluster with each
    replica in its primary's AZ. Then AZ-b down takes B's primary and its replica at once:
    B's slots have no node left, and with full coverage required, A and C stop too."""
    controller = storm()
    run = controller.start(seconds=20, wait=True, placement="wrong")
    chaos.wait_for(lambda: run.state == "running" and run.writes["confirmed"] > 200, 60,
                   "the wrong layout, then traffic")  # fmt: skip
    assert [e["kind"] for e in run.events][:1] == ["formed"]
    controller.act(run.token, "zone-down", az="az-b")
    run = controller.wait_done(180)
    board = run.scoreboard
    for shard in "AC":  # never lost a node, still refused writes for seconds
        assert board["errors"][shard].get("ClusterDownError", 0) > 0, board["errors"]
        assert board["outage_seconds"][shard] > 3, board["outage_seconds"]
    assert board["checks"]["each primary where the wrong placement puts it"], board["checks"]


@pytest.mark.cluster
@pytest.mark.chaos
def test_a_storm_moving_slots_loses_no_write_and_puts_them_back(storm):
    """Mid-run, B's top 1,000 slots move to C's primary the legacy way: the writers to
    keys already moved get ASK, follow it, and nothing is lost, not even an unconfirmed
    write. At the end the slots go back (atomic), with their data."""
    controller = storm()
    # Long enough for the legacy move (about 16 s here, more on a CI runner) to end while
    # the traffic still runs.
    run = controller.start(seconds=45, wait=True)
    chaos.wait_for(lambda: run.writes["confirmed"] > 200, 15, "traffic")
    with pytest.raises(ValueError):
        controller.act(run.token, "reshard", method="fast")
    controller.act(run.token, "reshard", method="legacy")
    with pytest.raises(Refused, match="once per run"):  # refused while it moves, too
        controller.act(run.token, "reshard", method="atomic")
    run = controller.wait_done(180)
    board = run.scoreboard
    assert board["passed"], board
    assert "no write lost while the slots moved" in board["checks"]
    assert board["reshards"][0]["method"] == "legacy" and board["reshards"][0]["keys"] > 0
    assert board["redirects"]["B"].get("ask", 0) > 0, board["redirects"]
    assert board["rebalanced"] == "slots"
    kinds = [e["kind"] for e in run.events]
    assert kinds.index("reshard") < kinds.index("reshard_done")
    print(board["reshards"], board["redirects"], board["writes"])
