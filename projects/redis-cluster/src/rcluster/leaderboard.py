"""A leaderboard in one sorted set: `ZINCRBY` adds points atomically, and the top N, a
player's rank and the players around them are O(log n) reads.

Equal scores are ordered by the player's name (the sorted set's rule), from Z to A in a
descending board. When ties must go to whoever got there first, fold the time into the
score instead.

One board is one key, so it lives on one primary, and a board that everyone reads is a
hot key on that node. Reads can go to its replica (`READONLY`), or the board can be
split by region and merged when shown.
"""

from redis.cluster import RedisCluster


class Leaderboard:
    def __init__(self, rc: RedisCluster, name: str):
        self.rc, self.key = rc, f"lb:{{{name}}}"

    def add(self, player: str, points: float) -> float:
        return self.rc.zincrby(self.key, points, player)

    def top(self, n: int = 10) -> list[tuple[str, float]]:
        return self.rc.zrevrange(self.key, 0, n - 1, withscores=True)

    def rank(self, player: str) -> int | None:
        """1 for the leader; None for a player not on the board."""
        rank = self.rc.zrevrank(self.key, player)
        return None if rank is None else rank + 1

    def around(self, player: str, n: int = 2) -> list[tuple[int, str, float]]:
        """The player and up to n players above and below, with their ranks."""
        rank = self.rc.zrevrank(self.key, player)
        if rank is None:
            return []
        first = max(rank - n, 0)
        rows = self.rc.zrevrange(self.key, first, rank + n, withscores=True)
        return [(first + i + 1, name, score) for i, (name, score) in enumerate(rows)]
