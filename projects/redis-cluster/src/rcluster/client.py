"""The cluster client every part of the demo uses (redis-py's `RedisCluster`).

It learns the slot map from any node, sends each key to the primary that owns its slot,
and on `MOVED` (the slot moved: a failover, a reshard) refreshes the map and retries. A
failover leaves a slot range with no primary for a few seconds (`cluster-node-timeout`
plus the election): the retries back off with jitter meanwhile, and give up after
`retries`, so a caller sees an error instead of waiting forever.
"""

from redis.backoff import ExponentialWithJitterBackoff
from redis.cluster import ClusterNode, RedisCluster
from redis.retry import Retry

from rcluster import NODES


def cluster(addrs: tuple[str, ...] | list[str] = NODES, retries: int = 6,
            timeout: float = 1.0) -> RedisCluster:  # fmt: skip
    nodes = [ClusterNode(host, int(port)) for host, port in (a.rsplit(":", 1) for a in addrs)]
    return RedisCluster(
        startup_nodes=nodes,
        decode_responses=True,
        socket_timeout=timeout,
        socket_connect_timeout=timeout,
        retry=Retry(ExponentialWithJitterBackoff(base=0.05, cap=1.0), retries),
    )
