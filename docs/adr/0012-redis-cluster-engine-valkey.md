# ADR-0012: the Redis Cluster demo runs on Valkey, not Redis 8

- **Status:** accepted (2026-12-11; built in slice 1 of `projects/redis-cluster/`)
- **Date:** 2026-12-11
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`);
    the kit's knowledge base has no chapter on Redis engines, so the sources are primary.
  - Valkey repository, read 2026-12-11: `README.md`, the license (BSD-3-Clause,
    https://github.com/valkey-io/valkey/blob/unstable/COPYING) and `valkey.conf` (the
    `availability-zone` setting).
  - Redis repository, read 2026-12-11: `LICENSE.txt`
    (https://github.com/redis/redis/blob/unstable/LICENSE.txt) and `redis.conf`, which has
    no availability-zone setting.
  - AWS Price List API, Amazon ElastiCache, us-east-2, published 2026-12-10.
  - Checked locally: `valkey/valkey:9.1.5-alpine` started with `--availability-zone az-b`
    reports `availability_zone:az-b` in `INFO server` and in `HELLO 3`.

## Context

Phase 3 shows a Redis Cluster: 3 primaries and 3 replicas in logical AZs, failover under
load, hash tags, and the cost of a wrong replica placement. The protocol and the cluster
bus are the same in Redis and in Valkey, which its README describes as "forked from the
open source Redis project right before the transition to their new source available
licenses". Either engine shows the same thing to a recruiter. The choice
matters in three places: what the demo can show about AZs, what production would cost
(ADR for ElastiCache later in phase 3), and what a client may run without legal review.

## Options

1. **Valkey 9** (`valkey/valkey`, pinned digest).
2. **Redis 8** (`redis`, Redis Open Source).
3. **Valkey, with the tests also run against Redis 8** in CI.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Shows the AZ design | high | can each node say which AZ it is in, without our own bookkeeping |
| Production cost | high | ElastiCache prices for the same node, us-east-2 |
| License for a client | medium | what a client must check before running it |
| Recognition | medium | does the page still read as "Redis Cluster" |
| Effort | medium | extra CI time and code |

## Analysis

| Criterion | 1. Valkey | 2. Redis 8 | 3. Both |
|---|---|---|---|
| AZ design | `availability-zone` setting: "exposed in the INFO and HELLO commands for clients to use"; the demo reads each node's AZ from the node | no such setting; the AZ would live only in our compose labels | as 1 |
| Cost on ElastiCache | cache.m7g.large $0.1264/h; Serverless $0.084 per GB-hour, $0.0023 per million ECPUs | Redis OSS: $0.158/h; $0.125 per GB-hour, $0.0034 per million ECPUs; older versions also have Extended Support price lines | as 1 |
| License | BSD-3-Clause | Redis 8 and later: the user's choice of RSALv2, SSPLv1 or AGPLv3; 7.2 and earlier stay BSD | as 1 |
| Recognition | the commands, `CLUSTER *`, `MOVED`, `CROSSSLOT` and redis-py are the same; the README says Valkey is the Redis fork | the name recruiters search for | as 1 |
| Effort | one image | one image | a second compose and CI job, for a difference no demo shows |

Cost, per node and month (730 h), cache.m7g.large: Valkey $92.27, Redis OSS $115.34, so
Valkey is 20% cheaper. cache.t4g.micro: $0.0128/h against $0.016/h, also 20%.

## Decision

Option 1, Valkey 9.1.5 (`valkey/valkey:9.1.5-alpine`, digest pinned in
`projects/redis-cluster/compose.yaml`).

- Each node is started with `--availability-zone az-X`; the topology view and the
  placement check read the AZ from `INFO server`, not from Docker labels.
- The setting is information only: the cluster does not use it to place replicas, and
  neither does `valkey-cli --cluster create`. Replicas are still placed by our bootstrap
  (`CLUSTER REPLICATE`), as section 1 of `PLAN.md` draws.
- The client is redis-py (`RedisCluster`), which works with both engines; nothing in the
  code is Valkey-only except reading `availability_zone`, which is absent on Redis and
  then shows as unknown.

## Consequences

- The README and the page say "Redis Cluster, on Valkey" and explain why, in one line.
- Moving to Redis 8 means changing the image and losing the AZ field; the tests that read
  it would fail, which is the intent.
- The production ADR (ElastiCache Multi-AZ) prices Valkey first and Redis OSS as the
  alternative.
- Live resharding (slice 7) uses Valkey's atomic slot migration, `CLUSTER MIGRATESLOTS`
  (since 9.0, sent to the source). Redis has its own since 8.4, `CLUSTER MIGRATION IMPORT`
  (sent to the target; checked in the Redis docs on 2026-12-11), so this is not a reason
  for either engine, but moving to Redis 8 means changing that call in
  `src/rcluster/reshard.py`.

## Not verified

- Whether a given client's legal team accepts the Redis 8 licenses: that is the client's
  call, not ours.
