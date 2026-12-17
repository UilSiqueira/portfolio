# redis-cluster

A Redis Cluster of 6 nodes, 3 primaries and 3 replicas, spread over three logical
availability zones so that losing a whole zone loses no data and no slot. Design:
`PLAN.md`, section 5.

**Results**, on the page `/demos/redis/` of the portfolio site:

- A primary killed under write traffic: failover in about 8 s, and with `WAIT 1`, **0
  acknowledged writes lost**; without it, the test counts the ones that vanish.
- 1,000 slots moved between shards under load, 0 writes lost: the legacy way (`MIGRATE`,
  `ASK`, 16–18 s) and the atomic way (`CLUSTER MIGRATESLOTS`, 0.1 s).
- Cache-aside with a stampede lock: 50 readers of one cold key cost 1 database read
  instead of 50. While a primary is down, a bulkhead keeps the slow database at 4 reads
  at once at most. With the wrong replica placement, losing one zone stops the whole
  cluster; with the right one, it keeps serving.

**Status:** phase 3 built (slices 1–8 of `PLAN.md`): the cluster itself, formed with
the right or the wrong replica placement; three real uses of it (a cache in front of a
slow Postgres, a rate limiter, a leaderboard); and failures under write traffic: a primary
killed, a primary cut off by a network partition, a whole AZ lost with each placement,
with the acknowledged writes each one loses; metrics: an exporter, alert rules and a
Grafana dashboard; and the "Traffic storm": reads and writes on the cluster while a
visitor breaks it, then a scoreboard; its page, `/demos/redis/`, live or replayed; and
live resharding, the legacy way and the atomic way, under that load; and the production
design on ElastiCache ([ADR-0013](../../docs/adr/0013-redis-cluster-production-elasticache.md)).
The page on the portfolio site replays a recorded storm (ADR-0015); `make demo` runs it
live.

It runs on **Valkey 9**, the fork of Redis made before Redis changed its license: same
commands, same cluster protocol, same client (redis-py). Why Valkey and not Redis 8:
[ADR-0012](../../docs/adr/0012-redis-cluster-engine-valkey.md) (each node can be told its
AZ; BSD license; 20% cheaper on ElastiCache).

## Run it

```sh
make up      # 6 nodes, Postgres and the exporter in Docker, then form the cluster (about 16 s)
make demo    # plus the storm and its page (127.0.0.1:8081/demos/redis/), Prometheus (:9091), Grafana (:3001); about 60 s
make storm   # a 60 s storm against `make demo`, primary B killed at 15 s, then the scoreboard
             # or open http://127.0.0.1:8081/demos/redis/ and run one from the page
make check   # lint + 79 tests (45 against the running cluster) + 10 page tests; about 5 min, `make demo` first
make down    # stop the nodes and delete their data
```

`make up` prints the cluster as the nodes see it:

```
formed (right placement) in 10.8 s
  10.77.0.11:6379  az-a  primary  online  slots 0-5461
  10.77.0.12:6379  az-b  primary  online  slots 5462-10922
  10.77.0.13:6379  az-c  primary  online  slots 10923-16383
  10.77.0.21:6379  az-a  replica  online  follows 10.77.0.13:6379 (az-c)
  10.77.0.22:6379  az-b  replica  online  follows 10.77.0.11:6379 (az-a)
  10.77.0.23:6379  az-c  replica  online  follows 10.77.0.12:6379 (az-b)
```

`uv run python -m rcluster.bootstrap --reset wrong` re-forms it with each replica in its
own primary's AZ and lists the three problems; `--reset right` puts it back. Run without
arguments, the bootstrap leaves a formed cluster alone.

## Slots: how a key finds its node

The key space is cut into 16384 **hash slots**; a key's slot is `CRC16(key) mod 16384`,
and each primary owns a range of slots. Clients keep a copy of the slot map and send each
command straight to the owner.

If a command reaches a node that does not own the slot, the node answers
`MOVED <slot> <owner>` and the client refreshes its map. That happens after a failover or
a reshard; `tests/test_cluster.py` sends a key to the wrong primary on purpose to see it.
While a slot is being moved the legacy way, a key that already left gets `ASK` instead:
go to the other node this once, with `ASKING` first, and keep the map as it is (see
"Live resharding").
The client here is redis-py's `RedisCluster` with a `Retry` object (exponential backoff
with jitter, `src/rcluster/client.py`), so a slot range without a primary for a few
seconds during a failover means retries, then an error, never a wait without end.

## Hash tags: when keys must live together

A command that touches several keys (`MSET`, a Lua script, a transaction) only works if
all of them are in one slot; otherwise the node answers `CROSSSLOT`. `user:1:hits` and
`user:1:quota` land in different slots. A **hash tag** fixes that: when a key has a part
in braces, only that part is hashed, so `{user:1}:hits` and `{user:1}:quota` share a
slot. The rate limiter below relies on it. The price: everything with one tag sits on
one node, so a tag should name something small, like one user, never "all users".

## Replicas by AZ: the right and the wrong placement

```
             az-a              az-b              az-c
primary      A                 B                 C
replica      of C              of A              of B
```

Each zone holds one primary and the replica of another zone's primary. Losing az-b loses
primary B and the replica of A: the replica of B, alive in az-c, is promoted, A keeps
serving without a replica, and every slot still has an owner. The cluster needs a
majority of primaries to approve the promotion, and 2 of 3 is a majority.

The **wrong** placement puts each replica beside its primary. Losing az-b then loses B
and its only copy, and with the default `cluster-require-full-coverage yes` the whole
cluster stops answering, not just B's third of the keys.

Redis Cluster does not place replicas by zone itself, so `src/rcluster/placement.py`
plans it (pure functions, unit-tested) and `src/rcluster/bootstrap.py` applies it with
`CLUSTER ADDSLOTSRANGE` and `CLUSTER REPLICATE`. Each node is started with
`--availability-zone`, which Valkey reports in `INFO` and `HELLO`;
`src/rcluster/topology.py` reads it from the nodes, not from Docker, to check the
placement.

Two networks make a partition possible: clients reach the nodes on `clients`
(10.77.0.x, announced with `cluster-announce-client-ipv4`), while the cluster bus and
replication use `bus` (10.77.1.x, `cluster-announce-ip`). Cutting a node off `bus` splits
it from the other nodes and leaves its clients connected.

**What this demo is not:** all six containers run on one machine, so killing a "zone"
simulates losing its nodes, not a real data center. In production the zones are real
(ElastiCache Multi-AZ; its ADR closes phase 3).

## Three uses

### Cache-aside in front of a slow database (`src/rcluster/cache.py`)

The catalog lives in Postgres, and each read waits 50 ms on purpose (`pg_sleep`), like a
heavy query. The cache answers first; on a miss it reads the database and keeps the
result for a TTL. Two protections:

- **Stampede lock.** When a popular entry is missing, only the request that takes a lock
  (`SET NX PX`) reads the database; the others poll the cache for its result. 50 readers
  of one cold key, with a 200 ms query, measured here:

  | | Database reads | p50 | slowest |
  |---|---|---|---|
  | with the lock | 1 | 248 ms | 273 ms |
  | without | 50 | 537 ms | 717 ms |

  If the loader dies, its lock expires and the waiters read the database themselves. The
  lock is released by a script that deletes it only if it still holds our token.
- **TTL jitter.** Entries written together would expire together and cause the same
  stampede on many keys; each TTL gets a random 0–10% more.

Missing products are cached for 5 s too, so asking for ids that do not exist cannot
hammer the database. A write updates the database, then deletes the entry.

### Sliding-window rate limiter in Lua (`src/rcluster/ratelimit.py`)

Per user, at most 5 requests in any second and 60 in any minute. Each window is a sorted
set of the user's recent requests scored by time; one Lua script drops old entries,
counts, and records the request in every window only if all of them have room. Being one
script makes it atomic: 40 requests sent at once against a limit of 10 get exactly 10
through. The time is the server's (`TIME`), so clients' clocks do not matter. A refusal
says which window refused and how long until a place frees up.

The two windows are two keys, and a script may only touch one slot: the keys share the
user's hash tag (`rl:{user:42}:second`, `rl:{user:42}:minute`). Without the tag the client
refuses the script before sending it.

### Leaderboard (`src/rcluster/leaderboard.py`)

One sorted set: `ZINCRBY` adds points atomically (20 threads adding 1,000 points lose
none), and the top N, a player's rank and their neighbours are O(log n) reads. Equal
scores are ordered by name. One board is one key, so it sits on one primary: a board read
by everyone is a hot key, and its reads can go to the replica.

## Failures under traffic: what stops, for how long, what is lost

`src/rcluster/traffic.py` writes to all three shards (two writers per shard) and
remembers every write the cluster acknowledged; with `WAIT 1` after each write, also
which ones a replica confirmed. Afterwards it reads everything back and counts what is
gone. `src/rcluster/chaos.py` breaks the cluster (`docker kill`, or cutting a node off
the `bus` network) and puts it back (`CLUSTER FAILOVER` to the planned layout).
`tests/test_failover.py` runs each case; one measured run of each:

| Failure | What happened | Acknowledged writes lost |
|---|---|---|
| Primary B killed | B's slots failed for 8.4 s (5 s node timeout, the election, the clients' next map read), then its replica in az-c served them | 0 of 10,102 |
| Primary B cut off from the other nodes, not from clients | B kept saying OK for 7.3 s; the majority promoted its replica at 8.1 s; when the partition healed, B became a replica and dropped what it had taken | **152** of 12,608, all on B; **0** of those `WAIT` had confirmed |
| az-b lost, right placement | B's replica (az-c) took over in 7.1 s; A kept its primary. Afterwards A and B had one copy each: `WAIT 1` was confirmed only on C | 0 of 6,978 |
| az-b lost, wrong placement | shard B gone whole: after 6.5 s A and C refused too (`CLUSTERDOWN`), for 10 s, until az-b came back | 0 (the nodes returned with their AOF) |

What the numbers say:

- **Replication is asynchronous.** A partition is the worst case: the isolated primary
  cannot know it has lost, so it accepts writes until the node timeout, and nothing it
  accepted reaches the new primary. Shorter `cluster-node-timeout` shrinks the window
  and makes false failovers likelier.
- **`WAIT` does not prevent the loss; it tells you.** Every write lost in the partition
  had `WAIT 1` answer 0. A client that needs a write to survive waits for a replica and
  treats 0 as "not saved". It costs a round trip per write, and the write is still
  applied on the primary.
- **One replica per shard is not enough.** After losing an AZ, two shards run on a
  single copy until the zone returns: one more failure loses data, and `WAIT 1` cannot be
  met. The production design runs two replicas per shard, one in each of the other AZs.
- **A blink of `CLUSTERDOWN` everywhere.** For about 0.2 s between B being marked failed
  and its replica taking over, every node refuses every write, A and C included: with
  `cluster-require-full-coverage yes` a cluster with an unserved slot serves nothing.
  The wrong placement turns that blink into an outage.
- **A node that never came back (Valkey 9.1.5):** a replica that still holds keys when it
  is reset (`CLUSTER RESET HARD`; its primary's `FLUSHALL` had not reached it, its link
  not up yet after a restart) empties itself and writes the `CLUSTER RESET` to its AOF.
  At its next start the node replays it, fails, and with keys already loaded stops on an
  assertion (`kvstore.c:958`), restarts, and fails again, forever. Found when a storm test
  killed b1 after the wrong-placement test had re-formed the cluster. The bootstrap now
  rewrites every node's AOF after a reset; a test resets a replica with keys and restarts
  it. The atomic slot migration also leaves
  `CLUSTER SYNCSLOTS` in the AOF, whose replay logs an error but does no harm seen here.

Each writer keeps its own connection per node and routes by the slot map itself (on
`MOVED`, patch that slot; on a dead node or `CLUSTERDOWN`, reread the map): `WAIT` counts
only the writes on the connection that asks, and redis-py's cluster client takes any
pooled connection per command.

## The "Traffic storm": load while a visitor breaks the cluster

`src/rcluster/storm.py`, served by `app.py` (`make demo`: service `storm`, API on
127.0.0.1:8081). A run lasts up to 120 s and sends:

- **Reads** of a product catalog, as an API would serve them: the user's rate limit, then
  the cache in front of the slow Postgres. A few products get most reads (a Zipf-like
  spread), and entries live 5 s, so loads keep happening. When Redis does not answer, the
  reader goes to the database instead, and skips that shard's Redis for a second (a
  breaker): a cache outage becomes a database outage. A **bulkhead** sits in front of the
  database: at most 4 reads at once, and a read that finds it full is refused at once
  ("shed") rather than queued behind the others. The **rate limiter fails open**: without
  Redis it lets requests through, and counts them.
- **Writes** on all three shards, each acknowledged by the primary and, by default,
  confirmed by `WAIT 1` (`traffic.py`).

Whoever starts a run gets a token to kill a shard's primary, cut it off the cluster bus,
take an AZ down, heal, move 1,000 slots from B to C (see "Live resharding"), or stop the
run. The faults go through **`faults.py`**, the only
container with the Docker socket: no published port, a network shared with the storm
alone, not root, read-only, every capability dropped. It does one fault at a time, only
to this project's nodes, and puts everything back by itself after 60 s.

At the end the storm undoes the fault, waits for the cluster to settle, reads every write
back, and puts the slots and each primary where the placement plan wants them (slots
moved back, `CLUSTER FAILOVER`; both keep the data). The scoreboard **passes** only if no
confirmed write was lost (and, in a run where slots moved and nothing failed, no write at
all), the database never had more than 4 reads at once, no read failed with an error, every node is
back and the layout is as planned. It also reports what is informative rather than a
promise: acknowledged writes lost, outage per shard, hit ratio, reads by outcome, limiter
decisions. With Prometheus, the run is recorded for the page's replay mode
(`recording.py`, the same format as payments-kafka's).

Measured locally (40–45 s runs, fault at 8–12 s, 8 readers, a busy machine):

| Fault | Writes acknowledged | Lost (confirmed) | Shard refusing | Reads to the database instead / shed | Database peak |
|---|---|---|---|---|---|
| Kill primary B | 14,335 | 0 (0) | 8 s | 927 / 1,370 | 4 of 4 |
| Cut primary B off the bus | 11,686 | 180 (0) | 2.2 s | 229 / 525 | 4 of 4 |
| AZ-b down | 9,848 | 0 (0) | 9.0 s | 937 / 1,387 | 4 of 4 |

- **The partition loses writes that were never refused:** the cut-off primary took writes
  and served reads for about the node timeout, then gave the writes up when it rejoined as
  a replica. `WAIT 1` had told the writer they were not safe, every one of them.
- **Without the bulkhead** (a test runs the same storm with it wide open), all 8 readers
  are in the database at once while B is down, and the scoreboard fails on that check
  alone.
- **Without the breaker**, each read of the dead shard first waited out the client's
  timeouts (about a second): the timeouts throttled the readers by accident, the database
  barely noticed the outage, and the no-bulkhead test passed only sometimes. A first
  breaker that let every reader retry each second still stalled them (read p99 1.5 s);
  one probe per second (half-open) keeps p99 under 100 ms through the outage.
- **Hot keys:** product popularity follows Zipf (product k read in proportion to 1/k).
  Products 1 and 2 hash to shard B, so B serves about half the reads with a third of the
  slots. Equal slot ranges do not mean equal load.

## Live resharding: moving slots under the load

`src/rcluster/reshard.py`. Mid-run, the visitor moves B's top 1,000 slots (9923–10922,
which hold product 2, the second most read) to C's primary, one of two ways:

- **Legacy** (`CLUSTER SETSLOT` + `MIGRATE`, what `valkey-cli --cluster reshard` does):
  the target is set IMPORTING and the source MIGRATING, the keys move with `MIGRATE`, then
  every primary is told the new owner (`SETSLOT NODE`). In between, a write to a key that
  already left gets `ASK`. The writers (`traffic.py`) follow it: `ASKING` and the write on
  the target, in one round trip, without touching their slot map; `MOVED` once the slot is
  closed; `TRYAGAIN` (a multi-key command with only some keys moved) is handled too.
  The CLI moves slot by slot; here the range is opened, emptied and closed as one, since
  these slots hold a few keys each and one slot would move in a millisecond: no client
  would ever meet the state that a slot of millions of keys is in for seconds.
- **Atomic** (`CLUSTER MIGRATESLOTS`, Valkey 9.0+): the source sends the slots to the
  target like a replica sync, then the writes made meanwhile, pauses writes briefly, and
  the target takes over. Clients see only `MOVED`, once. Progress is polled with
  `CLUSTER GETSLOTMIGRATIONS`.

At the end of the run (and in `chaos.rebalance`, so every test leaves the cluster as
planned) stray slots go back to their planned shard, the atomic way.

Measured locally, 1,000 slots holding about 40 keys, under the storm's load:

| Way | Time | `ASK` the writers followed | `MOVED` | Writes lost |
|---|---|---|---|---|
| Legacy | 16–18 s | 14–33 | 5–8 | 0 |
| Atomic | 0.1 s | 0 | 4 | 0 |

- **The legacy move costs a disk write per command:** each `SETSLOT` saves the node's
  cluster config before answering, about 2 ms here, five or so per slot. Sent in one
  pipeline, a thousand of them held the source for seconds: reads fell from about 500/s
  to 80/s, read p99 passed 400 ms, and the exporter marked b1 down. Sent one at a time
  (as now) the node serves its clients in between; reads still dip for a few seconds near
  the end of the move.
- **A move and a failover do not mix:** while slots move the fault buttons are refused,
  and a move needs every node up. A failover in the middle of a legacy move leaves slots
  half open.
- **Found on the way:** `CLUSTER SHARDS` says `fail` for a dead node, where its docs say
  `failed`; a dead primary whose replica took over stays listed as a primary with the
  shard's slots. `topology.Node.serving` checks both, and the slot counts no longer count
  the dead node.
- **A counter that is born with a burst hides it:** `rcluster_redirects_total{kind="ask"}`
  first appeared at 11, so Prometheus's `rate()` never showed those 11. Every label of
  every storm counter is now exported at 0 from the start.

## The page: `/demos/redis/`

`make demo`, then http://127.0.0.1:8081/demos/redis/ (served by the storm). Bilingual
(`?lang=en` or `?lang=pt` in a link), and `#t=20` opens a replay at second 20.

- **Replay**, with no server: the newest recording whose scoreboard passed, or the
  repository's sample (`src/rcluster/web/redis/sample-run.json`: 1,000 slots moved from B
  to C the legacy way from 5 s, then primary B killed at 40 s). **Live**: whoever starts a
  run chooses the placement and gets the buttons (kill B's primary, cut it off the
  network, take AZ-b down, bring everything back, move the slots the legacy or the atomic
  way, stop); anyone else watches it live. One run at a time.
- **Each node's role over time:** one band per node, grouped by AZ: primary, replica,
  down, or "sees the cluster down" (hatched; a node cut off from the others, or every
  node for the moment of a failover). A failover reads at a glance: b1 turns red, c2
  turns from replica to primary; at the end both swap back.
- Reads per second by outcome (cache, database on a miss, database because Redis did not
  answer, refused at the database's cap, over the user's limit); writes accepted per
  shard; read time p50 and p99; slots each primary serves; the redirects the writers
  followed (`ASK`, `MOVED`, `TRYAGAIN`); the scoreboard; a table of every value at the
  moment shown.
- The same code draws both modes: a live run is read from Prometheus in the recording's
  format. Values reach the page through `textContent` and SVG attributes only.
- **The story** (2026-12-14; online the replay is the only public mode, ADR-0015): the
  replay is told in chapters tied to the run's events (the storm, the slot move, the
  fault, the scoreboard), each as problem, cause and solution, with the numbers read from
  the recording. There is a chapter for each fault, for the wrong placement and for each
  way of moving slots. Playing pauses at each chapter (optional), the cards it talks about
  are outlined, terms (`ASK`, `MOVED`, `WAIT`, bulkhead, node timeout...) show their
  definition, each chart has a "?", and a glossary sits at the bottom. `?chapter=3` opens
  a chapter.
- **Placement is a run option:** "wrong" re-forms the cluster with each replica in its
  primary's AZ before the load starts (about 10 s). Then "AZ-b down" stops every shard,
  not just B: a test shows A and C refusing writes although they lost no node.

## Metrics

`make demo` adds Prometheus and Grafana; their config is shared with payments-kafka in
`platform/observability/` (each demo's compose mounts only its own scrape jobs and rules).

- **Exporter:** one `redis_exporter` for all six nodes; Prometheus asks it for each node
  in turn (`/scrape?target=<node>`, every second, so a failover shows step by step). The
  node list is fixed, as in compose, rather than discovered from a node that may be the
  one that died. Each node's AZ comes from the node (`redis_instance_info{availability_zone}`).
- **A dead node drops packets instead of refusing them:** with the exporter's default
  15 s connection timeout the 1 s scrape failed before `redis_up` could read 0. It waits
  500 ms now, and the node-down alert also fires on a failed scrape (`up == 0`).
- **Alerts** (`rules/redis.yml`, each with the action to take; unit-tested with
  `promtool`): node down, cluster down (a slot without a primary), a primary without a
  replica (one copy left), a replica's link down, memory near `maxmemory`.
- **Dashboard "Redis Cluster":** cluster state, slots served, nodes answering, primaries
  without a replica; each node's role and AZ as it reports them; role, replicas and
  replica links over time as bands per node (a failover reads at a glance); commands/s,
  memory against `maxmemory`, keys, and how many bytes each replica is behind.
- Each node has `maxmemory 128mb` with `volatile-lru`: on the shared demo machine memory
  is bounded, and when full only keys with a TTL are evicted.

The tests check the config against reality: every `redis_*` metric the dashboard and the
rules use must be in the exporter's output, every panel must return data from the running
Prometheus, and killing a replica must raise the node-down and one-copy alerts and turn
the "primaries without a replica" stat to 1. The storm's own metrics (`rcluster_*`:
reads by outcome and their latency, database reads at once, writes per shard, limiter
decisions, redirects, slots per primary) are scraped too (job `redis-storm`); every query a recording makes must parse
and name exported metrics.

## In production: ElastiCache for Valkey

[ADR-0013](../../docs/adr/0013-redis-cluster-production-elasticache.md) has the options,
prices (us-east-2) and sources. In short, for a client:

- **ElastiCache for Valkey, cluster mode enabled, Multi-AZ**, a primary and **two
  replicas per shard**, one node per AZ. Two, because this demo shows one is not enough:
  after an AZ is lost, a shard with one replica runs on a single copy, and `WAIT 1` can
  no longer be met. AWS spreads replicas across AZs, puts a replacement in the AZ the
  failed node was in, and fails over in seconds.
- **Durability** (Valkey 9.0+), which plain replication lacks. The demo's partition is a
  split brain: the cut-off primary keeps saying OK on its side while the other side
  promotes its replica, and when they meet again the cut-off side's writes are dropped.
  With durability the writes go to a Multi-AZ transactional log: **async** (no extra
  cost) loses at most 10 s even if a whole shard is lost; **sync** (+18% per node) answers
  only once the write is in two AZs, "designed for zero data loss", with writes in
  single-digit milliseconds instead of microseconds. Sync for data kept nowhere else.
- One shard to start: shards are for memory and write throughput (up to 100 MBps
  written per primary with durability), added online through the API, which replaces
  this demo's `CLUSTER MIGRATESLOTS`.
- About US$ 277 a month for one durable shard of 3 × cache.m7g.large (US$ 327 with sync
  writes), the reason the portfolio runs the same design in containers instead. A pure
  cache could use **Serverless** (from about US$ 12 a month at this volume, no
  durability); Redis as the primary database, **MemoryDB**.
- Not verified yet: which `CLUSTER` commands and whether `WAIT` are allowed on
  ElastiCache; this code needs only `RedisCluster`.

## Layout

| Path | What it does |
|---|---|
| `compose.yaml` | 6 Valkey nodes (pinned digest) on fixed addresses, AOF on, node timeout 5 s |
| `src/rcluster/placement.py` | which node is a primary, its slots, which primary each replica follows |
| `src/rcluster/bootstrap.py` | forms (or re-forms) the cluster and waits until every node is online |
| `src/rcluster/topology.py` | reads roles, slots, health and AZ from the nodes; lists what is wrong |
| `src/rcluster/client.py` | the `RedisCluster` client every part uses |
| `src/rcluster/catalog.py` | the slow Postgres catalog, with a count of its reads |
| `src/rcluster/cache.py`, `ratelimit.py`, `leaderboard.py` | the three uses |
| `src/rcluster/traffic.py` | write traffic that counts acknowledged, confirmed and lost writes |
| `src/rcluster/chaos.py` | kill, isolate, take an AZ down; restore the planned layout |
| `src/rcluster/reshard.py` | move slots with their keys, legacy or atomic; move stray slots back |
| `src/rcluster/storm.py`, `app.py`, `stormcli.py` | the storm, its API, `make storm` |
| `src/rcluster/faults.py` | the fault service: the only container with the Docker socket |
| `src/rcluster/metrics.py`, `recording.py` | the storm's metrics; a run recorded for replay |
| `src/rcluster/web/redis/` | the demo page (`model.js`: pure functions; `demo.js`: drawing) and its sample run |
| `Dockerfile` | the image of the storm and of the fault service |
| `tests/` | unit tests (no Docker) and cluster tests (`-m cluster`) |
