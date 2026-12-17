# ADR-0001: Cost strategy — serverless where possible, one on-demand machine for the rest

- **Status:** accepted
- **Date:** 2026-12-04
- **Deciders:** portfolio author
- **Basis:** Tradeoff Analysis Framework — `.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`

## Context

The portfolio shows three working systems: a legal chat with RAG, payments with Kafka and
a Redis Cluster. Visitors are recruiters and technical reviewers, and they come
sporadically: a few visits per week, a few minutes each. Even so, the demos must really
run, with load, failures and real metrics, not just as videos.

Constraints:
- **Budget:** under US$ 10 per month for infrastructure, not counting LLM tokens.
- **Cost risk:** the page is public, so abuse must not produce a large bill.
- **Fidelity:** Kafka needs 3 brokers and Redis 3 primaries with replicas for the failure
  demos to make sense. That takes about 8 GB of RAM while they run.

## Step 1 — Options

1. **Managed services running 24/7.** MSK, ElastiCache, RDS, ALB and NAT Gateway.
2. **One EC2 machine running 24/7** with everything in containers.
3. **Serverless where possible, one on-demand machine for the rest.** The chat runs on
   Lambda and is always up. Kafka and Redis run on a t4g.large that starts only when a
   visitor asks for a demo and shuts itself down after 30 min without use.
4. **Do not host:** recorded videos and code on GitHub.

## Step 2 — Evaluation criteria

| Criterion | Weight | How it is measured |
|-----------|--------|--------------------|
| Monthly cost | high | AWS bill (Cost Explorer) |
| Real proof for the visitor | high | the demo runs live, with load and failures |
| Time to demo | medium | seconds from the click to the live dashboard |
| Operational complexity | medium | parts to maintain (waker, shutdown, DNS) |
| Cost-attack risk | high | worst possible bill under abuse |

## Step 3 — Analysis

| Criterion | 1. Managed 24/7 | 2. EC2 24/7 | 3. On demand | 4. Videos only |
|-----------|-----------------|-------------|--------------|----------------|
| Monthly cost | > US$ 200 (MSK alone is over US$ 100) | ~US$ 49 of EC2 plus disk and IP | ~US$ 7–9 | ~US$ 0 |
| Real proof | yes | yes | yes | no |
| Time to demo | immediate | immediate | boot wait (to be measured) | immediate, but not live |
| Complexity | low | low | medium (waker, auto-shutdown, queue) | minimal |
| Cost risk | high (scales on its own) | fixed | bounded (1 run at a time, quota per email, forced shutdown at 02:00) | none |

Figures come from section 1 of `PLAN.md` (us-east-1 prices, checked on 2026-12-02; the project runs in us-east-2, which has the same prices for these services). The
machine runs about 60 h per month, which costs ~US$ 4 of EC2.

Evidence:
- `PLAN.md`, section 1 ("Cost strategy"), with the table of avoided services and the
  monthly estimate.
- `.ai-kit/knowledge/ai-system-design-guide/02-model-landscape/03-pricing-and-costs.md`,
  for the chat's token cost, handled separately.

## Step 4 — Decision

**Option 3.** It is the only one that delivers real proof within budget. The boot wait is
acceptable because the page explains why, shows the queue and offers replay mode, with a
recorded run, for anyone who does not want to wait.

Triggers to revisit:
- the bill exceeds US$ 20 for two months in a row;
- the time to demo exceeds 3 min on a recurring basis;
- a specific role asks for hands-on AWS managed services. In that case, a separate ADR
  evaluates running MSK or ElastiCache for a short period.

## Consequences

- **Positive:**
  - low, predictable cost;
  - the on-demand design becomes an interview topic (FinOps);
  - the chat is always up.
- **Negative and accepted debt:**
  - the visitor waits for the boot on the first demo;
  - all nodes sit in a single AZ: killing a container simulates a node failure, not a
    zone failure, and the screen and the README say so;
  - the waker, the auto-shutdown and the queue are extra code to maintain.
- **Follow-up actions (phase 0):**
  - AWS Budgets with alerts at US$ 10 and US$ 20;
  - deploy via OIDC, with no long-lived access keys;
  - low reserved concurrency on the chat Lambda;
  - event cap per demo and forced shutdown at 02:00.
