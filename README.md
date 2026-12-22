# portfolio

Four working systems on AWS, each with its numbers measured and its decisions written
down. Infrastructure costs US$ 0–2 a month: serverless, nothing running 24/7.

**Site:** https://do38eqf71b8e8.cloudfront.net (Portuguese and English)

| Project | What it is | Results |
|---|---|---|
| [legal-chat](projects/legal-chat/) | A chat about Brazil's Consumer Defense Code (CDC): retrieval over the law, an answer that cites its articles, and each claim checked against the law before it shows | Recall@5 0.93 on 99 questions; 2.1% of 333 answers judged wrong (0.7% on ordinary questions); 7 of 7 attacks refused at the gate; 10 models compared |
| [payments-kafka](projects/payments-kafka/) | An order saga from stock to payment, invoice and shipping label, on Kafka with 3 brokers in 3 zones | 600 orders in a burst with a zone taken down mid-run: every order settled, 0 double charges |
| [redis-cluster](projects/redis-cluster/) | A 6-node Redis Cluster (Valkey) in 3 zones, in front of a slow Postgres | Failover in about 8 s; 0 acknowledged writes lost with `WAIT 1`; 1,000 slots moved under load, 0 writes lost |
| [ops-agent](projects/ops-agent/) | An agent for returns and charge disputes: the model proposes, the backend checks the rules and decides | In progress: rules, loop, evals and model choice done; the page is built, not deployed yet |

The chat runs live (email sign-in with a quota). The Kafka and Redis demos run on
machines, so the site replays recorded runs (ADR-0015); `make demo` in each project runs
them live.

## How it is built

- **Evaluation first.** Golden sets, a retrieval benchmark, an answer judge calibrated
  against labels, then a jury of three models. The method and every number:
  [docs/evals/](docs/evals/).
- **Failure tests.** Chaos and failover tests count what is lost: double charges in the
  saga, acknowledged writes in the cluster. Each demo ends on a scoreboard.
- **Decisions written down.** 23 ADRs with the options, the criteria and the reason for
  each choice: [docs/adr/](docs/adr/).
- **Security.** Deploys without keys (GitHub OIDC), a permissions boundary on the
  pipeline, secret scanning on every commit, a threat model for the chat:
  [docs/security/](docs/security/), [docs/guardrails/](docs/guardrails/).
- **Personal data.** A data-protection review (Brazil's LGPD) before storing anyone's
  data, with the open questions for a lawyer:
  [docs/governance/](docs/governance/). It is an engineering review, not legal advice.
- **Cost as a requirement.** Budget alerts and an automatic Bedrock cut-off
  ([ADR-0001](docs/adr/0001-cost-strategy.md)); the production designs that would cost
  more are written as ADRs with their prices (ADR-0011, ADR-0013).

## Stack

Python 3.13 (uv, ruff, pytest), Amazon Bedrock (gpt-oss-120b, DeepSeek V3.2, Cohere
Embed v4), AWS Lambda, DynamoDB, S3 and CloudFront, Terraform, Kafka, Postgres, Valkey,
Prometheus and Grafana, Docker Compose and Testcontainers, GitHub Actions. The site is
plain HTML, CSS and JavaScript.

## Layout

```
projects/legal-chat/      the chat: ingestion, retrieval, answer, checks, evals, Lambda
projects/payments-kafka/  the saga, the simulators (Stripe, NF-e, shipping), the load demo
projects/redis-cluster/   the cluster, cache, rate limiter, failover tests, the storm demo
projects/ops-agent/       the agent: rules, loop, evals, page
platform/observability/   Prometheus rules and Grafana dashboards, as code
site/                     the landing page and the demo pages
infra/                    Terraform: bootstrap (applied by hand), legal-chat, ops-agent, site
docs/                     ADRs, evals, security, guardrails, data protection
PLAN.md                   the plan and its decisions
```

## Running it

Each project has its own README with the details. In short:

```sh
cd projects/payments-kafka && make up && make test   # Docker; or make demo for the whole demo
cd projects/redis-cluster  && make up && make test   # Docker; or make demo
cd projects/legal-chat     && make check             # lint, tests, ingestion, offline evals (no AWS)
cd projects/ops-agent      && make check             # lint, tests, evals (DynamoDB simulated)
node --test site/tests/*.test.mjs                    # the site
```

A push to `main` runs the tests and deploys the chat and the site through GitHub Actions.

## History

Built between 2026-12-04 and 2026-12-17. Before publishing, the history was condensed
into one commit per area.

## License

© 2026 Uild Siqueira. All rights reserved. You may read and run this code to evaluate my
work; any other use needs written permission.
