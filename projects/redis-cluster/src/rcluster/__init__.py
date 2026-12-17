"""Redis Cluster on Valkey: 3 primaries and 3 replicas across logical AZs."""

import os

# The compose nodes (compose.yaml). Override with RCLUSTER_NODES="ip:port,ip:port,...".
NODES = tuple(
    os.environ.get(
        "RCLUSTER_NODES",
        "10.77.0.11:6379,10.77.0.12:6379,10.77.0.13:6379,"
        "10.77.0.21:6379,10.77.0.22:6379,10.77.0.23:6379",
    ).split(",")
)
SLOTS = 16384

# The catalog database behind the cache (compose.yaml). Override with RCLUSTER_DATABASE.
DATABASE = os.environ.get(
    "RCLUSTER_DATABASE", "postgresql://rcluster:rcluster@10.77.0.5:5432/rcluster"
)
