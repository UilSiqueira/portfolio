"""Cache-aside in front of a slow database, with the two protections a busy cache needs.

1. **Stampede lock.** When a popular entry expires, every request misses at once and all
   of them would run the same heavy query. Here only the request that takes the lock
   (`SET lock NX PX`) loads from the database; the others poll the cache until the value
   appears. If the loader dies, its lock expires and the waiters go to the database
   themselves rather than fail.
2. **TTL jitter.** Entries written together (a warm-up, a deploy) would expire together
   and cause the stampede above on many keys. Each TTL is stretched by a random 0-10%.

Missing products are cached too, briefly (negative caching), so a request for an id that
does not exist cannot hammer the database.

A write updates the database, then deletes the entry; the next read loads the new value.
A load that read the old row just before the update can still write it back after the
delete: the TTL bounds how long that stale value lives.

The value and its lock share a hash tag (`{product:42}`), so they sit on one node: losing
that node loses both, never just the lock.
"""

import json
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from redis.cluster import RedisCluster

# Delete the lock only if it is still ours: after a slow load our lock may have expired
# and another request may hold the next one.
RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


@dataclass
class Stats:
    hits: int = 0  # answered from the cache
    misses: int = 0  # not in the cache when asked
    loads: int = 0  # database reads made by this cache
    waited: int = 0  # misses answered by another request's load
    fallbacks: int = 0  # waited the whole lock time, then read the database anyway
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, name: str) -> None:
        with self._lock:
            setattr(self, name, getattr(self, name) + 1)


class Cache:
    def __init__(self, rc: RedisCluster, load: Callable[[int], dict | None], *,
                 prefix: str = "product", ttl: float = 60.0, jitter: float = 0.1,
                 negative_ttl: float = 5.0, lock: bool = True, lock_ttl: float = 2.0,
                 poll: float = 0.02):  # fmt: skip
        self.rc, self.load, self.prefix = rc, load, prefix
        self.ttl, self.jitter, self.negative_ttl = ttl, jitter, negative_ttl
        self.lock, self.lock_ttl, self.poll = lock, lock_ttl, poll
        self.stats = Stats()
        self._release = rc.register_script(RELEASE)

    def key(self, item: int) -> str:
        return f"cache:{{{self.prefix}:{item}}}"

    def lock_key(self, item: int) -> str:
        return f"lock:{{{self.prefix}:{item}}}"

    def get(self, item: int) -> dict | None:
        cached = self.rc.get(self.key(item))
        if cached is not None:
            self.stats.add("hits")
            return json.loads(cached)
        self.stats.add("misses")
        if not self.lock:
            return self._fill(item)
        token = uuid.uuid4().hex
        if self.rc.set(self.lock_key(item), token, nx=True, px=int(self.lock_ttl * 1000)):
            try:
                return self._fill(item)
            finally:
                self._release(keys=[self.lock_key(item)], args=[token])
        deadline = time.monotonic() + self.lock_ttl
        while time.monotonic() < deadline:
            time.sleep(self.poll * random.uniform(0.5, 1.5))
            cached = self.rc.get(self.key(item))
            if cached is not None:
                self.stats.add("waited")
                return json.loads(cached)
        self.stats.add("fallbacks")
        return self._fill(item)

    def invalidate(self, item: int) -> None:
        self.rc.delete(self.key(item))

    def ttl_ms(self, value: dict | None) -> int:
        base = self.ttl if value is not None else self.negative_ttl
        return int(base * 1000 * random.uniform(1.0, 1.0 + self.jitter))

    def _fill(self, item: int) -> dict | None:
        value = self.load(item)
        self.stats.add("loads")
        self.rc.set(self.key(item), json.dumps(value), px=self.ttl_ms(value))
        return value
