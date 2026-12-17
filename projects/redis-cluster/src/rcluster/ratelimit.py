"""A sliding-window rate limiter: per user, at most `limit` requests in any `ms` window,
for several windows at once (a short burst window and a longer one).

Each window is a sorted set of the user's recent requests, scored by time. One Lua script
drops the entries older than the window, counts what is left and, if every window has
room, records the request in all of them. Running as one script makes it atomic: two
requests at the same moment cannot both take the last place.

The time comes from the server (`TIME`), not from the callers, so clients with skewed
clocks agree. After a failover the new primary's clock is used; a small skew between
nodes only shifts the window by that much.

A script may only touch keys in one slot. The user's keys share a hash tag
(`rl:{user:42}:second`, `rl:{user:42}:minute`), so they do; different users spread over
the three primaries.

A sliding log keeps one entry per request, so memory grows with the limit; for limits in
the thousands a sliding-window counter (two fixed buckets, weighted) is the cheaper
choice. For an API's per-user limits the log is exact and small.
"""

import uuid
from dataclasses import dataclass

from redis.cluster import RedisCluster

SCRIPT = """
local now = redis.call('TIME')
now = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
for i, key in ipairs(KEYS) do
  local limit, window = tonumber(ARGV[2 * i]), tonumber(ARGV[2 * i + 1])
  redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
  if redis.call('ZCARD', key) >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    return {0, i, tonumber(oldest[2]) + window - now}
  end
end
for i, key in ipairs(KEYS) do
  redis.call('ZADD', key, now, ARGV[1])
  redis.call('PEXPIRE', key, tonumber(ARGV[2 * i + 1]))
end
return {1, 0, 0}
"""


@dataclass(frozen=True)
class Window:
    name: str
    limit: int
    ms: int


@dataclass(frozen=True)
class Decision:
    allowed: bool
    window: str | None = None  # the window that refused
    retry_after_ms: int = 0  # when its oldest request leaves the window


DEFAULT = (Window("second", 5, 1_000), Window("minute", 60, 60_000))


class RateLimiter:
    def __init__(self, rc: RedisCluster, windows: tuple[Window, ...] = DEFAULT,
                 prefix: str = "rl"):  # fmt: skip
        if not windows:
            raise ValueError("at least one window")
        self.windows, self.prefix = windows, prefix
        self._script = rc.register_script(SCRIPT)

    def keys(self, user: str) -> list[str]:
        return [f"{self.prefix}:{{user:{user}}}:{w.name}" for w in self.windows]

    def hit(self, user: str) -> Decision:
        args: list[str | int] = [uuid.uuid4().hex]
        for w in self.windows:
            args += [w.limit, w.ms]
        allowed, index, retry = self._script(keys=self.keys(user), args=args)
        if allowed:
            return Decision(True)
        return Decision(False, self.windows[index - 1].name, max(int(retry), 1))
