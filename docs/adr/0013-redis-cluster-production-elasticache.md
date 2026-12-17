# ADR-0013: Redis Cluster in production: ElastiCache for Valkey, Multi-AZ, with durability

- **Status:** proposed (2026-12-11): the production design for a client deployment. The
  portfolio itself keeps the cluster in compose on the on-demand machine (ADR-0001: no
  managed service running 24/7).
- **Date:** 2026-12-11
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Prices: the AWS Price List API files for us-east-2, read 2026-12-11:
    `AmazonElastiCache/current/us-east-2/index.json` (published 2026-12-10) and
    `AmazonMemoryDB/current/us-east-2/index.json` (published 2026-09-11). The ElastiCache
    pricing page (https://aws.amazon.com/elasticache/pricing/) for what is billed and how.
  - ElastiCache developer guide, read 2026-12-11: durability
    (https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/durability.html), its
    limitations (`Durability.Limitations.html`), getting started
    (`Durability.GettingStarted.html`) and failure scenarios
    (`Durability.FailureScenarios.html`); Multi-AZ (`AutoFailover.html`); scaling cluster
    mode enabled (`scaling-redis-cluster-mode-enabled.html`).
  - MemoryDB developer guide, overview
    (https://docs.aws.amazon.com/memorydb/latest/devguide/what-is-memorydb.html).
  - What the demo measured: slices 3, 5 and 7 of `projects/redis-cluster/` (README,
    "Failures under traffic", "The Traffic storm", "Live resharding").
  - ADR-0012 (Valkey, not Redis 8).

## Context

The demo runs 6 Valkey nodes in compose, 3 shards of a primary and one replica, each
replica in another logical AZ than its primary. What it measured:

- A killed primary: its shard refuses writes for about 8 s (node timeout, then the
  election); no write confirmed by `WAIT 1` is lost.
- A primary cut off by a partition: it keeps acknowledging writes for about the node
  timeout, then drops them when it rejoins as a replica (180 acknowledged writes in one
  run). Replication is asynchronous; `WAIT 1` tells the writer the write is not safe yet,
  it does not prevent the loss.
- An AZ lost with the right placement: every shard keeps serving. With the wrong
  placement (a replica in its primary's AZ) a whole shard goes, and with full coverage
  required, every shard stops.
- After an AZ is lost, two shards run on one copy until it returns.
- Moving slots under load loses nothing either way; the legacy way sends clients `ASK`
  for seconds, the atomic way (Valkey 9) switches in about 0.1 s.
- Running it ourselves also met a Valkey 9.1.5 bug: a replica reset with keys writes the
  reset to its AOF and then crashes at every start (README, "Failures under traffic").

The workloads it runs: a cache in front of a slow database, a rate limiter, a
leaderboard. Their tolerance to loss differs: the cache and the limiter can be rebuilt
or can forget a few seconds; a leaderboard or anything kept only in Redis cannot.

Volume assumed for the numbers: a store like the demo's, about 1,000 commands per second
at peak, values around 1 KB, a few GB of data. Hours: 730 per month. Region us-east-2.

## Options

1. **ElastiCache for Valkey, node-based, cluster mode enabled, Multi-AZ, no durability**:
   a primary and two replicas per shard, one node per AZ.
2. **Option 1 with durability** (Valkey 9.0+): `--durability async` or `sync`, writes
   kept in a Multi-AZ transactional log.
3. **ElastiCache Serverless for Valkey.**
4. **MemoryDB for Valkey.**
5. **Self-managed Valkey on EC2**, as the demo, across three AZs.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Acknowledged writes kept through a failover and an AZ loss | high | what the docs say each option loses |
| Monthly cost at this volume | high | AWS Price List, us-east-2 |
| Control of the topology (shards, AZ of each node) | medium | can the AZ of each node be chosen; resharding |
| Operations | medium | failover, node replacement, upgrades, the bug above |
| Fit with the code | medium | plain redis-py `RedisCluster`; the demo's own `CLUSTER` commands |

## Analysis

Prices (us-east-2, Price List; monthly = 730 h):

| Item | Price | Per month |
|---|---|---|
| ElastiCache Valkey cache.m7g.large | US$ 0.1264 per node-hour | US$ 92.27 per node |
| ElastiCache Valkey cache.r7g.large | US$ 0.1752 per node-hour | US$ 127.90 per node |
| ElastiCache Valkey cache.t4g.medium | US$ 0.052 per node-hour | US$ 37.96 per node |
| Sync durability, cache.m7g.large | US$ 0.0228 per node-hour ("SyncDurability-NodeUsage") | US$ 16.64 per node |
| Sync durability, cache.r7g.large | US$ 0.0315 per node-hour | US$ 23.00 per node |
| ElastiCache Serverless for Valkey | US$ 0.084 per GB-hour; US$ 0.0023 per million ECPUs | from US$ 6.13 (100 MB minimum) |
| MemoryDB Valkey db.r7g.large | US$ 0.2163 per node-hour | US$ 157.90 per node |
| MemoryDB Valkey db.t4g.small | US$ 0.0336 per node-hour | US$ 24.53 per node |
| MemoryDB Valkey data written | US$ 0 up to 10 TB a month, then US$ 0.04 per GB | |

The pricing page: async durability has "no additional cost"; sync is "18% on top of the
standard node-hour price", which matches the Price List (0.0228 / 0.1264).

| Criterion | 1. ElastiCache, no durability | 2. ElastiCache, durability | 3. Serverless | 4. MemoryDB | 5. Self-managed EC2 |
|---|---|---|---|---|---|
| Writes kept | "replication is asynchronous ... a small amount of data might be lost due to replication lag": the demo's partition loss | sync: "designed for zero data loss", including when a whole shard fails; async: "up to 10 seconds of uncommitted data can be lost", and the primary refuses writes when it cannot reach the log for over 10 s | no durability ("not supported with ElastiCache Serverless") | "stores data durably across multiple Availability Zones ... using a Multi-AZ transactional log" | as option 1, our responsibility |
| Write latency | microseconds | sync: "from microseconds to single-digit milliseconds"; async: microseconds | (not read) | "single-digit millisecond write latency" | as option 1 |
| Cost, 1 shard × 3 nodes | 3 × m7g.large ≈ US$ 277; 3 × t4g.medium ≈ US$ 114 | async ≈ US$ 277; sync ≈ US$ 327 (m7g.large; t4g not supported) | ≈ US$ 6 storage + ≈ US$ 6 ECPUs (assumption: one ECPU per small command) | 3 × db.t4g.small ≈ US$ 74; 3 × db.r7g.large ≈ US$ 474 | instances, EBS and people (not priced) |
| Cost, 3 shards × 3 nodes | ≈ US$ 830 | async ≈ US$ 830; sync ≈ US$ 980 | as above, by use | ≈ US$ 221 (t4g.small) to ≈ US$ 1,421 (r7g.large) | as above |
| Topology | Multi-AZ "distributes your replicas across different Availability Zones"; preferred AZs per node when adding shards; a replacement replica goes "in the Availability Zone that the failed primary node was in" | as 1; requires cluster mode enabled, Multi-AZ, a replica per shard, R/M/C node families, encryption at rest | none to choose | shards and replicas as in a cluster (AZs per node: not read) | everything, as the demo |
| Failover | automatic, "usually takes just a few seconds until you can write"; on cluster mode enabled it "cannot be disabled" | as 1 | managed | managed | ours, as the demo: about 8 s |
| Resharding | online, through the API (`ModifyReplicationGroupShardConfiguration`): "continues serving incoming requests", with "some degradation in performance" | as 1; up to 100 MBps written per primary | none to do | managed (not read) | `CLUSTER MIGRATESLOTS`, as the demo |
| Fit | redis-py `RedisCluster` unchanged; the demo's `CLUSTER FAILOVER`, `CLUSTER MIGRATESLOTS`, `CLUSTER RESET` are replaced by API calls (restricted commands: not verified) | as 1 | as 1 | as 1 | as the demo |

Cross-AZ traffic: "no data transfer charge for traffic in or out of the ElastiCache node
itself"; the application pays "standard AWS data transfer rates of $0.01 per GB". At the
assumed volume (1,000 commands of 1 KB a second, 2,628 GB a month), with clients in three
AZs and about two thirds of commands going to a node in another AZ, about US$ 18 a month.

## Decision

For a client in production: **ElastiCache for Valkey, node-based, cluster mode enabled,
Multi-AZ, with durability** (option 2):

- One shard to start, a primary and **two** replicas, one node per AZ (preferred AZs set
  explicitly, as the demo's placement plan). Two replicas because the demo showed one is
  not enough: after an AZ is lost a shard with one replica runs on a single copy. More
  shards when memory or the 100 MBps write limit per primary asks for it, added online.
- **Async durability** by default: no extra cost, microsecond writes, and a shard that
  loses every node recovers from the log with at most 10 s lost, where option 1 has no
  copy left to recover from. **Sync durability** (+18%) for a cluster that holds data kept nowhere else (the
  leaderboard, sessions, counters that bill): it removes exactly the loss the demo's
  partition test measures, at single-digit millisecond writes.
- cache.m7g.large to start (durability does not run on t4g): about US$ 277 a month async,
  US$ 327 sync, plus cross-AZ traffic.

Why: it keeps the code and the design the demo tests (shards, replicas across AZs, a
client that follows `MOVED`), AWS runs failover, node replacement and upgrades (the demo
showed how a self-managed node can fail in ways nobody planned), and durability closes
the gap the demo exposes in plain Redis replication, for free in async mode.

When another option fits better:
- **Serverless** (option 3) for a pure cache with no topology to manage and low or
  spiky traffic: from about US$ 12 a month at this volume; no durability.
- **MemoryDB** (option 4) when Redis is the primary database, not a cache: durable by
  design, and at small sizes cheaper than durable ElastiCache (3 × db.t4g.small about
  US$ 74).
- **Self-managed** (option 5) only for a team already running Valkey well.

Revisit if: write throughput nears 100 MBps per primary; data must not leave a client's
own Region or account in ways ElastiCache does not allow; prices change.

## Consequences

- Positive: the failure modes the demo shows (a killed primary, a lost AZ, a partition)
  are handled by AWS, and with sync durability no acknowledged write is lost.
- Negative: about US$ 277 a month before traffic for one durable shard, the reason the
  portfolio does not run it; sync writes are slower; the AZ setting each demo node
  reports, and the commands the demo sends to the cluster, become API calls.
- To confirm before a client proposal (not verified here):
  - which `CLUSTER` subcommands, `WAIT` and `CONFIG` are restricted on ElastiCache (the
    restricted-commands page did not load);
  - what an ECPU covers for the commands the client sends (Serverless cost);
  - memory per node type, to size shards;
  - whether MemoryDB lets each node's AZ be chosen, and its failover times;
  - whether `cluster-require-full-coverage` can be changed (the demo showed that with it
    on, one shard without a primary stops all).
- Follow-up: none for the portfolio.
