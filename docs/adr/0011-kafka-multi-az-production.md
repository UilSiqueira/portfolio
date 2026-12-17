# ADR-0011: Kafka in production across three AZs: MSK Provisioned, rack-aware

- **Status:** proposed (2026-12-10): the production design for a client deployment. The
  portfolio itself keeps Kafka in compose on the on-demand machine (ADR-0001: no managed
  service running 24/7).
- **Date:** 2026-12-10
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Prices: the AWS Price List API files for us-east-2, read 2026-12-10:
    `AmazonMSK/current/us-east-2/index.json` (published 2026-12-07) and
    `AWSDataTransfer/current/us-east-2/index.json` (published 2026-12-10). The MSK pricing
    page (https://aws.amazon.com/msk/pricing/) for what is and is not charged.
  - MSK developer guide, read 2026-12-10: best practices
    (https://docs.aws.amazon.com/msk/latest/developerguide/bestpractices.html) and custom
    configuration properties
    (https://docs.aws.amazon.com/msk/latest/developerguide/msk-configuration-properties.html).
  - KIP-392, fetch from the closest replica
    (https://cwiki.apache.org/confluence/display/KAFKA/KIP-392%3A+Allow+consumers+to+fetch+from+closest+replica),
    released in Kafka 2.4.0 (KAFKA-8443 in the 2.4.0 release notes).
  - What the demo measured: slices 4 and 8 of `projects/payments-kafka/` (a broker killed
    mid-run, every acknowledged write kept).

## Context

The demo runs three brokers in compose, one per logical AZ (`broker.rack` az-a, az-b,
az-c), topics with 3 replicas, `min.insync.replicas=2`, producers with `acks=all`. It
showed what this buys: the az-b broker killed mid-run, the two left keep taking writes,
leaders move, no acknowledged write is lost, nobody is charged twice. It also showed
what it costs: the cluster notices a silent broker after its session timeout (about
12 s), and tooling that asks every broker must not hang on the silent one.

A client running the saga in production on AWS needs the same properties across real
AZs. The question is who runs the brokers and how the traffic between AZs is paid.

Volume assumed for the numbers: a store with peaks like the demo's (10 orders/s), the
demo's 120 partitions (20 topics: main, two retries and a DLQ per service, 6 partitions
each), well under 1 MB/s. Hours: 730 per
month. Region us-east-2.

## Options

1. **MSK Provisioned, Standard brokers**, 3 brokers in 3 AZs.
2. **MSK Serverless.**
3. **MSK Provisioned, Express brokers.**
4. **Self-managed Kafka on EC2**, 3 instances in 3 AZs, KRaft.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Survives losing one AZ with no acknowledged write lost | high | RF=3 across AZs, min ISR 2, `acks=all` possible |
| Monthly cost at this volume | high | AWS Price List, us-east-2 |
| Cross-AZ traffic cost | medium | what is billed: replication, clients to brokers |
| Operations | medium | upgrades, broker replacement, KRaft quorum, patching |
| Fit with the code | medium | the code uses plain Kafka clients; any option must keep it unchanged |

## Analysis

Prices (us-east-2, from the Price List files):

| Item | Price |
|---|---|
| Standard broker kafka.t3.small | US$ 0.0456 per broker-hour |
| Standard broker kafka.m7g.large | US$ 0.204 per broker-hour |
| Standard storage | US$ 0.10 per GB-month |
| Express broker express.m7g.large | US$ 0.408 per broker-hour, plus US$ 0.01 per GB written |
| Serverless | US$ 0.75 per cluster-hour, US$ 0.0015 per partition-hour, US$ 0.10 per GB in, US$ 0.05 per GB out |
| Data transfer between AZs (EC2) | US$ 0.01 per GB ("regional data transfer - in/out/between EC2 AZs") |

| Criterion | 1. MSK Standard | 2. MSK Serverless | 3. MSK Express | 4. Self-managed EC2 |
|---|---|---|---|---|
| One AZ lost | 3 AZs (MSK best practices: "Set up a three-AZ cluster"); RF=3, min ISR 2, `acks=all` as in the demo | managed by AWS; the replication settings are AWS's (to check against our min ISR 2 and `acks=all`) | as 1 | as the demo, our responsibility |
| Monthly cost | 3 × m7g.large ≈ US$ 447, plus storage (e.g. 3 × 100 GB ≈ US$ 30); 3 × t3.small ≈ US$ 100 for a small or test cluster | ≈ US$ 548 for the cluster-hours alone, plus ≈ US$ 131 for 120 partitions, before data | 3 × express.m7g.large ≈ US$ 894, plus data written | the instances and EBS (not priced here), plus the people running it |
| Replication between AZs | not charged: "You are not charged for data transfer used for replication between brokers or between metadata nodes and brokers" | not billed as a line of its own: the page lists only data in and out per GB, and transfer to other Regions or the internet | as 1 | billed as EC2 traffic: with RF=3, each GB produced is copied to two other AZs |
| Clients to brokers across AZs | "standard AWS data transfer charges" apply to data in and out of the cluster; follower fetching cuts the consumer side | as 1 | as 1 | as 1, and follower fetching too |
| Operations | AWS replaces brokers and runs the metadata quorum; we pick versions and size | nothing to size | fewer storage decisions | everything: KRaft quorum, upgrades, disks, monitoring |
| Fit | plain Kafka clients; `replica.selector.class` is a supported custom setting ("If you use Apache Kafka version 2.4.1 or higher, and want to allow consumers to fetch from the closest replica") | client limits differ from self-managed Kafka (to check per feature) | as 1 | as the demo |

Follower fetching (KIP-392): the broker setting `replica.selector.class` set to
`org.apache.kafka.common.replica.RackAwareReplicaSelector` and the consumer setting
`client.rack` let a consumer read from a replica in its own AZ instead of the leader.
KIP-392's motivation: consumers "are limited to fetching only from the leader, so there
is no easy way to leverage locality in order to reduce expensive cross-dc traffic". The
producer side cannot use it: writes go to the leader, wherever it is.

## Decision

For a client in production at this volume: **MSK Provisioned with Standard brokers**
(option 1), three brokers in three AZs, the demo's settings (RF=3, min ISR 2, `acks=all`,
idempotent producers), and follower fetching on (`replica.selector.class` on the cluster,
`client.rack` set from each consumer's AZ).

Why: it keeps the code unchanged; at low volume it is the cheapest managed option (a
third of Express, below Serverless's cluster-hours alone); replication between AZs is
not billed, which matters most with RF=3; and AWS takes broker replacement and the
metadata quorum, the parts the demo showed are easy to get wrong.

Self-managed (option 4) only if a client already runs Kafka well. Serverless (option 2)
when there is no one to size a cluster and its client limits fit. Express (option 3)
when throughput, not this volume, is the problem.

Revisit if: volume grows to where Express's throughput per broker pays; or a client
needs Kafka features MSK does not expose.

## Consequences

- Positive: the same guarantees the demo tests, with AWS running the brokers; the bill is
  mostly fixed (brokers) and predictable.
- Negative: about US$ 450 a month before any traffic, the reason the portfolio does not
  run it. Producers still pay cross-AZ traffic to leaders in other AZs.
- To confirm before a client proposal (not verified here):
  - whether MSK sets `broker.rack` to the AZ, or which value `client.rack` must match (the
    MSK guide's configuration list does not include `broker.rack`);
  - whether cross-AZ traffic between clients and brokers is billed on one side or both;
  - EC2 and EBS prices for option 4 at the chosen instance size.
- Follow-up: none for the portfolio.
