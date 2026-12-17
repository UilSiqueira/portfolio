"""Cache-aside in front of Postgres: what reaches the database, and when."""

import threading

import pytest

from rcluster.cache import Cache

pytestmark = pytest.mark.cluster


def stampede(cache: Cache, item: int, requests: int) -> list:
    """`requests` readers of one cold key, released at the same instant."""
    start, results = threading.Barrier(requests), [None] * requests

    def read(n):
        start.wait()
        results[n] = cache.get(item)

    threads = [threading.Thread(target=read, args=(n,)) for n in range(requests)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results


def test_a_miss_loads_once_then_the_cache_answers(rc, catalog):
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product")
    first, second = cache.get(7), cache.get(7)
    assert first == second == {"id": 7, "name": "product 7", "price_cents": 1007}
    assert catalog.reads == 1
    assert (cache.stats.misses, cache.stats.hits) == (1, 1)


def test_fifty_readers_of_a_cold_key_cause_one_database_read(rc, catalog):
    catalog.delay = 0.2  # a heavy query: everyone arrives while it runs
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product")
    results = stampede(cache, 42, 50)
    assert all(r == {"id": 42, "name": "product 42", "price_cents": 1042} for r in results)
    assert catalog.reads == 1
    assert cache.stats.waited == 49 and cache.stats.fallbacks == 0


def test_without_the_lock_the_same_fifty_readers_hit_the_database(rc, catalog):
    """The stampede the lock prevents."""
    catalog.delay = 0.2
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product", lock=False)
    stampede(cache, 43, 50)
    assert catalog.reads >= 40, catalog.reads


def test_if_the_loader_dies_the_waiters_read_the_database_themselves(rc, catalog):
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product", lock_ttl=0.3)
    rc.set(cache.lock_key(8), "a loader that crashed", px=300)  # it never fills the cache
    assert cache.get(8)["id"] == 8
    assert cache.stats.fallbacks == 1 and catalog.reads == 1


def test_the_lock_is_released_only_by_its_owner(rc, catalog):
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product")
    rc.set(cache.lock_key(9), "next owner", px=5000)  # ours expired; someone took the next
    assert cache._release(keys=[cache.lock_key(9)], args=["our old token"]) == 0
    assert rc.get(cache.lock_key(9)) == "next owner"


def test_ttls_are_spread_so_a_warm_up_does_not_expire_at_once(rc):
    cache = Cache(rc, lambda n: {"id": n}, prefix=f"{rc.prefix}product", ttl=100)
    for n in range(200):
        cache.get(n)
    ttls = [rc.pttl(cache.key(n)) for n in range(200)]
    assert all(99_000 < t <= 110_000 for t in ttls), (min(ttls), max(ttls))
    assert max(ttls) - min(ttls) > 5_000  # about 10 s apart, not all in the same second


def test_a_missing_product_is_cached_briefly(rc, catalog):
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product")
    assert cache.get(999_999) is None and cache.get(999_999) is None
    assert catalog.reads == 1
    assert 0 < rc.pttl(cache.key(999_999)) <= 5_500


def test_a_write_shows_after_the_entry_is_deleted(rc, catalog):
    cache = Cache(rc, catalog.get, prefix=f"{rc.prefix}product")
    assert cache.get(5)["price_cents"] == 1005
    try:
        catalog.set_price(5, 2000)
        assert cache.get(5)["price_cents"] == 1005  # stale until invalidated or expired
        cache.invalidate(5)
        assert cache.get(5)["price_cents"] == 2000
    finally:
        catalog.set_price(5, 1005)


def test_a_value_and_its_lock_share_a_slot(rc):
    cache = Cache(rc, lambda n: None, prefix=f"{rc.prefix}product")
    assert rc.keyslot(cache.key(1)) == rc.keyslot(cache.lock_key(1))
    assert rc.keyslot(cache.key(1)) != rc.keyslot(cache.key(2))  # products still spread
