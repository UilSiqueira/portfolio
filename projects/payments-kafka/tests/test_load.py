"""The "Black Friday" demo: the consumer pool over the real cluster, a whole run through
the API with the real services and simulators, and the recording for the replay mode."""

import json
import os
import time

import httpx
import pytest

from payments import api, load, recording
from payments.runtime import POOL_MAX, Runtime, scripted_services
from payments.serving import Background

PARTITIONS = 6


def owners(rt: Runtime, group: str = "payment") -> list[list[int]]:
    return sorted(member["partitions"] for member in rt.pool()[group])


def settle(rt: Runtime, expect, timeout: float = 45.0) -> list[list[int]]:
    """Wait until the group's assignment matches `expect` (a predicate)."""
    deadline = time.monotonic() + timeout
    while not expect(found := owners(rt)):
        if time.monotonic() > deadline:
            raise AssertionError(f"assignment never settled: {found}")
        time.sleep(0.3)
    return found


def spread(found: list[list[int]], busy: int) -> bool:
    """Every partition owned by exactly one consumer, `busy` of them owning any."""
    flat = [p for member in found for p in member]
    return sorted(flat) == list(range(PARTITIONS)) and sum(1 for m in found if m) == busy


@pytest.mark.kafka
@pytest.mark.postgres
def test_the_pool_scales_and_the_extra_consumers_sit_idle(kafka_bootstrap, postgres_url, prefix,
                                                          conn):  # fmt: skip
    with Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=(0.3,),
                 partitions=PARTITIONS, services=scripted_services()) as rt:  # fmt: skip
        settle(rt, lambda found: spread(found, 1))
        assert rt.scale(3) == {g: 3 for g in rt.routes}
        assert [len(m) for m in settle(rt, lambda found: spread(found, 3))] == [2, 2, 2]
        rt.scale(POOL_MAX)  # 8 consumers, 6 partitions: two have nothing to do
        found = settle(rt, lambda found: len(found) == POOL_MAX and spread(found, PARTITIONS))
        assert found.count([]) == POOL_MAX - PARTITIONS
        rt.scale(1)
        assert settle(rt, lambda found: spread(found, 1)) == [list(range(PARTITIONS))]
        with pytest.raises(ValueError):
            rt.scale(POOL_MAX + 1)
    kinds = {event["kind"] for event in rt.events}
    assert {"scaled", "assigned", "revoked"} <= kinds


@pytest.mark.kafka
@pytest.mark.postgres
def test_a_black_friday_run_scales_survives_a_kill_and_scores_clean(
    kafka_bootstrap, postgres_url, prefix, conn, stack
):
    """120 orders in 4 s through the real services and simulators. The visitor adds
    consumers and kills one mid-run; the scoreboard still finds every order settled, no
    double charge, no refund, declined cards charged nothing, and stock, invoices and
    labels in step with the orders."""
    with Runtime(kafka_bootstrap, postgres_url, prefix=prefix, delays=(0.3, 0.6),
                 partitions=PARTITIONS, services=stack.services) as rt:  # fmt: skip
        controller = load.LoadController(postgres_url, rt, sims_url=stack.sims, drain_limit=90)
        server = Background(api.create_app(postgres_url, "whsec_unused", controller)).start()
        client = httpx.Client(base_url=server.url, timeout=10)
        assert client.get("/demo/runs/current").status_code == 404
        assert client.post("/demo/runs", json={"orders": 99_999, "seconds": 4}).status_code == 400

        started = client.post("/demo/runs", json={"orders": 120, "seconds": 4})
        assert started.status_code == 201
        token = {"X-Run-Token": started.json()["control_token"]}
        assert client.post("/demo/runs", json={"orders": 5, "seconds": 1}).status_code == 409
        scale = client.post("/demo/runs/current/consumers", json={"count": 3},
                            headers={"X-Run-Token": "not-the-token"})  # fmt: skip
        assert scale.status_code == 403

        while controller.run.sent < 20:
            time.sleep(0.05)
        assert client.post("/demo/runs/current/consumers", json={"count": 3},
                           headers=token).status_code == 200  # fmt: skip
        killed = client.post("/demo/runs/current/kill", json={}, headers=token)
        assert killed.status_code == 200 and killed.json()["result"].startswith("payment.0.")

        deadline = time.monotonic() + 120
        while (status := client.get("/demo/runs/current").json())["state"] != "done":
            assert time.monotonic() < deadline, status
            time.sleep(0.5)
        restarts = rt.restarts
        assert client.post("/demo/runs/current/stop", headers=token).status_code == 403  # over
        server.stop()

    board = status["scoreboard"]
    assert board["passed"], board["checks"]
    assert set(board["checks"]) >= {"no order charged twice", "nothing refunded",
                                    "Stripe and we agree on what was charged"}  # fmt: skip
    assert board["orders"]["sent"] == 120
    assert board["orders"]["cancelled"] == 2  # orders 49 and 99: declined cards
    assert board["orders"]["completed"] == 118 == board["charged"] == board["units_sold"]
    assert board["invoices"] == board["labels"] == 118
    assert restarts >= 1  # the killed consumer came back
    kinds = {event["kind"] for event in status["events"]}
    assert {"run_started", "scaled", "killed", "load_ended", "run_ended"} <= kinds
    assert len(status["consumers"]["payment"]) == 3


def test_a_recording_reads_each_query_relative_to_the_start(tmp_path):
    asked = []

    def prometheus(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        start = float(request.url.params["start"])
        values = [[start, "1"], [start + 1, "NaN"], [start + 2, "2.5"]]
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"metric": {"partition": "0"}, "values": values}],
                },
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(prometheus))
    data = recording.record("http://prometheus", 1000.0, 1060.0, client=client)
    assert {a["query"] for a in asked} == set(recording.QUERIES.values())
    assert all(a["step"] == "1.0" for a in asked)
    lanes = data["series"]["lag_by_partition"][0]
    assert lanes == {"labels": {"partition": "0"}, "values": [[0.0, 1.0], [1.0, None], [2.0, 2.5]]}
    path = recording.save(tmp_path, "abcd1234", data)
    assert json.loads(path.read_text())["duration"] == 60.0

    asked.clear()
    recording.record("http://prometheus", 0.0, 50_000.0, client=client)  # a long window
    assert float(asked[0]["step"]) * recording.MAX_POINTS >= 50_000


def test_the_controller_refuses_out_of_range_runs():
    controller = load.LoadController("postgresql://unused", runtime=None)
    for orders, seconds in ((0, 10), (load.MAX_ORDERS + 1, 10), (10, 0), (10, 500)):
        with pytest.raises(ValueError):
            controller.start(orders, seconds)
    with pytest.raises(load.Forbidden):
        controller.scale("anything", 2)


class QuietRuntime:
    """Just enough runtime for the controller's read side."""

    events: list = []

    def pool(self) -> dict:
        return {"payment": []}


def served(controller):
    return Background(api.create_app("postgresql://unused", "whsec_unused", controller)).start()


def test_the_page_and_its_sample_recording_are_served(tmp_path):
    server = served(load.LoadController("postgresql://unused", QuietRuntime(), recordings=tmp_path))
    try:
        web = httpx.Client(base_url=server.url, timeout=5)
        page = web.get("/demos/kafka/")
        assert page.status_code == 200 and 'src="demo.js"' in page.text
        assert "javascript" in web.get("/demos/kafka/model.js").headers["content-type"]
        assert "javascript" in web.get("/demos/kafka/theme.js").headers["content-type"]
        sample = web.get("/demos/kafka/sample-run.json").json()
        assert set(sample["series"]) == set(recording.QUERIES)
        assert sample["run"]["scoreboard"]["passed"]
        assert "control_token" not in json.dumps(sample) and "token" not in sample["run"]
        assert web.get("/demo/recordings/latest").status_code == 404  # none recorded yet
        assert web.get("/demo/runs/current/series").status_code == 404  # no run
    finally:
        server.stop()


def test_replay_plays_the_newest_recording_that_passed(tmp_path):
    def write(run_id: str, passed: bool, age: int) -> None:
        path = tmp_path / f"run-{run_id}.json"
        path.write_text(json.dumps({"run": {"run_id": run_id, "scoreboard": {"passed": passed}}}))
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))

    write("aaaaaaaa", True, 300)
    write("bbbbbbbb", True, 200)
    write("cccccccc", False, 100)  # newest, but it failed its checks
    (tmp_path / "run-dddddddd.json").write_text("{not json")
    controller = load.LoadController("postgresql://unused", QuietRuntime(), recordings=tmp_path)
    assert controller.latest().name == "run-bbbbbbbb.json"
    server = served(controller)
    try:
        assert (
            httpx.get(f"{server.url}/demo/recordings/latest").json()["run"]["run_id"] == "bbbbbbbb"
        )
    finally:
        server.stop()


def test_watchers_of_a_live_run_share_one_read_of_prometheus(monkeypatch):
    reads = []

    def record(prometheus, start, end, client=None):
        reads.append((start, end))
        return {"series": {}, "duration": end - start}

    monkeypatch.setattr(recording, "record", record)
    controller = load.LoadController("postgresql://unused", QuietRuntime(),
                                     prometheus_url="http://prometheus")  # fmt: skip
    assert controller.series() is None  # no run yet
    controller.run = load.Run("abcd1234", "secret", 10, 5, 50, time.time() - 30)
    first = controller.series()
    assert controller.series() is first and len(reads) == 1  # cached for SERIES_CACHE
    assert first["run"]["run_id"] == "abcd1234" and "token" not in first["run"]
    assert 29 <= first["duration"] <= 31
    controller._series = (time.monotonic() - load.SERIES_CACHE - 1, *controller._series[1:])
    controller.series()
    assert len(reads) == 2
    assert load.LoadController("postgresql://unused", QuietRuntime()).series() is None
