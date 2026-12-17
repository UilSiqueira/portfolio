# ADR-0015: the Kafka and Redis demos are public as explained replays; live runs happen in interviews

- **Status:** accepted (2026-12-14); revisit if a client engagement or a hiring process
  asks for unattended live access
- **Date:** 2026-12-14
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - PLAN.md, section 1 ("Cost architecture", "Monthly estimate", "Demo access") and
    section 7 (execution order, step 7).
  - ADR-0001 (cost strategy), ADR-0014 (access emails).

## Context

The plan put Kafka and Redis on one shared EC2 machine (t4g.large, 8 GB) that a "waker"
Lambda starts when a visitor signs in by email and asks for a live run: Caddy for HTTPS,
a queue of one run at a time, auto-shutdown after 30 idle minutes and a nightly safety
stop. Both demos already have a replay mode that plays back a recorded run (series and
events) on the same page, with no machine.

Building that machine is execution-order step 7, still ahead. Looking at it again:

- It is most of the infrastructure bill: EC2, EBS and a public IPv4 come to about
  US$ 6 of the US$ 7–9 a month, for maybe 60 hours of use.
- It is most of the public attack surface: a machine that strangers can start, a queue,
  sign-up abuse, a reverse proxy in front of Grafana.
- A visitor waits about a minute for the machine, and may land in a queue. Recruiters
  give a page a few minutes at most.
- A live run looks the same as its recording unless the visitor knows what to watch.
  What the visitor actually lacks is the explanation: what went wrong, why the system
  survived it, and which design choice made that happen.

The legal chat (and later the operations agent) is different: it is serverless, costs
nothing idle, and only a live answer shows that it works.

## Options

1. **Replay by default, live on the on-demand machine** behind the email sign-in (the
   plan so far).
2. **Replay only in public, explained step by step; live runs in interviews** with
   `make demo` on the author's laptop.
3. **A small machine always on** for live runs.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Cost | high | US$ a month |
| What the visitor understands | high | can a non-specialist say what failed, why nothing was lost, and why |
| Credibility | high | can the visitor trust the replay is a real run of this code |
| Attack surface | medium | public resources a stranger can start or reach |
| Work left | medium | steps still to build |

## Analysis

| | On-demand machine | Replay only, explained | Always on |
|---|---|---|---|
| Cost | ~US$ 6 a month | ~US$ 0 (S3 + CloudFront) | ~US$ 49+ a month (EC2 alone) |
| Understanding | same charts; explanation still missing | built around the explanation | same as option 1 |
| Credibility | high | good, with evidence (below) | high |
| Attack surface | machine, waker, queue, proxy | static files | a public machine 24/7 |
| Work left | waker, Caddy, queue, shutdown, sign-in | narration on two pages | machine, Caddy, sign-in |

- **Option 3** breaks the cost rule (ADR-0001). Out.
- **Option 1** buys "live" for about two thirds of the bill and most of the risk, and
  still leaves the visitor to read the charts unaided.
- **Option 2** spends the effort where the visitor gains: each replay becomes a guided
  story. The loss is "I saw it happen now", which the interview recovers: running
  `make demo` while screen-sharing, and taking down a zone on request, convinces more
  than any public button.

## Decision

Option 2.

- **Public, replay only:** `/demos/kafka` and `/demos/redis` play recorded runs. Each
  replay explains itself:
  - chapters tied to the run's events (a zone goes down, consumers scale, a consumer
    dies, a reshard, a primary is killed), each told as problem → cause → solution;
  - the player pauses at each chapter (optional) and the charts point at what changed;
  - tooltips and a glossary for the terms on screen (ISR, `acks=all`, outbox,
    rebalance, hash slot, `MOVED`/`ASK`, failover);
  - bilingual (pt-BR and en), like the rest of the pages.
- **Evidence that the replay is real:** each recording shows when it was recorded, from
  which commit, on which kind of machine; the page links to the code, the CI runs of the
  failure tests and the README's "run it yourself" (`make demo`).
- **Live:** the chat and the operations agent stay live (serverless). Kafka and Redis run
  live in interviews, on the author's laptop.
- **The live mode code stays.** The pages keep their live mode; it runs against
  `make demo` locally.

## Consequences

- The on-demand machine, the waker, Caddy, the run queue and the nightly stop leave the
  plan (section 1 and execution order). Infrastructure falls to about US$ 0–2 a month
  plus model tokens, which leaves room in the US$ 7–9 for the chat and the agent.
- The email sign-in (ADR-0014) now guards only the chat and agent quotas. Whether it is
  still worth building, or whether Turnstile with the global daily cap already in place
  is enough, is decided when the chat gets a model.
- Recordings must be refreshed when the demo code changes in a way the page shows; a
  stale recording shows its commit, so it is visible.
- "Real AZs" (section 10) loses its machine; it stays future work, as a recorded run.
- The landing page and the two replays can go online as static files (S3 + CloudFront
  default domain), with no domain and no machine.
