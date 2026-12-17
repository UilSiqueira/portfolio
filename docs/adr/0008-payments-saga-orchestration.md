# ADR-0008: payments saga: one orchestrator, not choreography

- **Status:** accepted (2026-12-10; built in slices 1–2 of `projects/payments-kafka/`)
- **Date:** 2026-12-10
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
    The kit's knowledge base covers AI systems, not sagas, so the sources here are
    primary: Chris Richardson, *Microservices Patterns* (Manning, 2018), chapter 4, and
    the Saga pattern page, https://microservices.io/patterns/data/saga.html (read
    2026-12-10).

## Context

An order crosses six steps owned by different services: reserve stock, authorize the
payment, capture it, issue the NF-e, create the shipping label, notify the customer.
There is no distributed transaction (Stripe, SEFAZ and the carrier are outside our
database), so the chain is a saga: a sequence of local transactions, with compensations
for the steps that can be undone.

The saga pattern page names the two ways to coordinate one: "Choreography - each local
transaction publishes domain events that trigger local transactions in other services",
and "Orchestration - an orchestrator (object) tells the participants what local
transactions to execute". It lists the pattern's drawbacks ("Lack of automatic
rollback", "Lack of isolation"), not a ranking of the two.

What this saga needs:
- Steps of three kinds (compensable, pivot, retriable): a failure means different things
  before and after the capture (ADR-0010).
- An order that matters: stock before payment (never charge for what is not in stock),
  NF-e before the label (goods only ship with an invoice).
- Effectively-once over at-least-once transports: duplicates, redeliveries and Stripe
  webhooks out of order.
- Something a visitor and an operator can read: where each order is, what failed, what
  to retry.

## Options

1. **Orchestration.** One orchestrator holds each saga's state (a row in Postgres) and
   sends one command at a time; services reply on `saga.replies`. The state machine is
   pure functions (`saga.py`).
2. **Choreography.** Each service reacts to the previous one's events (`StockReserved`
   → payment authorizes, `PaymentCaptured` → fulfillment invoices…) and emits its own;
   compensations are events too.
3. **A workflow engine** (Temporal, AWS Step Functions): the orchestrator as a hosted
   service.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Correctness of the pivot rule | high | can "never compensate after the capture" be enforced in one place and tested without a broker? |
| Reading the state of an order | high | one query, or rebuilding it from events across topics |
| Changing the chain | medium | how many services change to add or reorder a step |
| Cost and footprint | medium | extra processes on the demo machine (US$ 7–9 per month portfolio budget) |
| Coupling | medium | what each service must know about the others |

## Analysis

| Criterion | 1. Orchestration | 2. Choreography | 3. Workflow engine |
|---|---|---|---|
| Pivot rule | one `if saga.captured` in `decide`; the pure tests and the saga table test (`tests/test_saga_table.py`) cover every step | spread across every service that may compensate; each must know whether a capture happened | in the workflow code; also one place |
| State of an order | one `sagas` row: status, step in flight, steps done and undone, the failure | rebuilt from several topics; "which step is it waiting on?" has no single answer | the engine's history UI |
| Changing the chain | the orchestrator's step list | every service that listens to the event before and after | the workflow code |
| Duplicates and reordering | a reply that does not answer the command in flight changes nothing | every service needs its own guards against events out of order | the engine handles them |
| Cost and footprint | one more consumer group in the same process | none extra | a hosted service or a cluster to run (Temporal: a server plus its database; Step Functions: AWS-only, while the demo runs locally on demand) |
| Coupling | services know only their command and reply; the orchestrator knows the chain | each service knows its upstream events | services become activities of the engine |

## Decision

Orchestration (option 1), with the state machine as pure functions and the state in
Postgres next to the outbox, so a decision and the commands it causes commit together.

Why: the saga's hardest rule (no compensation after the pivot) and its order are
properties of the whole chain, so they belong in one place. One command in flight per
saga also makes message ordering across orders irrelevant (ADR-0009), and an operator
retries one named step instead of replaying events.

Revisit if: the chain gains steps owned by other teams that release on their own
schedule (choreography couples less at the deploy level); or sagas need timers of days
(an expired authorization, a delivery confirmation), where a workflow engine's durable
timers beat a scheduler we would build.

## Consequences

- Positive: the pivot rule is one line, tested without Kafka; the demo page and Grafana
  read each saga's state directly; the services stay small (handle a command, reply).
- Negative: the orchestrator is a dependency of every step (if it stops, every saga
  waits; the supervisor restarts it, and the backlog drains). It knows the whole chain,
  so adding a step changes it.
- Follow-up: none for the demo. A client deployment with long waits (manual review,
  delivery confirmation) should re-run this analysis for a workflow engine.
