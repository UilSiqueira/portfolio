"""The sliding-window rate limiter, against the cluster."""

import threading
import time

import pytest
from redis.exceptions import RedisClusterException

from rcluster.ratelimit import SCRIPT, RateLimiter, Window

pytestmark = pytest.mark.cluster


def limiter(rc, *windows: Window) -> RateLimiter:
    return RateLimiter(rc, windows, prefix=f"{rc.prefix}rl")


def test_the_request_over_the_limit_is_refused_with_a_wait(rc):
    rl = limiter(rc, Window("second", 3, 1_000))
    assert [rl.hit("ana").allowed for _ in range(4)] == [True, True, True, False]
    refused = rl.hit("ana")
    assert refused.window == "second" and 0 < refused.retry_after_ms <= 1_000
    assert rl.hit("bia").allowed  # each user has their own limit


def test_forty_requests_at_once_get_exactly_the_limit(rc):
    """The check and the record are one script, so no two requests take the same place."""
    rl = limiter(rc, Window("minute", 10, 60_000))
    start, allowed = threading.Barrier(40), []

    def hit():
        start.wait()
        allowed.append(rl.hit("ana").allowed)

    threads = [threading.Thread(target=hit) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert allowed.count(True) == 10 and len(allowed) == 40


def test_the_window_slides(rc):
    rl = limiter(rc, Window("burst", 2, 300))
    assert rl.hit("ana").allowed and rl.hit("ana").allowed
    refused = rl.hit("ana")
    assert not refused.allowed
    time.sleep(refused.retry_after_ms / 1000 + 0.05)
    assert rl.hit("ana").allowed  # the oldest request left the window


def test_the_shorter_window_refuses_first_then_the_longer_one(rc):
    rl = limiter(rc, Window("second", 3, 1_000), Window("minute", 5, 60_000))
    assert all(rl.hit("ana").allowed for _ in range(3))
    assert rl.hit("ana").window == "second"
    time.sleep(1.05)
    assert rl.hit("ana").allowed and rl.hit("ana").allowed
    refused = rl.hit("ana")
    assert refused.window == "minute" and refused.retry_after_ms > 50_000


def test_refused_requests_are_not_counted(rc):
    rl = limiter(rc, Window("minute", 3, 60_000))
    for _ in range(10):
        rl.hit("ana")
    key = rl.keys("ana")[0]
    assert rc.zcard(key) == 3 and 0 < rc.pttl(key) <= 60_000


def test_a_users_keys_share_a_slot_and_users_spread_over_the_primaries(rc):
    rl = limiter(rc, Window("second", 5, 1_000), Window("minute", 60, 60_000))
    for user in range(30):
        first, second = rl.keys(str(user))
        assert rc.keyslot(first) == rc.keyslot(second)
    owners = {rc.get_node_from_key(rl.keys(str(user))[0]).name for user in range(30)}
    assert len(owners) == 3


def test_without_the_hash_tag_the_script_is_refused(rc):
    """Keys in two slots cannot go to one script: the client refuses before sending."""
    script = rc.register_script(SCRIPT)
    keys = [f"{rc.prefix}rl:user:1:second", f"{rc.prefix}rl:user:1:minute"]
    assert rc.keyslot(keys[0]) != rc.keyslot(keys[1])
    with pytest.raises(RedisClusterException, match="same key slot"):
        script(keys=keys, args=["id", 5, 1_000, 60, 60_000])
