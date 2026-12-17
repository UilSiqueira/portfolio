# ADR-0009: payments outbox: a polling relay, not CDC (Debezium)

- **Status:** accepted (2026-12-10; built in slice 2 of `projects/payments-kafka/`)
- **Date:** 2026-12-10
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`);
    the kit's knowledge base has no chapter on the outbox, so the sources are primary.
  - microservices.io, read 2026-12-10: Transactional outbox
    (https://microservices.io/patterns/data/transactional-outbox.html), Polling publisher
    (https://microservices.io/patterns/data/polling-publisher.html), Transaction log
    tailing (https://microservices.io/patterns/data/transaction-log-tailing.html).
  - Debezium 3.7 docs, read 2026-12-10: the PostgreSQL connector
    (https://debezium.io/documentation/reference/stable/connectors/postgresql.html), the
    Outbox Event Router
    (https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)
    and Debezium Server
    (https://debezium.io/documentation/reference/stable/operations/debezium-server.html).

## Context

Every state change of an order and the commands it causes are written in one Postgres
transaction: the saga row and rows in `outbox`. Something must then move the outbox to
Kafka. The transactional outbox page states the guarantee this gives: "Messages are
guaranteed to be sent if and only if the database transaction commits". Its relay "might
publish a message more than once", so consumers must be idempotent (they are: an inbox
table per consumer).

There are two ways to move the rows:
- **Polling publisher:** "Publish messages by polling the database's outbox table." Its
  page lists the drawbacks "Tricky to publish events in order" and "Not all NoSQL
  databases support this pattern".
- **Transaction log tailing:** "Tail the database transaction log", for Postgres the WAL.
  Its page lists "Relatively obscure although becoming increasing common", "Requires
  database specific solutions" and "Tricky to avoid duplicate publishing".

Constraints: the demo runs on one small on-demand machine (t4g.large in the plan) with
three brokers, Postgres, the app, Prometheus and Grafana; budget US$ 7–9 per month for the
whole portfolio; and the relay must never lose a message, even with a broker down.

## Options

1. **Polling relay** in the app: `select … where published_at is null order by id limit
   500 for update skip locked`, publish the batch with `acks=all` and an idempotent
   producer, mark it sent only once every message is acknowledged; 50 ms between empty
   polls; a partial index on unpublished rows.
2. **Debezium (CDC) with the Outbox Event Router**, on Kafka Connect or Debezium Server.
   Postgres needs `wal_level=logical`, a replication slot and a publication; the router
   sends each outbox row to a topic by `aggregatetype`, keyed by `aggregateid`.
3. **Polling with LISTEN/NOTIFY** to wake the relay on commit instead of every 50 ms.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| No loss, duplicates handled | high | chaos tests: a broker down mid-run, a lost acknowledgment |
| Ordering where it matters | high | per order, the order commands are sent in |
| Footprint and cost | high | extra processes and memory on the demo machine |
| Latency | medium | commit to publish |
| Operations | medium | what can fill a disk or stall silently |

## Analysis

| Criterion | 1. Polling relay | 2. Debezium | 3. Polling + NOTIFY |
|---|---|---|---|
| No loss | the batch's transaction commits only after `acks=all`; a failure rolls it back and the batch goes again (chaos tests, slice 4; AZ-b down mid-run, slice 8) | the slot keeps the WAL until it is read: "Replication slots are guaranteed to retain all WAL entries that are required for Debezium even during Debezium outages" | as 1 |
| Duplicates | possible after a failed batch; the consumers' inbox drops them | possible after a connector restart; same inbox | as 1 |
| Ordering | rows by `id`; per order only one command is in flight at a time (ADR-0008), so cross-order order does not matter | WAL order, partitioned by `aggregateid` | as 1 |
| Footprint | none: a thread in the app | a JVM process (Kafka Connect or Debezium Server) on a machine already running three brokers | as 1 |
| Latency | up to 50 ms when idle, plus the batch | close to the commit | close to the commit |
| Operations | backlog visible: `payments_outbox_pending` and `payments_outbox_oldest_seconds` with an alert | the docs warn to "closely monitor replication slots" to avoid excess disk use: a stopped connector makes Postgres keep WAL | as 1, plus a listener connection |
| Idle cost | about 20 empty queries a second, on a partial index | none | none |

## Decision

The polling relay (option 1). It needs no extra process, its guarantee is a database
transaction we can test, and the saga's one-command-in-flight design removes polling's
known weakness (ordering). The backlog and its age are metrics with an alert.

Revisit if: commit-to-publish latency matters (option 3 first: it is a small change);
the outbox must also feed other systems (search, analytics), where CDC's one stream for
many consumers pays; or the polling load shows up in Postgres at production volume.

## Consequences

- Positive: one process less; "published only after every broker acknowledged" is code
  we test; the relay survives a lost broker (tested).
- Negative: up to 50 ms added latency when idle, and a steady trickle of empty queries.
  Several relays at once could interleave orders across batches; this is safe only
  because each order has one command in flight, and it must stay that way.
- Follow-up: the README explains the choice; Debezium stays documented as the evolution.
