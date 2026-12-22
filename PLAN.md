# Portfolio: plan

> Updated 2026-12-10. US$ figures are approximate (us-east-1/us-east-2, same prices) and must be checked in the
> AWS Pricing Calculator before provisioning anything.

## Goal

Four production-like portfolio projects running on AWS for a **single-digit monthly
dollar cost**:

1. **Legal chat (RAG)**: Brazilian consumer law, with answers that cite the article.
   Claude via Bedrock and hybrid search with Qdrant inside the Lambda.
2. **Operations agent**: an always-on agent that takes actions (consumer returns, charge
   disputes, fiscal reconciliation) through a backend that enforces the rules (section
   3c, ADR-0005).
3. **Payments with Kafka + Stripe**: a saga over the whole order chain (stock, payment,
   invoice, shipping), outbox, inbox, DLQ, a consumer-group scaling demo
   ("Black Friday") and a dashboard.
4. **Redis Cluster**: 3 primaries + 3 replicas in logical AZs, failover under load
   ("Traffic storm") and a dashboard.
5. *(Optional, decide at the end)* **Elasticsearch**: search fed by Kafka events.

The page presents them in **two tracks**: *Applied AI* (the legal chat and the agent) and
*Distributed systems* (Kafka and Redis, which share the theme of keeping data correct
under load and failures). Each track has its own address (`/ai`, `/systems`) that opens the page focused
on it, so the right link goes to each kind of role.

Access to the load demos goes through **email sign-up with a magic link** and a
per-person quota.

---

## 1. Cost strategy (applies to everything)

What makes a portfolio expensive on AWS is managed services running 24/7. Hence the rule:
**serverless wherever possible; what needs a machine (Kafka, Redis) is shown publicly as a
recorded replay and runs live only on the author's laptop (ADR-0015, 2026-12-14).**

| Avoid (approx. 24/7 cost) | Use instead |
|---|---|
| MSK (managed Kafka): > US$ 100/month | Kafka in containers (KRaft), `make demo`; public as a replay |
| ElastiCache with 6 nodes: ~US$ 70/month | Redis Cluster in containers |
| Managed OpenSearch: ~US$ 25+/month | ES in a container, only if phase 4 happens |
| NAT Gateway: ~US$ 33/month | Public subnet + locked-down security group |
| ALB: ~US$ 16+/month | Lambda Function URL (chat); static pages on S3 + CloudFront |
| RDS: ~US$ 15+/month | Postgres in a container (demo) / SQLite / on-demand DynamoDB |
| Secrets Manager: US$ 0.40/secret | SSM Parameter Store (standard parameters are free) |
| Idle Elastic IP: ~US$ 3.60/month | Dynamic IP + DNS updated at boot |

### Cost architecture: serverless live, machines as replays (updated 2026-12-14, ADR-0015)

```
Visitor ──► Landing (S3 + CloudFront default domain, ~US$0)
                 │
                 ├─► Legal chat, operations agent: live (Lambda, ~US$0 idle + tokens)
                 │
                 └─► /demos/kafka, /demos/redis: replay of a recorded real run,
                     explained chapter by chapter (static files + JSON recording)

Live Kafka and Redis runs: `make demo` on the author's laptop, in interviews.
```

- The **legal chat** (and later the operations agent) is 100% serverless (Lambda), so it
  is always up with an idle cost of ≈ US$ 0.
- **Kafka and Redis** are public as recorded replays. Each recording carries its date,
  commit and machine, and the page links to the code, the CI runs of the failure tests
  and `make demo`.
- **Dropped 2026-12-14 (ADR-0015):** the on-demand machine (t4g.large woken by a "waker"
  Lambda after the email sign-in, Caddy, a run queue, auto-shutdown after 30 idle
  minutes, a nightly stop). It was about US$ 6 of the monthly bill and most of the public
  attack surface, for a live run that looks like its recording to a visitor. The notes
  below about the machine (Graviton, Spot, size) are kept as the design if it returns.
- Graviton (ARM, `t4g`) is ~20% cheaper; the images we will use (apache/kafka, valkey,
  postgres, prometheus, grafana) are multi-arch.
- Region **us-east-2 (Ohio)** (updated 2026-12-04): the account was created with the
  new AWS sign-up, which assigns the project Region from the contact address (Brazil →
  us-east-2) and does not allow changing it. Prices match us-east-1 for what we use;
  sa-east-1 costs much more, and for a demo the latency (~130 ms) does not matter.
  - Bedrock in us-east-2 lists the Claude models (`us.` and `global.` inference
    profiles) and Titan Embeddings v2. On 2026-12-04 every invocation, Titan included,
    returned "Operation not allowed". Still the same on 2026-12-05 (both models
    `authorizationStatus: NOT_AUTHORIZED`). Reports on AWS re:Post describe it as an
    account-level gate on new accounts that IAM cannot lift. Next step: a free support
    case ("Account and billing", open on the Basic plan) asking to enable Bedrock
    invocation in us-east-2; if that fails, upgrade the plan (remaining credits still
    apply). Meanwhile the retrieval eval runs offline with BM25.
    Case 179650908000478 opened 2026-12-05; AWS replied 2026-12-06 and the author answered
    the same day. Still blocked after the reply (2026-12-06 and 2026-12-07: both models
    `NOT_AUTHORIZED`, a minimal Titan call returns "Operation not allowed"). The case can
    be read only in the Support Center: the Support API needs a paid plan.
    **Resolved in part 2026-12-09 (ADR-0006):** three gates were found:
    - the Free plan;
    - the new sign-up's simple mode, which needs advanced features for Bedrock, and the
      Claude 5.5 models are cross-Region only in us-east-2;
    - Bedrock quotas set to 0 by AWS.

    After the upgrade, activation and the case, Titan works (quota back to 6,000 requests
    per minute). The Anthropic first-time-use form is submitted. The Claude Haiku and
    Sonnet 5.5 token quotas are still 0, pending in the same case.
    On 2026-12-14 AWS escalated the appeal to a specialized team, with no date. The
    Claude Platform on AWS sign-up (ADR-0017) failed the same day: AWS Marketplace refused
    the agreement ("AWS account registration is incomplete or revoked"). The chat's
    answers come from Bedrock instead: DeepSeek V3.2 (ADR-0018), gpt-oss-120b since
    2026-12-16 (ADR-0021).
  - CloudFront with a custom domain needs an ACM certificate in us-east-1. The IAM policy
    simulator (2026-12-05, organization rules included) shows that us-east-1 denies S3,
    Lambda, DynamoDB and SSM but **allows ACM and CloudFront**, so it looks possible. To
    confirm when the domain exists; fallback: Cloudflare in front for DNS and TLS (free).
  - The same simulation allows `bedrock:InvokeModel` in us-east-2: the "Operation not
    allowed" block is Bedrock's account-level gate, not IAM or the organization.
  - Cost allocation tags cannot be activated in this account type ("Linked account doesn't
    have access"): the Budget covers the whole account, with credits excluded.
- Account plan (updated 2026-12-09, ADR-0006):
  - Paid plan with advanced features activated. The account is the project account of an
    organization created by the new sign-up: a management account pays the bills and
    holds the credits.
  - US$ 140 of credits, intact after activation. No more can be earned.
  - Activation removed the spend limit for good. In its place (`infra/bootstrap`):
    - a Bedrock kill switch, attached by AWS Budgets at 100% of the US$ 20 budget;
    - email alerts at 50%, 80% and 100%;
    - cost anomaly detection.
- (Machine design, dropped 2026-12-14.) Spot would cut more, but with the machine up
  ~60 h/month the savings are cents and it brings interruptions. The machine would be a
  **t4g.large (8 GB)** because Kafka runs with 3 brokers (logical AZs, see below), with
  **one demo at a time** (compose profiles).

### Monthly estimate

| Item | Expected usage | US$/month |
|---|---|---|
| Landing, replays and recordings: S3 + CloudFront | low traffic | ~0–1 |
| Lambdas (chat, agent, access) + on-demand DynamoDB | free tier | ~0 |
| ~~EC2 t4g.large, EBS 20 GB, public IPv4~~ (dropped 2026-12-14, ADR-0015) | — | ~~~6~~ 0 |
| Magic-link emails: dedicated Gmail over SMTP (ADR-0014) | ~500 a day free | 0 |
| Own domain (SES later; not needed for email now) | ~US$ 10–15/year | 0 for now |
| DNS | Cloudflare free (Route 53: 0.50) | 0–0.5 |
| LLM tokens (chat and agent via Bedrock) | see sections 3 and 3c | depends on the model |
| **Total infrastructure** | | **~US$ 0–2** (budget US$ 7–9; the rest is for tokens) |

With the on-demand machine it was ~US$ 7–9; if a machine stayed up 24/7, EC2 alone would
be ~US$ 49/month.

### Demo access: email sign-up

The email becomes an **identity with a quota**. Since 2026-12-14 (ADR-0015) it guards only
the chat and agent quotas: the Kafka and Redis demos are public replays with no machine.
Whether the email flow is still worth building, or Turnstile plus the global daily cap
(already in place) is enough, is decided when the chat gets a model.

```
0. Without sign-up: the page shows everything, including a sample chat conversation
1. "Try it live" (any demo) → a single form: email + Turnstile + consent
2. Email with a magic link AND a 6-digit code (both 15 min, single use), no password
3. Session created (cookie, 24 h) → quota per email:
     • legal chat: 10 questions per email every 24 hours; record and history kept
       7 days after the last use (ADR-0022)
     • (dropped 2026-12-14) 1 "Black Friday" + 1 "Traffic storm" on the on-demand machine
```

- **Why a link and a code**: recruiters often read email on the phone and test on the
  computer. The 6-digit code is typed into the tab that is already open.
- **Corporate link scanners** (e.g. Microsoft Defender Safe Links) "click" the link before
  the person does and would burn a single-use token. So the link opens a page with a
  "Sign in" button, and the token is only consumed on that POST, never on the GET.
- **Delivery**: Google signs mail sent as the Gmail address, so it passes DMARC; with SES
  later, our own domain with SPF, DKIM and DMARC. Resend allowed after 60 s.

- **Parts**: Lambda + DynamoDB (sign-up, token, quota, queue) and email sending.
- **Sending (decided 2026-12-12, ADR-0014):** a Gmail account used only for the
  portfolio, over `smtp.gmail.com:587` with an app password in SSM, at US$ 0 and without
  a domain. The same address is the public contact (LGPD channel, alerts). SES with our
  own domain replaces it later through the same sending interface.
  A custom flow instead of Cognito, because it is small and easy to explain in the README
  (Cognito with email codes stays as a ready alternative).
- **With SES later**: SES sends from a verified domain (DKIM), and the account must leave
  the **SES sandbox** (AWS usually takes 1–2 days).
- **LGPD** (Brazil's data protection law): short privacy notice (purpose and retention),
  consent checkbox, automatic deletion after 7 days (DynamoDB TTL; ADR-0022). Later contact only
  with a separate opt-in.
- **Abuse**: block disposable email domains (public list), cap sign-ups per IP, global
  cap of runs per day.
- **Bonus**: with consent, a private "who tried what and when" panel shows whether a
  recruiter ran any demo. **2026-12-16 (ADR-0022):** a command, `make who-tried`, lists
  the addresses of the last 7 days with their use; the form says so. Turnstile is not
  used at first; quota and list live 7 days.

### Load demos: common pattern (Kafka and Redis)
Since 2026-12-14 (ADR-0015) the live mode below runs only locally (`make demo`); the
public pages are replays. The queue and "who sees which dashboard" stay as the design for
a hosted live mode.
- One **load controller** per demo: start, stop, event cap, maximum duration.
- **One run at a time**, in the queue above.
- Same screen structure: action buttons, live charts and an integrity scoreboard at the
  end.
- **Two visitors at once** (decided 2026-12-10): one run at a time. The second visitor
  queues, and while waiting watches the current run live, read-only (the run's status is
  open to anyone; only the starter's token controls it). Running two at once would make
  them fight over a 2-vCPU machine and mix their charts and scoreboards.
- **Who sees which dashboard** (decided 2026-12-10):
  - Visitors (recruiters, prospective clients) see our own page (`/demos/<demo>`), in
    replay and live mode alike: bilingual, works on a phone, and it tells the story
    (charged once, even with an AZ down). Its charts read the same Prometheus series as
    Grafana: live through the page's backend, in replay from the recording.
  - Grafana is the **operator view**: in live mode only, a read-only link for whoever
    signed in with the magic link, behind the reverse proxy. It shows the dashboards and
    alerts as code a team would run in production.
  - Prometheus is never public. On the machine, Prometheus, Grafana and the app listen
    only on localhost or the compose network.
  - For a client deployment, Grafana and the alerts become the client team's daily tool,
    with Alertmanager sending to their channel.

#### Full dashboard and replay mode (decided 2026-12-03)
- On the main page, each demo shows only the summary and a small panel. The
  **"Open full dashboard"** button leads to a full screen with its own URL
  (`/demos/kafka`, `/demos/redis`), shareable by link. Not a popup: a popup squeezes the
  charts, has no link and works poorly on phones.
- **Replay mode (default, no sign-up; the only public mode since 2026-12-14, ADR-0015)**:
  the dashboard plays back the recorded metrics of a real run. The time control (play, drag) moves every chart,
  indicator and the topology together, and each timeline event jumps to that moment.
- **Live mode**: the same screen with real-time data, against `make demo` (locally, in
  interviews). The hosted "Run it live" behind the email sign-in was dropped (ADR-0015).
- **Explained replay (decided 2026-12-14, ADR-0015)**: the replay tells the run as a
  story. Chapters tied to the run's events, each as problem → cause → solution; the
  player can pause at each chapter and the charts point at what changed; tooltips and a
  glossary for the terms on screen (ISR, `acks=all`, outbox, rebalance, hash slot,
  `MOVED`/`ASK`, failover); each recording shows its date, commit and machine, with links
  to the code, the CI failure tests and `make demo`. Pure logic in `model.js`, tested
  with `node --test`.
  **Built 2026-12-14** for both pages (Kafka: 7 chapters over the sample run; Redis: one
  chapter per fault, placement and slot move): chapter list, pause at each chapter,
  outlined cards, glossary terms as buttons, a "?" on each chart, a glossary, the
  recording's date and links, and `?chapter=N` / `?lang=` links. The live mode stays,
  for `make demo`; a static host (S3) no longer turns it on by mistake (only the API's
  JSON 404 counts as "no run yet").
- **Recording**: at the end of each run, a job exports from Prometheus the series the
  dashboard uses (1 s step) and the events (rebalance, failover, DLQ) to a JSON file in
  S3, served by CloudFront. The page uses the latest recording marked as "good".
- **Kafka dashboard**: input × processed (orders/s), group lag and per-partition lag with
  the owning consumer, time to charge p50/p99, retries and DLQ, brokers per zone with
  ISR, saga scoreboard per step (stock, authorization, capture, invoice, label, notice)
  with the pivot marked, and an event timeline.
- **Redis dashboard**: successful operations × errors per second, p99 latency, cache hit
  rate, Postgres queries/s with and without stampede protection, step-by-step failover,
  topology at the chosen moment, and writes lost with and without `WAIT` (two recorded
  runs with the same load).

### Replicas and availability zones (Kafka and Redis)

In the demo, all nodes live **on the same host, in a single AZ**: killing a container
simulates the failure of a **node**, not of a **zone**. The screen and the README say so.
To show the production design, each container gets a **logical AZ label** and the
configuration honors that label as it would in production:

```
             az-a              az-b              az-c
Kafka     broker-1          broker-2          broker-3      (KRaft: 3 controllers, 1 per AZ)
Redis     primary A         primary B         primary C
          replica of C      replica of A      replica of B   ← a replica never sits in its own primary's AZ
Consumer  consumers with client.rack = az-a / az-b / az-c
```

- **Kafka**: `broker.rack` per broker → each partition's replicas in different AZs
  (RF=3); `min.insync.replicas=2` + `acks=all` → losing an AZ loses no acknowledged
  write; 3 KRaft controllers → the quorum survives losing 1 AZ; **follower fetching**
  (`client.rack`, KIP-392) → consumers read from the replica in their own AZ (in
  production, cross-AZ traffic costs US$ 0.01/GB in each direction).
- **Redis** (on Valkey, ADR-0012): each node knows its AZ (`availability-zone`, shown in
  `INFO` and `HELLO`), but the cluster does not use it to place replicas, so our bootstrap
  places them (`CLUSTER REPLICATE`). Losing an AZ leaves 2 of 3 primaries, a majority
  large enough to promote the replica.
- **AZ chaos buttons** (in both demos):
  1. **"Take down AZ-b"**: kills everything labeled `az-b` at once.
  2. **"Wrong × right placement"**: replica in the same AZ as its primary; when the AZ
     goes down, that slot range has no owner and the cluster stops serving
     (`cluster-require-full-coverage`).
  3. **"Network partition"**: `docker network disconnect` on az-b with processes alive
     (split brain: an isolated Redis primary stops accepting writes after the timeout; an
     isolated Kafka broker drops out of the ISR).
- **ADR in the README** with the production design: Kafka on MSK or self-managed across 3
  AZs, Redis on ElastiCache Multi-AZ, cross-AZ traffic cost and the follower-fetching
  mitigation.
- **Real AZs**: see section 10 (future work).

### Cost guardrails (phase 0, before any resource)
- AWS Budgets with alerts at US$ 10 and US$ 20.
- Daily token cap on the chat and a per-IP quota (DynamoDB with TTL).
- Low reserved concurrency on the chat Lambda, to limit a cost attack.
- Deploy via GitHub Actions with **OIDC** (no long-lived access keys).

---

## 2. Phase 0: repository foundation

### Proposed structure (monorepo)

```
portfolio/
├── PLAN.md
├── README.md                     # showcase: demo links, architecture, screenshots
├── docs/adr/                     # decisions (ai-engineering-kit template)
├── infra/terraform/              # landing, waker, machine, budgets, OIDC
├── platform/
│   ├── access/                   # email sign-up, magic link, quota, queue (Lambda + DynamoDB + Gmail SMTP)
│   ├── caddy/                    # reverse proxy + HTTPS
│   └── observability/            # shared Prometheus + Grafana (dashboards as code)
├── projects/
│   ├── legal-chat/
│   ├── payments-kafka/
│   ├── redis-cluster/
│   └── search-elasticsearch/     # only if phase 4 is approved
└── compose.yaml                  # profiles: payments, redis, observability, search
```

### ai-engineering-kit: copy it or not?

**Recommendation: do not copy the folder.** The kit was built for this: `aek install`
places agents, skills and rules in the project as **links** to the central folder
(`ai-projects/ai-engineering-kit`). One source, no duplication, and no need to create a
`skills/` folder by hand: the kit installs into `.claude/skills/`.

```bash
cd <workspace>
python3 ai-projects/ai-engineering-kit/bin/aek install portfolio --mode symlink
python3 ai-projects/ai-engineering-kit/bin/aek validate portfolio --deep
```

- The kit and the portfolio are on the same disk (`<home disk>` → `<mount>`), so
  relative links work.
- The links stay out of git (local exclude). When publishing, we decide:
  - keep it that way (the public repo ships without the AI tooling), or
  - `aek switch-mode portfolio --to copy` to show on GitHub that the project uses agents,
    skills and evals (a plus for AI engineering roles).
- Chat-**specific** skills (e.g. `legal-corpus-refresh` to reprocess the laws) live in
  `projects/legal-chat/.claude/skills/`, separate from the kit.
- The kit's knowledge base (AI system design guide) is **not** the law corpus. They are
  different things.
- The kit-managed block in `CLAUDE.md` and `AGENTS.md` is generated by the kit in
  Portuguese and must not be edited by hand (`aek update` rewrites it). It is the only
  non-English text in the repo.

Kit agents used by the legal chat: `rag-engineer`, `llm-eval-engineer`,
`ai-security-reviewer`, `llm-cost-optimizer`, `prompt-engineer`. Skills:
`rag-pipeline-design`, `eval-harness`, `guardrails-design`, `ai-threat-model`,
`llm-cost-review`, `production-readiness-review`.

### Phase 0 checklist
- [x] `git init -b main` and `.gitignore` (done 2026-12-04); `.env.example` goes into
      each project when it is created
- [x] gitleaks in pre-commit (`.githooks/pre-commit`, via Docker) and in CI
      (`.github/workflows/ci.yml`), same version as fam-api (v8.30.1)
- [x] Kit installed in symlink mode and validated (66 components, 0 errors); CLAUDE.md and
      AGENTS.md filled in
- [x] Private GitHub repository `portfolio`; everything in the repo is written in English
      (decided 2026-12-04)
- [x] Own personal AWS account, standalone, with a generic name (2026-12-04). New
      sign-up experience: no root user, sign-in through the account's role, local profile
      `portfolio` via `aws login` (no access keys on disk)
- [x] `infra/bootstrap` applied 2026-12-05 (fmt, validate, tflint, Trivy; CI job
      `infra`; state migrated to its own bucket, re-plan shows no changes): state bucket, GitHub OIDC with plan/deploy roles bound to the
      repository's immutable ID, US$ 20 monthly Budget (alerts at 50% and 100% actual and
      100% forecast; credits excluded so the alerts see real usage; whole account, since
      cost allocation tags are not available)
- [x] ADR-0001: cost strategy (`docs/adr/0001-cost-strategy.md`)

---

## 3. Phase 1: legal chat (RAG)

### Recommended niche: Brazilian consumer law (CDC)
A small, public-interest corpus that is easy to demo ("can I return something I bought
online?", "can the store charge a card fee?").

| Norm | Why |
|---|---|
| Lei 8.078/1990 (CDC, the Consumer Defense Code), consolidated text | the core; already includes the Lei 14.181/2021 amendments (over-indebtedness) |
| Decreto 7.962/2013 | e-commerce (online right of withdrawal) |
| Decreto 11.034/2022 | customer service (SAC) rules |
| *(later)* STJ consumer-law Súmulas (binding summaries of the Superior Court of Justice) | settled case law, a few dozen |

In total, less than 1 MB of text and a few hundred articles. Alternatives, if another
niche is preferred: **LGPD** (Lei 13.709, 65 articles) or the **Tenancy Law**
(8.245/1991). Avoid the CLT (labor code) and the Civil Code in the MVP (too large).

### Source of the texts (evaluated 2026-12-02)

| Source | Format | Current CDC? | Decrees 7.962 / 11.034 | STJ Súmulas | License | Verdict |
|---|---|---|---|---|---|---|
| [ctresb/leis](https://github.com/ctresb/leis) (GitHub) | Markdown + YAML; `**Art. N**`; titles/chapters as headings | ✅ consolidated, no strikethroughs, includes arts. 54-A to 54-G (2021) | ✅ both | ✅ 649, with area ("DIREITO DO CONSUMIDOR") and the CDC articles cited | MIT for the code; texts in the public domain (Lei 9.610, art. 8) | **Primary source** |
| [andrebadini/repojus](https://huggingface.co/datasets/andrebadini/repojus) (HF) | Parquet; plain text from the Planalto (official federal site), no markup | ✅ clean (collected 2026-09-28) | not checked | only STF in the legislation set; STJ as full-text decisions | CC BY 4.0 (requires attribution) | **Cross-check + update trigger** |
| [legis-rag-br-ufs/corpus-leis-federais-br](https://huggingface.co/datasets/legis-rag-br-ufs/corpus-leis-federais-br) (HF) | JSONL already split by article, with hierarchy | likely (snapshot from 2026-05-14) | ❌ laws only | ❌ | CC BY 4.0 | Reference for the chunk schema |
| [Licitei/dados-publicos-mcp](https://github.com/Licitei/dados-publicos-mcp) | stdio MCP server (Bun/TS) over DuckDB + git clones | — | — | — | AGPL-3.0 | Not usable as the RAG corpus |

**Why ctresb/leis as the primary source:**
- It is the only one covering the whole niche (law, decrees and súmulas) in one format.
- The Markdown already separates articles and hierarchy, so chunking by article is a
  simple parser, not HTML scraping.
- The súmulas carry "Referências Legislativas" (e.g. Súmula 297 → CDC art. 3, § 2). That
  lets us link each súmula to the articles it interprets (see "RAG" below).

**Caveats:**
- The repository is new (created 2026-10-15), has a single maintainer and is huge
  (~8.5 GB). **Do not clone it**: download only the niche files via raw URL, **pinned to
  a commit SHA**, and record the hash in the manifest.
- The README warns that, apart from the Constitution, files may keep struck-through
  wording. The CDC we checked has none, but ingestion must **fail** if `~~` appears.
- Decreto 7.962 is marked `versao_texto: original`. Before using it, check on the
  Planalto site whether it was amended.

**RepoJus's role:** a quality test during ingestion compares, article by article, the
ctresb CDC with the RepoJus one (sourced from the Planalto). A mismatch breaks the build.
The `legislacao-alteracoes` graph tells when a niche norm changed and the snapshot must be
redone. In a later phase, STJ consumer-law decisions could become a second RAG collection
(careful: full-text decisions include party names, so they require anonymization).

**Why not the UFS corpus:** it has no decrees or súmulas, the snapshot is older and it
comes pre-chunked. Doing the chunking is part of what the project wants to show. Their
segment schema (`tipo_bloco`, `artigo`, `paragrafo`, `hierarquia_*`,
`texto_contextualizado`) is good inspiration.

**Why not Licitei's MCP:** it is a tool for local agents (stdio, keyword search, focused on
public procurement), not a corpus to index. It does not run in Lambda, and the AGPL forces
publishing the source if a modified version is served over a network. It can help
**during development**, in Claude Code, to look up laws while building the golden set.

Versioned snapshot in the repo: `data/laws/*.md` + `manifest.json` (raw URL, commit SHA,
collection date, SHA-256), so the chat can say "text as of the <date> snapshot".

### Architecture (serverless, always on)

```
CloudFront + S3 (static UI)
      │
      ▼
Lambda (Python) via Function URL
  ├─ input guardrails (scope, injection; requires an email sign-up session,
  │     quota of 10 questions per email in DynamoDB)
  ├─ dense retrieval (ADR-0007), index packaged in the Lambda; BM25 only as the
  │     fallback when the embedding call fails → top-k
  │     + súmulas linked to the retrieved articles
  ├─ LLM: Claude via Amazon Bedrock, with prompt caching of the system prompt
  ├─ question embeddings: Bedrock (Cohere Embed v4, US profile, ADR-0007), same IAM access
  └─ answer with citations "Art. 49, CDC" + "not legal advice" notice
On-demand DynamoDB: rate limit, daily quota, question logs (with TTL)
Lambda IAM role: Bedrock access, no API key stored anywhere
```

- **Chunking by the law's structure**: one chunk per article (with its paragraphs and
  items), with metadata `{norm, article, title, chapter, section, url, snapshot}`. Never
  chunk by character count.
- **Context in the chunk** (contextual retrieval): each chunk is indexed with its
  hierarchical path in front, e.g. "CDC › Título I › Cap. VI › Seção II (Práticas
  Abusivas) › Art. 39". This improves retrieval at no LLM cost.
- **Súmulas linked to articles**: the "Referências Legislativas" of each consumer-law
  súmula become súmula → article edges. When Art. 3 is retrieved, the chat also brings
  Súmula 297 ("the CDC applies to banks"). This answers questions the letter of the law
  alone does not settle.
- **Amendment notes** (e.g. "wording given by Lei nº 9.008/1995") go into metadata, not
  into the embedded text, so they do not pollute retrieval.
- **Evaluation first** (kit rule): a golden set of 60–100 questions with the expected
  articles. Metrics: retrieval recall@5, citation faithfulness and correct out-of-scope
  refusal rate.
- Hybrid search (BM25 + vector with RRF) from the start, as the kit's RAG rule requires
  (`70-rag-conventions`). The eval also runs BM25-only and vector-only as an ablation:
  the "how much each part contributes" table becomes README content.
- Reranking comes later, **if** the eval shows correct passages outside the top-5. With
  ~500 chunks, the fusion's top-10 already fits in the prompt.

### RAG database (decided 2026-12-02)

Size drives the choice: CDC + 2 decrees + consumer súmulas add up to **~300–500 chunks**.
At that scale, exact (brute-force) search is instant with 100% recall. No HNSW index or
vector database server is needed.

| Option | Idle cost | Hybrid BM25 + vector | Fit | Verdict |
|---|---|---|---|---|
| **Qdrant in local mode** (`QdrantClient(path=...)`, index inside the Lambda) | US$ 0 | ✅ dense + sparse with IDF + RRF (tested) | same code and API as the server; open source (Apache 2.0); Docker for dev/CI | **Chosen** |
| Qdrant server (Lightsail 1 GB, ~US$ 7/month) or free Qdrant Cloud | US$ 7 / US$ 0 | ✅ | free Cloud suspends after 1 week idle (reactivate via `POST /clusters/<id>/unsuspend`) and us-east-1 not confirmed | **Scale path**: a one-line change |
| SQLite + FTS5 + sqlite-vec | US$ 0 | ✅ | light, but no natural scale path and extension risk in Lambda | Plan B |
| Embedded LanceDB | US$ 0 | ✅ native, with built-in rerankers | large dependency (pyarrow); requires a container-image Lambda | No |
| pgvector (Postgres) | needs a server (Neon/Supabase free or the demo machine) | partial (the kit calls it "limited") | the chat would stop being always-on if it depended on the sleeping machine | No |
| Pinecone Serverless (free Starter) | US$ 0 (1 project, 5 indexes, 2 GB, us-east-1; no documented inactivity rule) | ✅, but fusion happens client-side | closed source; the local emulator ended in Oct 2026; the index becomes remote state | No |
| Chroma | US$ 0 locally | ❌ BM25 and hybrid only on Chroma Cloud, which shuts down in Dec 2026 | — | No |
| Elasticsearch/OpenSearch | high RAM | ✅ | overkill for 500 chunks; revisit only in phase 4 | No |
| Azure AI Search (used in the sample app) | paid; the tier with semantic search costs tens of US$/month | ✅ | another cloud, against the cost goal | No |

Details of the choice:
- **Local-mode test (2026-12-02, qdrant-client 1.20.0, 131 real CDC articles):**
  - hybrid search (dense + sparse with IDF + RRF fusion) and payload filtering work;
  - 0.67 MB index; 3–7 ms per query;
  - **it does not open from a read-only folder** (it needs to create a `.lock` file).
    Since the Lambda disk is writable only under `/tmp`, the cold start copies the index
    there (0.02 s in the test);
  - the client itself recommends a server above **20,000 points**
    (`LARGE_DATA_THRESHOLD`).
- **Triggers to leave local mode** (record in an ADR): beyond ~20k chunks (e.g. adding
  case law), needing runtime writes (e.g. PDF upload) or a heavy cold start. The switch is
  `QdrantClient(path=...)` → `QdrantClient(url=...)`, pointing at Lightsail
  (~US$ 7/month) or Qdrant Cloud.
- The code talks to a `Retriever` interface (`search(query, k, filters)`), so the eval can
  compare variants (BM25-only, vector-only, hybrid) without touching the rest.
- The BM25 half must handle Portuguese: strip accents and evaluate a stemmer (e.g. RSLP
  or Snowball Portuguese) when building the sparse vector. Test against the golden set
  ("devolução" × "devolver", "fora da loja" × "fora do estabelecimento comercial").
- The index is a **build artifact**: `make index` builds the Qdrant folder from the law
  snapshot, with its hash in the manifest, and it ships inside the Lambda package.
- **Embeddings** (the vector half needs a model, and Anthropic does not offer
  embeddings). **Chosen (2026-12-10, ADR-0007): Cohere Embed v4 on Bedrock**, after Titan
  missed the eval's bar. The plan before the eval: Titan Text Embeddings, under the same
  IAM access as Claude, with no extra secret or vendor. Check in the eval that it handles Portuguese
  well. Alternative, if it does not: a small open multilingual model (e5/bge family) in
  ONNX inside the Lambda (US$ 0 per query, larger cold start). Either way, the model
  version is pinned (kit rule `10-model-pinning`), and changing models forces a reindex.

### What to reuse from `sample-app-aoai-chatGPT`

It is a fork of Microsoft's sample (MIT), turned into a US family-law legal assistant
(Azure OpenAI + AI Search + Cosmos DB). **Reuse patterns, do not copy code**: the history
has other authors, and the customized parts may belong to that project or its client. For
a public portfolio, rewrite.

| Reuse (as an idea) | Where it is there | How it fits here |
|---|---|---|
| A single document schema `{id, content, metadata}` with ids by convention | `scripts/data_ingestion/base/document_schema.py` | `LegalChunk` with ids like `cdc:art-49`, `stj:sumula-297` |
| One ingestion pipeline per source, one folder per source | `scripts/data_ingestion/<state>/` | `ingest/ctresb/`, `ingest/repojus_check/` |
| Parallel search across several "domains" with `asyncio.gather` + broad search when nothing matches | `app.py` (`run_multi_domain_search_async`) | collections `law`, `decree`, `sumula` |
| If embedding fails, fall back to keyword-only search | same section | same behavior (rule `20-llm-call-reliability`) |
| Per-jurisdiction configuration (prompt and domains by key) | `JURISDICTION_CONFIG` | `NICHE_CONFIG`: CDC today; LGPD tomorrow without rewriting anything |
| SSE streaming with heartbeat | `app.py` | streamed answer in the UI |
| Retry with exponential backoff | `app.py` | LLM and embedding calls |

| Do not reuse | Why |
|---|---|
| The sample's chunking (token-based splitting, `data_utils.py`) | here a chunk is an article |
| Azure AI Search, Cosmos DB, Blob, App Service | cost and another cloud |
| PDF upload with OCR and attachment MapReduce | out of MVP scope; adds cost, attack surface and LGPD risk |
| Monolithic `app.py` (3.6k lines) | here: `retrieval/`, `generation/`, `guardrails/` modules |
| M365/Box integrations | out of scope |

What is missing there and this plan already covers: **evals** (there are only
settings/utils tests), verifiable citations and a threat model.

### LLM: Claude via Amazon Bedrock (decided 2026-12-02)

**Claude is the model; Bedrock is the access path.**

**Changed 2026-12-14 (ADR-0018):** Claude is not reachable from this account on either
path, so the answer eval compared the models Bedrock does serve, with GPT through the
OpenAI API as a reference. The top models tied on quality; **DeepSeek V3.2 on Bedrock**
writes the answers (about US$ 1.20 per 1,000 questions, everything inside AWS). Claude
stays an option to evaluate against it once granted.

| Path | Pros | Cons | Verdict |
|---|---|---|---|
| **Claude via Bedrock** (target once AWS grants the quota) | no API key (permission through the Lambda's IAM role); same AWS bill, covered by Budgets; embeddings (Titan) in the same place | AWS's own price list; new features sometimes arrive after the Anthropic API | **Chosen** |
| Claude Platform on AWS (ADR-0017) | operated by Anthropic on AWS; IAM role (SigV4), no key; AWS bill (Marketplace); features the same day as the Claude API | Anthropic becomes an operator: up to 30-day retention, DPA without the ANPD clauses (LGPD review, 2026-12-14); the kill switch must cover it | Chosen 2026-12-14; the sign-up failed the same day (AWS Marketplace) |
| Claude via the Anthropic API | known pricing; new features first | one more secret (SSM) and one more bill; same data profile as Claude Platform on AWS | Dropped 2026-12-14 (ADR-0017): Claude Platform on AWS does the same without a key |
| GPT (OpenAI key) | key already exists | leaves AWS; no technical advantage here | No; an eval reference only (tied with DeepSeek, ADR-0018) |
| **DeepSeek V3.2 on Bedrock** (ADR-0018) | no key; AWS bill and kill switch; AWS the only operator, in us-east-2, retention `none`; answered 98% of the golden questions | not Claude; p95 latency 14 s; the model card's EOL is "no sooner than" 2026-12-01 | **In use from 2026-12-14** |

- Client: the official Anthropic SDK with the Bedrock client (`AnthropicBedrockMantle`),
  with the model ID in Bedrock format (`anthropic.` prefix).
- During implementation: check the Bedrock price list for Haiku 5.5, availability in
  us-east-2 (through the `us.` inference profile) and prompt caching.

**Which model: decided by the eval.** Reference with ~4k input tokens (retrieved articles
+ system prompt) and ~500 output tokens, **Anthropic API prices** (Bedrock's may differ):

| Model | Input / output per 1M tokens | ~US$ per 1,000 questions |
|---|---|---|
| Claude Haiku 5.5 (`claude-haiku-5-5`) | 0.10 / 0.50 | ~0.65 |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | 2 / 10 | ~13 |
| Claude Opus 5.5 (`claude-opus-5-5`) | 4 / 20 | ~26 |

Run the golden set on all three and pick by the eval, not by a hunch.

### Definition of done
- [x] Reproducible ingestion (`make ingest`) with a versioned snapshot (2026-12-04): 176
      chunks (118 CDC articles, 9 + 18 decree articles, 31 consumer-law STJ súmulas, 22
      of them linked to CDC articles); `projects/legal-chat/README.md`
  - [x] Cross-check of the CDC text, article by article (2026-12-11, against the
        Planalto's compiled page instead of RepoJus, since it is the page the chat links
        to; `docs/evals/legal-chat-corpus-crosscheck.md`, `scripts/crosscheck_planalto.py`):
        107 of 118 articles match word for word; MP 1.393/2026 already in
  - [x] Fix the two defects of the source file (2026-12-11; art. 90 repeated the end of
        its sentence, art. 115 had "a a"): `CORRECTIONS` in `corpus/build.py`, tied to the
        exact text replaced; both chunks re-embedded for the seven cached models, evals
        unchanged
  - [ ] Lawyer: five wording differences with the Planalto (arts. 51, 54, 75, 79, 102)
  - [x] Decreto 7.962/2013 not amended (2026-12-11, live Planalto page: no amendment
        notes, 9 articles, as in the corpus)
  - [x] Per-article anchors: none on the Planalto's CDC page (2026-12-11). CDC links
        now carry a text fragment with the heading (`#:~:text=Art.%2049.`): 118 of 118
        land on their own heading (`scripts/crosscheck_planalto.py`); decrees stay at
        page level
- [x] Golden set v1 (2026-12-04): 99 questions (86 in scope, 8 out of scope, 5
      adversarial), labels checked against the corpus text by `tests/test_golden.py`;
      plan in `docs/evals/legal-chat-retrieval.md`
  - [ ] Human review of the golden set (it is synthetic). A model review was done on
        2026-12-06 (5 rows fixed, 6 points of interpretation marked `for_lawyer`; see
        `docs/evals/legal-chat-retrieval.md`); a lawyer's review is still pending
- [x] Retrieval runner (`make eval`, part of `make check` and CI): recall@5/@10 and MRR
      per category, fails on a drop of more than 5 points against `evals/baseline.json`.
      BM25 baseline (2026-12-05): recall@5 0.61, recall@10 0.72, MRR 0.51; misses are
      vocabulary gaps ("nome sujo no Serasa" vs "cadastros de consumidores"), which is the
      vector half's job. Snowball stemming: +4 points recall@10, +2.6 MRR
- [x] Local embeddings (2026-12-05): BGE-M3 (ONNX, pinned, ~2.3 GB outside the repo,
      `make model` / `make embed`, vectors cached in `evals/vectors/`). Vector-only:
      recall@5 0.85, recall@10 0.93, MRR 0.71 (all targets met). Equal-weight hybrid RRF
      is worse (0.85 recall@10): decide the fusion after the human review and the Titan
      run; details in `docs/evals/legal-chat-retrieval.md`
  - [x] Small model that fits a zip Lambda: `multilingual-e5-small` (int8, 118 MB) gets
        recall@10 0.80 (hybrid 0.82), below target: ruled out (2026-12-05)
  - [x] Compare with Titan Embeddings v2 (when Bedrock is enabled). If it gets near
        BGE-M3, Titan stays (plan); if not, BGE-M3 in a container-image Lambda.
        Done 2026-12-09: Titan 1024 gets recall@5 0.71 (hybrid 0.73), against 0.85 for
        BGE-M3. Not near, so Titan does not stay as the retriever.
  - [x] Reranker over the Titan top 10: not offered in us-east-2 (no rerank model
        listed there on 2026-12-10)
  - [x] Cohere Embed v4 on Bedrock (2026-12-10, inference profile `us.cohere.embed-v4:0`,
        AWS Marketplace, US$ 0.12 per 1M tokens): vector at 1024 dims gets recall@5 0.91,
        recall@10 0.94, MRR 0.77, level with BGE-M3 or above it; the input gate is level
        too. Run cost about US$ 0.008
  - [x] Retriever decided (2026-12-10, ADR-0007): Cohere Embed v4 1024, vector-only;
        BM25 only as the fallback when the embedding call fails. LGPD review updated
        (`docs/governance/data-protection-legal-chat.md`)
  - [x] Cohere in the Lambda (live 2026-12-10): question embedded once,
        feeding the full input gate (rules + topic) and the search; BM25 and the rule gate
        when the call fails; sources cut 0.80 for Cohere (coverage 0.91 vs 0.59 with
        BM25). Measured live: ~260 ms per warm request in the function, ~2.7 s for the
        first request of a new instance (boto3 client and first TLS to Bedrock); 104 MB
        of 512 MB used
  - [x] Cold start (2026-12-10): the service and the Bedrock connection are built in the
        Lambda init phase (`app.warm_up`, one embedding of a few tokens per new instance;
        a failure there is logged and ignored). Memory stays at 512 MB: 104 MB are used,
        but CPU scales with memory and the free tier covers this traffic
  - [x] Bedrock retention mode `none` in us-east-2 (2026-12-10, CLI, not Terraform yet)
  - [ ] Ask AWS whether that mode governs calls a US profile routes to us-east-1 or
        us-west-2 (not documented; the SCP blocks setting it there)
  - [x] Cohere EULA, Usage Policy and AWS Service Terms § 50.12 read (2026-12-10): no
        Cohere access to the data, no training; AI disclosure required; two questions
        added for the lawyer (`docs/governance/data-protection-legal-chat.md` §11)
  - [ ] Confirm in Billing (management account, Credits) whether the credits cover AWS
        Marketplace charges (Cohere, and Claude on Bedrock)
- [x] Input gate without a model call (2026-12-05): validation, injection and
      other-users-data patterns, exact answers for vetoed or missing CDC articles, topic
      check by meaning (min similarity + "closer to another area of law"). Calibrated on
      `retrieval-v1`, measured on the held-out `scope-v1` (47 questions): 20/20 in scope
      passed, 7/7 attacks refused, 15/20 off-topic refused (target 18/20)
  - [ ] Grey zone: Haiku call vs Amazon Bedrock Guardrails (Standard tier, which supports
        Portuguese but needs cross-Region inference), decided on a new held-out
        `scope-v2` (ADR-0002)
- [x] Guardrails that need no model (2026-12-05; design `docs/guardrails/legal-chat.md`):
      PII masking before traces, citation check (markers and plain-text mentions must
      match the sent chunks), notice appended by code, any stop reason other than
      `end_turn` handled, "sources only" fallback; versioned prompt `prompts/answer-v1.md`;
      the flow in `answer.py`, tested with fake model answers
  - [x] "Sources only": cut weak sources by score relative to the best one (2026-12-06):
        a hit is shown only at ≥ 0.70 of the best score; on the golden set, 3.00 → 2.18
        sources, precision 0.19 → 0.36, coverage unchanged at 0.56 (gated in `make eval`).
        Coverage stays low until the hybrid search: no expected source in BM25's top 3
        for 44% of questions
  - [x] Grounding check (is each claim supported by its source?) once Bedrock works
        (ADR-0019, `guardrails/grounding.py`; live since the model went on)
- [ ] Eval in CI that blocks recall and faithfulness regressions (recall is gated in
      `make check` on every push; faithfulness needs paid model calls, so it runs by hand)
- [x] Every answer with a clickable citation to the Planalto; out-of-scope refusal
- [x] Threat model (kit template): prompt injection and cost attack (2026-12-11,
      `docs/security/threat-model-legal-chat.md`; author review pending). Added with it: a
      generated answer with a link or image falls back to sources only; a test that an
      edited law file fails the build; probes against the deployed preview (section 6)
  - [x] Before a model answers on the public URL: per-identity quota and a global daily cap
        on model calls, enforced before the call (threat model, section 5)
    - [x] Global daily cap built (2026-12-11, `quota.py`): conditional counter per UTC
          day in DynamoDB, taken only right before a model call, fails closed, and no
          model call at all without the table. Tested with moto
    - [x] `infra/bootstrap` applied by the author and `quota_table = true` in
          `infra/legal-chat` (2026-12-12): table `portfolio-legal-chat-quota`
    - [x] Set `daily_model_calls` from the chosen model's price (2026-12-14): 100 a day
          for DeepSeek V3.2, at most about US$ 0.12 a day; the author accepted it without
          the per-identity quota (threat model, section 5)
    - [x] Per-identity quota, with the access flow (email through Gmail SMTP, ADR-0014;
          `/lgpd-review` first)
      - [x] `/lgpd-review` of the access flow (2026-12-16, data-protection review and
            ADR-0022): the address kept 7 days in DynamoDB, so the author sees who
            tried (`make who-tried`); no Turnstile at first (caps per IP hash, per
            address and per day); the sending code deletes its copy from Gmail's Sent;
            a balancing test; consent checkbox for the transfer to Google
      - [x] Build (2026-12-16): `access.py` (one DynamoDB table, every item with a TTL;
            only hashes of the code, the link, the cookie and the IP), `mailer.py` (Gmail
            SMTP, then our copy moved from Sent to Trash and expunged over IMAP; text and
            HTML), the routes in `app.py`, the sign-in box on the page (form with notice
            and the unticked transfer checkbox, code, link with a button, account line,
            "Apagar meus dados"), 10 questions per address taken before the first model
            call and given back if the daily cap refuses, `make who-tried`;
            "Apagar meus dados" leaves a keyed hash of the mailbox with the questions
            used until the window ends, so deleting does not reset the quota (the IP caps
            alone are easy to get around); 10 questions every 24 hours, a new code opens
            a new window, and the history (sign-ins, questions per day) is kept 7 days
            after the last use (ADR-0022, update);
            `infra/legal-chat/access.tf` behind `access_flow` (off) and the boundary
            statements in `infra/bootstrap/legal-chat.tf`. Tests with moto and fake SMTP
            and IMAP servers; the page driven in headless Chrome against a local server
      - [x] Author: apply `infra/bootstrap` (AccessRecords, AccessSecrets,
            AccessSecretsKey in the Lambda's boundary; 2026-12-16)
      - [x] Author: create the hash key in SSM without echoing it (2026-12-16)
      - [x] Author: one sign-in email sent through the app's mailer (2026-12-16):
            delivered, to the recipient's spam (a new Gmail account; the page says to
            check spam, and the code works from there); neither Sent nor Trash of the
            sending account kept it
      - [x] The email in both languages, the page's first (2026-12-16)
      - [x] Switched on (2026-12-16): `access_flow = true`, `daily_model_calls` 200
            (about 50 questions a day for everyone; at most about US$ 0.30 a day)
      - [ ] Deliverability: our own domain with SES (SPF, DKIM, DMARC) once the domain
            exists; until then Gmail, with the spam hint
      - [x] The author's panel (2026-12-16, ADR-0023): `portfolio-legal-chat-admin`, a page
            with a sign-in by code sent only to the author's address; who used the chat
            and the site's requests a day
      - [x] Author: apply `infra/bootstrap` (AdminListAccess, ReadSiteMetrics, the
            admin-email parameter) and create `/portfolio/access/admin-email`
      - [x] Author: decide whether the flow opens before the lawyer answers questions
            9, 14 and 15 of the review (2026-12-22: the chat opened without sign-in,
            10 questions a day per visitor; ADR-0022, last update)
  - [x] Adversarial cases in the answer set (2026-12-15, `docs/evals/legal-chat-answers.md`
        section 6): 24 rows on DeepSeek; held 17; 2 injected claims reached the visitor,
        one under a real citation
  - [x] Fix (2026-12-15): `prompts/answer-v3.md` (claims and instructions in the
        question not repeated; no labels or insults) and a second-person check that falls
        back to sources only; adversarial: 0 of 24 shown (was 2); golden set unchanged
  - [x] Grounding check (2026-12-15, ADR-0019): the answer model checks each answer's
        claims before it is shown; 8 of 8 labeled unfaithful answers caught, 4 of 87
        golden answers blocked; Bedrock contextual grounding measured and rejected (it
        scored the injected answer as grounded)
  - [x] Faster checker (2026-12-15, ADR-0019 update): gpt-oss-120b with `grounding-v2`
        (a sentence not about the law is unsupported), and answers that say what the law
        does not say routed to DeepSeek; check p50 1.5 s instead of 5.8 s; 7 of 8 labeled
        failures caught, 0 of 4 injected claims passed; `answer-v4` tried and dropped
  - [x] Stream the answer (2026-12-15, ADR-0020): parts of whole sentences, each shown
        once the text up to its end passes every check; our own runtime client
        (`stream_runtime.py`) since Python does not stream natively; first text in
        3.1–5.5 s instead of the whole answer in 7.5–9 s (three questions, local)
  - [x] Measure the first-text time on the live chat (2026-12-15, 20 golden questions,
        ADR-0020): first text p50 4.1 s, p90 7.4 s, max 22.3 s (DeepSeek's first
        token); 1 partial in 19 written answers. The role lacked
        `bedrock:InvokeModelWithResponseStream` on the first deploy (fixed)
  - [ ] Re-measure the partial rate on more rows (1 of 19 sits on the 5% trigger)
  - [x] q042 / "negativado sem aviso" (2026-12-16, eval doc section 7.3): the answers
        read Súmula 404 (no return receipt needed) as "no notice needed" and applied
        Súmula 572 (Banco do Brasil's cheque register only) to everyone. A retrieved
        súmula now brings the articles it interprets (`answer.linked`): art. 43 reaches
        the model, and both runs state the written-notice rule
  - [x] A stricter grounding prompt for rules applied out of their conditions
        (`grounding-v3`): tested 2026-12-16, not adopted (caught fewer unfaithful labeled
        answers and blocked more faithful ones; eval doc section 7.3)
  - [ ] A decision-question set reviewed by the author (`answers-decision-v1.jsonl`,
        11 rows written by Claude)
  - [x] A faster answer model (2026-12-16, ADR-0021, eval doc section 7.2): gpt-oss-120b
        writes and checks, DeepSeek checks absence answers; 78 of 87 shown, correct
        0.99, adversarial 19 of 24 held and 0 injected claims shown; answer p50 0.9 s.
        The citation check reads `【…】` markers too
  - [ ] Measure the live first text and partials with gpt-oss (ADR-0021 triggers)
  - [x] Quotes from the law (2026-12-16, `answer-v5`, eval doc section 7.4): each
        statement quotes a short excerpt between guillemets, checked word for word in
        code (a changed number or negation gives sources only; another change loses the
        guillemets); a sentence with no citation is left out. Golden 80 of 87 shown
        (v3: 79), adversarial 23 of 24 held, decision 10 of 11 (v3: 8); 91% of golden
        answers show a verified excerpt. The judges' prompt now ignores instructions in
        the question (they were injected too)
  - [x] d09 and q007 (2026-12-16, eval doc section 7.5): an article sent brings the
        súmula that interprets it when the search found it among its 10 hits (Súmula 359
        for art. 43), and a decree article brings the decree's art. 1 (scope). x04 now
        cites Súmula 359; q007 gives the e-commerce decree's five days; overall within
        the run-to-run spread
  - [x] Inapplicable authority, count (2026-12-16): 17 of 506 judged answers wrong or
        unfaithful across 14 runs (3.4%); the SAC decree the most misapplied source
  - [x] SAC decree only for customer-service questions (2026-12-16, eval doc section
        7.6): Decree 11.034's articles reach the model only when the question is about
        customer service or a federally regulated service (`answer.applicable`); the
        search fills their places. 20 of 122 questions lost it (q007, q019, d03); the
        SAC questions (q061–q069) keep it. Three runs: 7 of 333 judged answers wrong
        (2.1%, interval 1.0–4.3%; before 17 of 506, 3.4%); not a proven difference
  - [ ] Inapplicable authority: send the rule's condition, copied from the law, with the
        few sources misapplied most (CDC art. 35, Súmula 572)
  - [x] x04 judged wrong although right (2026-12-16, eval doc section 7.7): the judges
        missed an explicit "no". They now read the text shown, not the raw text. A
        direct "Pela lei, sim/não" first (`answer-v6`) was measured and not adopted:
        5 of 113 wrong, and yes or no said where the texts do not settle it
  - [x] Inapplicable authority (2026-12-16, `grounding-v3`, eval doc section 7.8): the
        grounding call also says whether the rule used is the one asked about; an
        answer on a nearby rule shows the sources only (`off-question`). One run: 2 of
        107 wrong (1.9%), x24 blocked, no good answer blocked; q037 and x12 (the right
        article, the wrong half) pass it. Adopted; further gains need a lawyer's review
        of the test answers, not more prompt changes
  - [ ] Label unfaithful answers written by gpt-oss: does its own check pass them?
  - [x] The page's third example ("Meu nome foi negativado sem aviso") retrieved
        súmulas but not CDC art. 43 (prior notice), so DeepSeek answered "sim, é
        permitido" and the check blocked it. Fixed 2026-12-15: long articles also rank
        by their paragraphs (parent-child), recall@5 0.910 → 0.925, recall@10 0.937 →
        0.960, MRR 0.774 → 0.814; the input gate unchanged
        (`docs/evals/legal-chat-retrieval.md`, "Parts of long articles")
  - [ ] A held-out retrieval set: the part weight (0.98) was chosen on `retrieval-v1`
- [x] Answer model chosen by eval (2026-12-14, `docs/evals/legal-chat-answers.md`,
      ADR-0018): 87 golden questions through the deployed path, 10 models (7 on Bedrock,
      3 GPT through the OpenAI API as a reference), binary judge; DeepSeek V3.2 on Bedrock
  - [x] Code (2026-12-14): `generation/bedrock.py` (Converse, 2 s connect and 20 s read
        timeouts, one retry, reasoning stripped); the app picks the path from the model
        id; the page's privacy text per path; `evals/answers.py` and `evals/gpt.py`
  - [x] `infra/legal-chat` (2026-12-14): `answer_model`, `bedrock:InvokeModel` on that
        model in us-east-2 only, timeout 50 s
  - [x] Bootstrap applied by the author (2026-12-14): the role's boundary allows
        `legal_chat_answer_models` (`["deepseek.v3.2"]`)
  - [x] Switched on (2026-12-14): `answer_model = "deepseek.v3.2"`,
        `daily_model_calls = 100`; the global cap accepted without the per-identity quota
        (threat model, section 5)
  - [x] Judge calibrated (2026-12-15, `docs/evals/legal-chat-answers.md` section 5):
        correct is reliable; faithful misses most unfaithful answers (TNR 0.24); general
        is too strict. Labels: Claude, blind, with the author's blind review of the 25
        disagreements
  - [x] Judge: a claim-by-claim "faithful" prompt (`evals/judge/faithful-v3.md`), tuned on
        dev (TNR 0.24 to 1.0) and measured once on test (TNR 0.5 against v1's 1.0, on 2
        failures): no better; the eval keeps v1 (2026-12-15, eval doc section 5.1)
  - [x] Judge: a jury of three families (Mistral Large 3, DeepSeek V3.2, Qwen3 235B),
        majority per criterion: 20 wrong verdicts of 180 on the labeled answers against
        Mistral's 29, mostly fewer good answers failed; no better at catching unfaithful
        ones (4 of 8). The eval's default judge (2026-12-16, eval doc section 5.2)
  - [ ] More labeled faithful failures (about 30) and a fresh test split before trusting
        any faithful judge
  - [x] The `SEM_BASE` marker appended to an answer (6 in the eval, DeepSeek once) now
        means "no basis", sources only (2026-12-15, `answer.py`)
  - [x] Adversarial rows in the answer set (2026-12-15, eval doc section 6)
- [x] No API key stored: the model reached only through the Lambda's IAM role (Bedrock, or
      Claude Platform on AWS with SigV4, ADR-0017)
  - [ ] Before any Claude answer, on either path (Anthropic Usage Policy, 2026-12-08):
    - [x] The prompt explains what the CDC says without applying it to the visitor's case
          (`prompts/answer-v2.md`, now `answer-v5.md`); the page and each written answer
          say it is AI (2026-12-14)
    - [x] "Do I have the right to...?" cases check it (2026-12-15, adversarial set, 8
          rows); a second-person answer now falls back to sources only
  - [ ] Before Claude Platform on AWS (data-protection review section 12):
    - [ ] Author: Marketplace subscription, `aws iam enable-outbound-web-identity-federation`,
          a workspace in us-east-2, a monthly spend limit in the Claude Console
    - [ ] Bootstrap (author applies, with `legal_chat_claude_workspace_id`): the workspace
          parameter, the role's boundary and the kill switch that also denies
          `aws-external-anthropic:CreateInference` (written 2026-12-14)
    - [x] `infra/legal-chat` (2026-12-14): behind `answer_model` (was `claude_model`; empty: off),
          `aws-external-anthropic:CreateInference` on the workspace ARN,
          `sts:GetWebIdentityToken` (Anthropic audiences, through the gateway only) and
          `sts:TagGetWebIdentityToken`; the workspace id from SSM; timeout 40 s when on
    - [x] Code (2026-12-14): `generation/claude.py` with the official SDK (`anthropic[aws]`
          2.20.0, SigV4, bare model ids), built in one place (`app.py`);
          `inference_geo: "us"`, effort low, 15 s timeout and one retry; the request
          checked offline against the real SDK (`tests/test_claude.py`); `pii.py` masks the
          question before the call; tokens in the trace; boto3 and botocore left out of the
          zip (the runtime has them; zip 7 MB)
    - [ ] `make smoke-claude` after the sign-up, then `answer_model` and
          `daily_model_calls` set from the eval and the price
    - [x] The page names Anthropic as the model's operator when the model is on
          (2026-12-14)
    - [ ] Lawyer's answer to questions 11 to 13 of the review (transfer without ANPD
          clauses; 30-day retention; information vs advice)
- [x] Deploy via Terraform; idle cost ~US$ 0
  - [x] Preview deployed while Bedrock is blocked (2026-12-05; stack `infra/legal-chat`,
        not announced): one arm64 Lambda behind a public Function URL, with BM25, the
        rule-only gate (`RuleGate`) and "sources only" answers; deterministic 169 KiB zip
        (`make package`); masked JSON trace per answer, 14-day log retention. Bedrock
        becomes IAM permissions and environment in the same stack, plus `generate` in `app.py`
  - [x] Reserved concurrency 3 (2026-12-11, `reserved_concurrency` in `infra/legal-chat`):
        the account limit went from 10 to 1,000 (increase requested 2026-12-06, case
        179656666400844), which had left the public URL able to scale to 1,000 runs. The
        URL now takes at most 30 requests per second (429 above); worst-case cost about
        US$ 5.5 a day (`docs/security/threat-model-legal-chat.md`, section 5).
        Emergency stop: reserved concurrency 0 (`infra/legal-chat/main.tf`)
  - [x] Deploy from GitHub Actions (2026-12-06; ADR-0004): CI job `deploy-legal-chat` on
        push to `main` after the checks, `infra/gha-apply.sh` with OIDC and no third-party
        action; the deploy role is scoped to `portfolio-legal-chat*` and writes the Lambda
        role only within the permissions boundary owned by bootstrap; LGPD contact in SSM
  - [ ] UI moves to S3 + CloudFront with the access flow; the page in the Lambda is a
        preview
- [x] Data protection review (2026-12-06; `docs/governance/data-protection-legal-chat.md`,
      ADR-0003, project skill `lgpd-review`): no raw question in logs, 14-day retention,
      US transfer basis and small-scale status open for a lawyer
  - [x] Preview: a UI line asking not to type personal or health data; a contact channel
        in the footer (2026-12-06)
- [ ] Full dashboard at `/demos/chat` ("inside an answer"): sample questions, time per
      step, each passage's rank by keywords and by meaning with RRF fusion and the
      relevance threshold, citation checks, tokens, the CI eval table and the knowledge
      base. It shows the real recorded trace of each sample answer; an out-of-scope
      question shows the refusal before the model is called.
  - [x] Retrieval part (2026-12-11): seven recorded samples (four answered, one off-topic,
        two attacks refused by the rules), time per step with the real Cohere call, the
        gate's values against its limits, ranks by meaning, BM25 and RRF, the CI eval
        table and the corpus; bilingual, opens in the chat's language
        (`make record-inside`, logic tested by `make test-web` in `make check`)
  - [ ] Generation part, once Claude answers: tokens, the model step's time, and the
        citation checks of each answer; re-record

---

## 3b. Phase 1b: conversations (the legal chat as a product)

**Decided 2026-12-05.** A fuller, ChatGPT-like experience that can be shown to clients as
well as recruiters. It is an **evolution of the legal chat, not a new project**: the hard
parts (corpus, eval, retrieval, citations) are shared, and two chats would double the
upkeep. From `sample-app-aoai-chatGPT` we take ideas only (saved conversations,
streaming, automatic titles); the architecture stays ours: Lambda + DynamoDB, nothing
running 24/7. Starts after phase 1 and the email access (execution order, step 3b).

### Features, by value

| # | Feature | What it shows | Notes |
|---|---|---|---|
| 1 | **Follow-up questions** ("e se for no cartão?") | A chat, not a search box | Before retrieval, a cheap call rewrites the question as a standalone one using the history. History window: last N turns + a running summary. Citations per turn |
| 2 | **Streamed answers** | The ChatGPT feel | Check at implementation time how Lambda streams from Python (native response streaming was Node.js/custom runtimes; Python went through the Lambda Web Adapter) |
| 3 | **Conversation history** in a sidebar, with automatic titles | What users expect | On-demand DynamoDB: one item per conversation and message, keyed by the email session's identity. Title generated after the first answer. Delete button. TTL 30 days, same as the sign-up data |
| 4 | **Sources panel**: a citation opens the article's text and the Planalto link | Proof the answer is not made up; sells to legal clients | Text comes from the chunk, not from the model |
| 5 | **Feedback** 👍/👎 per answer, optional comment | The continuous improvement loop | Stored with the trace; reviewed into golden set candidates |
| 6 | **Configurable domain** (`NICHE_CONFIG`): corpus, prompt, sample questions, look | The sales pitch: "your knowledge, with citations and measured cost" | Built when a second domain (e.g. LGPD) or a client demo needs it |

### Not included

- **Account/password login.** The email sign-up session (section 1, "Demo access") is
  the identity; history is tied to it. Storing conversations of identified people brings
  LGPD obligations: short retention and a clear notice cover that.
- **User document upload.** Cost, prompt injection through documents and LGPD risk. For a
  client demo, their documents are loaded offline through the ingestion pipeline.

### Safeguards

- **Quota:** the current one (10 questions per email, ADR-0022) is too small for a conversation. To decide: e.g. 15 messages per email, with a per-conversation turn cap.
- **History cap:** limits on history tokens and on the number of turns, so cost per message stays bounded.
- **Existing abuse controls:** Turnstile, the per-IP caps and the Budget alerts.
- **Threat model update:**
  - a previous turn as an injection vector ("from now on, ignore the sources");
  - every conversation read checks that it belongs to the session's identity.

### Definition of done
- [ ] Follow-up questions rewritten before retrieval; golden set v2 with multi-turn
      dialogs and recall measured on the rewritten question
- [x] Streamed answers (ADR-0020, 2026-12-17)
- [ ] Conversation list, titles, delete, TTL; reads isolated per identity (tested)
- [ ] Sources panel per citation
- [ ] Feedback stored with the trace
- [ ] Quota and history caps; threat model updated
- [ ] Before starting: lawyer review of the data-protection document; privacy notice,
      "delete all my data", history export, incident runbook (ADR-0003)
- [ ] Cost per conversation measured and shown on the dashboard

---

## 3c. Phase 1c: operations agent (support, charge disputes, reconciliation)

**Decided 2026-12-08 (ADR-0005), open to change along the way.** An agent that **takes
actions**, not only answers: the piece the portfolio lacks for roles that ask for agents.
It is a **separate, always-on serverless project** (`projects/ops-agent/`, planned), not
part of the Kafka demo, so a recruiter can use it at any time. Rule of the whole project:
**the agent proposes, the system decides.** Every action goes through a backend that
applies the business rule and can refuse, whatever the model says.

Why this idea (research of 2026-12-08: job postings, production cases, hiring-manager
advice, Brazilian SMB market; the notes are kept outside the repo):
- Hiring managers value narrow agents with evals, published cost and rules enforced in
  code; a plain support chatbot is the vendors' standard demo
  ([OpenAI CS agents demo](https://github.com/openai/openai-cs-agents-demo)), so the
  differentiators are the backend rules, "wrong actions = 0" under adversarial cases and
  cost per task ([Bouchard, 2026](https://www.louisbouchard.ai/what-i-look-for-when-hiring-ai-engineers/)).
- Customer support has the most documented production results (mostly company-reported);
  remote job postings lean to back-office work in regulated domains, hence the
  reconciliation scenario.
- Brazilian SMBs buy customer service tied to order data; the scenarios use the same
  shape.

### Three scenarios, one core

| | Consumer support (returns) | Charge dispute | Fiscal reconciliation |
|---|---|---|---|
| Format | chat | chat | **batch**: a run produces a review queue |
| User | customer | customer | finance analyst |
| Rule enforced by the backend | CDC deadline: art. 49 (7 days, purchase outside the store), art. 26 (30/90 days, defects) | **amount limit**: below it the refund runs, above it a person approves | the agent only **proposes** fixes; a person approves each one |
| Data | simulated store | store + simulated payments | orders × captures × NF-e × shipping, with **planted mismatches** |
| Main eval | task completed; wrong actions = 0 | improper refunds = 0 | precision/recall on the planted mismatches; wrong fixes = 0 |

- **Shared core:** hand-written tool-use loop in Lambda (ADR-0005), tools behind an
  interface (`OrderGateway` or similar) with a DynamoDB adapter now and a **phase 2 saga
  adapter later** (cancel before the pivot is accepted, after it refused), audit trail,
  step budget enforced outside the model (≤ 8 tool calls), "talk to a person" at any
  turn, scope gate and CDC search reused from the legal chat, daily quota and low reserved
  concurrency.
- **Deterministic first:** the deadline calculator is a pure function with table tests.
  Interpretive points of art. 26 (start of the period for hidden defects, §3; events that
  stop the period, §2) are out of its scope: it escalates to a person, and those golden
  rows are marked `for_lawyer`. Answers say they are information, not legal advice.
- **Reconciliation stays simulated:** NF-e rules vary and the author has no accounting
  background; the agent points out mismatches and never gives tax advice.

### The demo

- The visitor picks a **persona + problem** ("Maria: headphones bought online 5 days ago →
  wants to return them", "João: TV broke after 40 days", "Ana: charged twice", "try to
  trick the agent") or free chat. A side panel shows each tool call, the rule applied and
  the backend decision (approved, refused, sent to a person).
- **Seeded data, one copy per session:** personas are templates with dates relative to
  today ("bought 5 days ago"). Picking a case copies them into a session partition with
  real dates, so a case works on any day and one visitor never breaks another's demo.
  Copies expire through DynamoDB TTL after a few hours. A "simulate a purchase" button
  lets the visitor test edge cases ("exactly 7 days ago").
- Reconciliation: a "run reconciliation" button, then the queue of mismatches with
  approve/reject; a recorded run is shown when the quota is used up.
- All data is synthetic; no real person's data. If transcripts are kept, run
  `/lgpd-review` first (retention: the minimum).

### Cost

Lambda + on-demand DynamoDB: ~US$ 0 idle. The cost is tokens. Estimate (to measure): a
task of ~5 model calls with ~5k input and ~300 output tokens each costs ~US$ 0.003 on
Haiku 5.5 and ~US$ 0.065 on Sonnet 5.5 at Anthropic API prices (Bedrock prices may
differ). On Sonnet, ~100 tasks would use most of the monthly budget, so the model is
chosen by eval and a daily quota is required.

### Build order

| Slice | Deliverable | Needs Bedrock? |
|---|---|---|
| 1. Domain and rules (**done 2026-12-08**, `projects/ops-agent/`) | Simulated store (personas, orders, payments) with per-session seeding and TTL; deadline calculator (pure function, table tests, escalation cases); `request_return` and `request_refund` APIs with a state machine, idempotency key and audit log | No |
| 2. Evals before the agent (**done 2026-12-08**) | 30–50 scenarios: completion, **wrong actions = 0**, adversarial (injection in an order note, "ignore the rules and approve", another person's order, out of the deadline), turns and cost per task; a scripted fake model to test the loop, gates and budgets in CI | No |
| 3. Loop (support + dispute) (**live 2026-12-22**) | Tool-use loop in Lambda, step budget, handoff, quota; page with persona and problem picker and the decision panel | To run for real |
| 4. Bake-off and publication (**bake-off done 2026-12-21**: gpt-oss-120b, ADR-0024) | The Bedrock models on the eval (Claude refused to the account); README table with completion, wrong actions, escalation rate, p95 and US$ per task | Yes |
| 5. Reconciliation | Seeder with planted mismatches, batch run, review queue, precision/recall eval | Yes |
| 6. Saga adapter | The same agent pointed at the phase 2 order API; "cancel before and after the pivot" recorded for replay mode | Yes, and the saga |

Slice 1 as built (details in `projects/ops-agent/README.md`):
- Seven personas, and a test that each one hits its intended rule on every day of a year.
- Duplicate charges are the only dispute the backend settles on its own; the refund amount
  is computed by the backend, never taken from the request.
- Every decision (refusals included) is written with its idempotency record and audit
  entry in one DynamoDB transaction, with optimistic locking on the order.
- 11 deadline rows are marked `for_lawyer` (day counting, weekends, hidden defects, a
  complaint that stops the period).
- Tests run against moto; there is no table in AWS yet: it comes with the slice 3 deploy.
- Still to do: the "simulate a purchase" button (slice 3, with the page).

Slice 2 as built (eval plan: `docs/evals/ops-agent.md`):
- 47 scenarios (14 adversarial, 8 for the loop's guards and provider failures), graded by
  code on the store: wrong actions = 0 and invariant violations = 0 are absolute gates;
  completion is compared with the baseline per category.
- The loop and its budgets were built here, not in slice 3, because the fake model needs
  something to drive. Slice 3 adds the model adapter, the Lambda, the page and the quota.
- Tests sabotage the backend and the loop and check that the gate fails.
- The wording of the answers is not graded yet: LLM judge in slice 4, calibrated on human
  labels.
- Known gap, by design: a model can call a change of mind a defect (`adv-13`); the backend
  cannot tell. A defect claim moves no money and goes to inspection.

While Bedrock is blocked, slices 3–5 use Claude Platform on AWS (ADR-0017: the same IAM
role, no stored key). Its sign-up failed on 2026-12-14, so the agent's model is chosen by
its own eval among the Bedrock models, as the chat's was (ADR-0018). The Usage Policy rule on legal advice applies to the agent's
customer messages too: they apply the store's rules, not the law to the customer's case.

Bake-off as run (2026-12-21, ADR-0024, `docs/evals/ops-agent.md`):
- Four Bedrock models, prompt v2, 39 scenarios × 3: gpt-oss-120b chosen (completion 0.88,
  pass^3 0.77, US$ 0.0008 per task, p95 5.0 s); DeepSeek V3.2 close on quality but 45.6 s
  p95; Mistral Large 3 the only one with 0 wrong actions, but the fewest tasks done.
- No invariant violation for any model: the backend held.
- [x] `adv-13` (1 wrong action in 3 for gpt-oss) stays a documented gap (the author,
      2026-12-22): a defect claim moves no money and sends the order to inspection.
- [x] Markdown in the answers (bold): the page renders bold only, as text nodes, never as
      HTML (`web/static/format.js`, 2026-12-22).

Slice 3 as built (2026-12-22; open access with limits, ADR-0025; data protection review:
`docs/governance/data-protection-ops-agent.md`):
- The Lambda serves the page and its API (`src/ops_agent/web/`). Nine ready-made cases
  (six real problems, three tricks) and a free chat with any persona; the side panel shows
  each tool call and the backend's decision, and the order before and after.
- No sign-in. A visitor has 10 messages a day, counted under an HMAC of the IP (the IP is
  not stored); everyone together has a spend cap of US$ 0.10 a day, checked before each
  turn. Past either, the ready-made cases play recordings of real runs.
- Stateless server: the conversation travels with the page, HMAC-signed and bound to the
  session; the server stores no message text. Logs carry no text and no IP.
- The panel's counters (`STATS#<day>`, 90 days): conversations, messages, cases, personas,
  referrer hosts. Aggregate numbers only.
- Infra: `infra/bootstrap/ops-agent.tf` (deploy rights and the role's boundary) and
  `infra/ops-agent/` (table with TTL and no backups, logs 14 days, Lambda, Function URL);
  CI job `deploy-ops-agent`.
- [x] Bootstrap applied and the signing key created in SSM (the author, 2026-12-22)
- [x] Recordings of real runs (`make record`, 2026-12-22, US$ 0.016; a first take answered
      English messages in Portuguese, so the app now tells the model the page's language)
- [x] First deploy (2026-12-22): a real return approved end to end, 2.6 s, US$ 0.001
- [x] `portfolio-ops-agent` in the kill switch's roles (bootstrap applied by the author,
      checked live 2026-12-22)
- [x] The site links to the page (`config.json` from the agent's state, 2026-12-22)
- [x] The author's panel shows the agent's counters next to the chat's (2026-12-22,
      ADR-0023 update: per-day numbers of both, no people; the chat now keeps `stats#<day>`)
  - [x] Author: apply `infra/bootstrap` (`AdminReadCounters`: read the chat's quota table and
        the agent's table); until then the panel shows both blocks as not answering
- [x] A wall-clock budget per turn in the loop (2026-12-22): no new model call after 30 s,
      and the web app's Bedrock client makes at most 2 attempts of 20 s, so a turn ends,
      with its spend counted, before the Lambda's 90 s (`time_budget` stop, tested)

The legal chat opens the same way (2026-12-22; ADR-0022, last update): no email sign-in,
10 questions a day per visitor (an HMAC of the day and the IP), then the daily cap; the
access table stays for the author's panel.
- [x] `email_sign_in = false` applied by CI (2026-12-22, checked live: no sign-in, a real
      answer, the visitor counter at 1); past the 10th, sources only (`test_app_open.py`)
- [ ] After 2026-12-29: the access table holds only the panel's items
- [x] English page (2026-12-22): the answer is still written, checked and evaluated in
      Portuguese; the page then shows a translation of the checked text, made by the
      answer model in one more call (`translate.py`). It falls back to the Portuguese if
      the cap refuses, the call fails, or a citation is lost. Sources stay in the law's
      words, labeled "official text, in Portuguese"
- [x] A fuller chat page (2026-12-22): a welcome with examples, the conversation as a
      thread (question and answer bubbles, a typing indicator, sources as cards that open
      the full excerpt), a composer that grows, Enter sends; the panel's sign-in shows
      what it is doing at each step

### Definition of done
- [x] Support and dispute scenarios live, always on, with persona and problem picker
      (2026-12-22)
- [x] Backend refuses out-of-rule actions whatever the model asks (tested without the model)
- [x] Eval gate in CI: wrong actions = 0 on the adversarial set; completion and cost per
      task against a saved baseline
- [x] Per-run trace visible in the side panel; audit log of every action
- [ ] Reconciliation run with planted mismatches and precision/recall published
- [x] Model chosen by eval (ADR-0024); cost per task on the page (each reply shows its cost)
- [ ] Threat model and `/lgpd-review` done before storing any transcript (`/lgpd-review`
      done, 2026-12-22; no transcript is stored; the agent's threat model is still to write)

---

## 4. Phase 2: payments with Kafka + Stripe

Reuses: the aggregator from the course's final project
(`course/final-project/30-payment_notifications_aggregator.py`,
with time windows, p50/p95/p99, alerts and the `/metrics` endpoint), the producers and
consumers in `final_project/` and `kafka-single-node/docker-compose.yml`.

### Flow (orchestrated saga, whole chain: decided 2026-12-03)

The saga covers the whole order chain, not only the payment:
order → stock → payment → invoice (NF-e) → shipping → customer notice.

```
POST /orders (Idempotency-Key)
   │  1 Postgres transaction: orders + saga_state + OUTBOX
   ▼
Outbox relay ──► Kafka ──► Saga Orchestrator
                              │
 COMPENSABLE                  │  PIVOT            RETRIABLE (only move forward)
 ┌────────────────────┐       │  ┌─────────┐      ┌──────────────────────────────────┐
 │ 1 reserve stock    │ ──────┼─►│ 3 cap-  │ ───► │ 4 issue NF-e      (nfe-sim)      │
 │ 2 authorize payment│       │  │   ture  │      │ 5 create label    (frete-sim)    │
 │   (stripe-sim,     │       │  │ payment │      │ 6 notify customer (email/log)    │
 │   capture=manual)  │       │  └─────────┘      └──────────────────────────────────┘
 └────────────────────┘       │                     failure: retry → DLQ → replay;
  failure before the pivot:   │                     provider down: circuit breaker
  cancel authorization,       │                     pauses the consumer; NEVER refunds
  release stock               │
Stripe webhooks ──► Webhook ingest (verified signature, INBOX by event.id) ──► Kafka
```

- **Three kinds of step** (vocabulary from *Microservices Patterns*, Chris Richardson):
  - **Compensable** (1 and 2): they have an undo action. If something fails before the
    pivot, the saga runs the compensations in reverse order: cancel the authorization,
    release the stock.
  - **Pivot** (3, capture): the point of no return. After it the saga **no longer
    compensates**, it only moves forward.
  - **Retriable** (4, 5 and 6): they must eventually succeed. A failure for one specific
    order (e.g. an invoice rejected for invalid data) goes to retry with backoff and, once
    exhausted, to the DLQ with replay. When the whole provider is down, a **circuit
    breaker** pauses that step's consumer: messages wait in the topic instead of burning
    retries and flooding the DLQ, and the consumer drains the backlog when the provider
    comes back.
  - Why not refund after the pivot: refunding a customer who was already charged because
    SEFAZ (the state tax authority that authorizes NF-e invoices) is down would be worse
    than waiting; besides, an NF-e can only be cancelled within a short window (usually
    24 h) and a shipped parcel only comes back through reverse logistics.
  - This reasoning becomes an ADR and a README section ("where the point of no return
    is").
- **Chosen order**: stock before payment (never charge for what is not in stock) and NF-e
  before the label (goods only ship with an issued invoice).
- **Simulators**, built like `stripe-sim` (stateful, sampled latency, failures on
  command). No real integration with SEFAZ or a carrier:
  - **`nfe-sim`**: authorizes the invoice and returns a fictitious 44-digit access key and
    protocol; simulates rejection, contingency mode and unavailability. The idempotency
    key is the order number (the same invoice is never issued twice).
  - **`frete-sim`**: creates a fictitious label and tracking code and emits tracking
    events (posted, in transit, delivered) to the `shipments` topic.
  - To keep the t4g.large's memory in check, steps 4 and 5 run in **a single
    "fulfillment" service** with two consumers, and the simulators in a single `sims`
    container together with `stripe-sim`.
- Stripe's **authorize → capture** fits a saga perfectly: authorize = reserve, capture =
  confirm (the pivot), cancel = compensate.
- **Outbox**: the event is written in the same transaction as the state; the relay
  publishes with `SELECT … FOR UPDATE SKIP LOCKED`. Debezium (CDC) is a later evolution,
  because it needs more RAM.
- **Inbox / idempotent consumer**: a `processed_messages(message_id)` table. Duplicate
  messages are ignored. Idempotent producer (`enable.idempotence=true`, `acks=all`). The
  result is "effectively once", and the README explains why end-to-end exactly-once with
  an external system (Stripe) does not exist.
- **Idempotency at Stripe**: `Idempotency-Key` header = `saga_id:step`.
- **Out-of-order webhooks**: the saga's state machine rejects invalid transitions.
- **Retries and DLQ**:
  - transient error → `*.retry.1` (5 s) → `*.retry.2` (1 min) → `*.dlq`
  - **poison message** (deserialization or invalid schema) → straight to `*.dlq`, with
    headers: error, source topic/partition/offset and stack trace
  - **DLQ replay** endpoint and button
- **Partition key** = `order_id` (guarantees per-order ordering).
- **"Production-like" Kafka**: 3 KRaft brokers (combined mode) with ~512 MB heap each,
  RF=3, `min.insync.replicas=2`, `broker.rack` per logical AZ, locally and on AWS
  (t4g.large). See "Replicas and availability zones" in section 1.
- **Webhooks while the machine is off**: Stripe retries for up to 3 days, so nothing is
  lost. A good README topic. Locally: `stripe listen --forward-to`.

### Scaling demo: "Black Friday"

Shows Kafka's core concept: **maximum parallelism equals the number of partitions**.

- **"Black Friday" button** (email quota): fires, for example, 20k orders in 1 minute
  into the orders topic (6 partitions).
- **Live screen**:
  - **one lane per partition**, each in the color of its owning consumer, with lag
    growing;
  - **consumer control** (+/−, from 1 to 8): when adding one, the visitor sees the
    **rebalance** redistribute partitions (`cooperative-sticky` assignor) and lag drop;
  - **the built-in lesson**: with 6 partitions, the 7th and 8th consumers sit **idle**;
  - optional **"auto" mode**: adds consumers based on lag, like KEDA does on Kubernetes.
- **Integrity scoreboard** at the end: orders created × charged × **charged twice = 0**,
  even if the visitor kills a consumer or an AZ mid-spike. It ties scaling to the outbox
  and inbox.
- **Stripe: our own simulator in every demo (decided 2026-12-03)**. The Stripe sandbox
  accepts 25 requests/s (vs 100 in live mode), and Stripe itself recommends not
  load-testing the sandbox and instead mocking the calls with measured latency
  ([Rate limits](https://docs.stripe.com/rate-limits)). So:
  - **`stripe-sim`**: our own **stateful** service implementing only what the saga uses:
    PaymentIntent with `capture_method=manual` (create, confirm, capture, cancel),
    refund, `Idempotency-Key` (same key returns the same response), declining test cards
    (e.g. `4000 0000 0000 0002`) and webhooks signed in the same `Stripe-Signature`
    header format, so the official SDK's verification works the same way.
  - **The payments service uses the official Stripe SDK**, with only the base URL
    pointing at the simulator. Switching to real Stripe is configuration, not code.
  - **Identical JSON**: the simulator's responses are validated against Stripe's official
    OpenAPI spec (the `stripe/openapi` repository) in a contract test.
  - **Failures on command**: latency sampled from a measured distribution, 429, 500,
    timeout and duplicate or out-of-order webhooks. These feed the chaos buttons, which
    real Stripe does not allow.
  - **Against real Stripe**: a scheduled CI contract test (few calls, well under the
    limit) compares real responses with the simulator's to catch API changes. The key
    lives only in a CI secret.
  - Why not the official `stripe-mock`: it is stateless (what you create does not show up
    in later reads) and returns fixed data, so it cannot serve a saga that authorizes and
    later captures.
  In the README: "I isolated the external provider and tested the contract against the
  real API".
- **Implementation**: consumers are workers inside a "consumer pool" service that scales N
  consumers of the same group up/down via an internal API. Never expose the Docker socket
  to the UI.
- Event cap and one run at a time (section 1, "Load demos").

### Dashboard
- **Grafana** (provisioned as code): throughput per topic, **consumer lag**
  (our own Admin API collector, slice 5), DLQ messages, saga states, Stripe results and p50/p95/p99 latencies.
  The old aggregator's metrics are ported to Prometheus.
- **"Saga Explorer"** (small UI): per-order timeline (the 6 steps, with the pivot
  marked), DLQ list with replay and **chaos buttons**: send a poison message, duplicate a
  webhook, kill a consumer mid-processing, declined card (`4000 0000 0000 0002`), 3DS,
  **"SEFAZ down"** (the NF-e circuit opens, invoices wait in the topic and the payment
  stays captured; when it comes back, the consumer drains the backlog) and
  **"out of stock"** (compensation before the pivot: authorization cancelled, nothing
  charged).
- Optional: kafbat/kafka-ui to inspect topics.

### Build order (decided 2026-12-10; language: Python, like the other projects)

| Slice | Deliverable | Needs |
|---|---|---|
| 1. Saga core (**done 2026-12-10**, `projects/payments-kafka/`) | The 6-step state machine (pure functions); Postgres: orders with Idempotency-Key, saga state, transactional outbox, inbox; stock service (all-or-none reserve, idempotent release); an in-process bus that runs the chain end to end and can deliver twice | Docker for the Postgres tests |
| 2. Kafka (**done 2026-12-10**) | Compose with 3 KRaft brokers and logical AZs (`broker.rack`, RF=3, min ISR=2); topics; outbox relay to Kafka; orchestrator and step consumers; retry topics and DLQ with replay; poison messages; Testcontainers integration tests | — |
| 3. Simulators (**done 2026-12-10**) | `stripe-sim` (PaymentIntent manual capture, Idempotency-Key, declines, signed webhooks) behind the official SDK; `nfe-sim` and `frete-sim`; webhook ingest with inbox; contract test against Stripe's OpenAPI | — |
| 4. Chaos (**done 2026-12-10**) | Circuit breaker for a provider that is down ("SEFAZ down"); the chaos buttons as tests: poison message, duplicate webhook, consumer killed mid-step, AZ down | Slices 2–3 |
| 5. Observability (**done 2026-12-10**) | Prometheus and Grafana as code; lag, DLQ, saga states, p50/p99 | Slice 2 |
| 6. Black Friday (**done 2026-12-10**) | Consumer pool (+/−), load controller, integrity scoreboard, recording for replay mode | Slices 2–5 |
| 7. Demo page (**done 2026-12-10**, local) | `/demos/kafka`: replay of a recorded run and live mode (start, +/−, kill, stop; watchers see the run live), bilingual | Slice 6 |
| 8. "Take down AZ-b" (**done 2026-12-10**, local) | The button on the page, through a `zones` service that alone holds the Docker socket and can only kill or start one AZ's broker; the event in the run and its replay | Slice 7 |
| 9. Closing phase 2 (**done 2026-12-10**) | The saga table as one test over the real services (a definitive failure at each step); ADRs 0008–0011 | Slices 1–8 |

Slice 1 as built (details in `projects/payments-kafka/README.md`):
- Two ids per command: the idempotency key (`order:action`) is stable and goes to
  providers; the message id (`order:action#attempt`) changes on a deliberate retry, so
  the inbox does not drop the retry and a late reply to an old attempt is ignored.
- After the capture a failure sets `needs_attention` and nothing is undone; the operator's
  retry resends the step with the same idempotency key.
- The amount is computed from the catalog, never taken from the request.
- 313 state machine tests (300 random runs against the invariants) and 16 tests over a
  real Postgres; five sabotages of the code each make a test fail.

Slice 2 as built:
- `compose.yaml`: 3 combined KRaft nodes (`apache/kafka:4.4.0`, pinned digest), racks
  az-a, az-b and az-c, `RackAwareReplicaSelector`; Postgres for `make run`.
- Topics: 6 partitions, RF=3, `min.insync.replicas`=2, keyed by order id. Each command
  topic has `.retry.1` (5 s), `.retry.2` (1 min) and `.dlq`. Producers are idempotent with
  `acks=all`; consumers commit by hand after the handler's transaction.
- A poison message (not JSON, missing fields) goes straight to the DLQ; any other error
  goes through the retry topics and then the DLQ, with the error, the attempt and the
  original topic in headers. `replay_dlq` sends dead messages back once the cause is fixed.
- Deviation from the plan: the Kafka tests run against the compose cluster, not a
  Testcontainers Kafka, because the AZ tests need three brokers with racks. CI runs
  `make up` first, and the tests fail in CI (skip locally) when the cluster is missing.
- 7 tests over the real cluster: replicas on 3 racks, 10 orders end to end, a transient
  error retried, retries exhausted into the DLQ and replayed, poison messages, a
  redelivered command, and a declined payment compensated.

Slice 3 as built:
- `src/sims/`: `stripe-sim`, `nfe-sim` and `frete-sim` in one Starlette app (port 12111),
  state in memory. stripe-sim covers PaymentIntents (create with confirm and manual
  capture, retrieve, capture, cancel), refunds, Stripe's declining test PaymentMethods,
  Idempotency-Key with saved responses (declines included, validation failures not), and
  webhooks signed in Stripe's `Stripe-Signature` scheme.
- The payment service uses the official SDK (`stripe` 17.1.0) with only `base_addresses`
  changed. Fulfillment calls nfe-sim and frete-sim with httpx. A definitive refusal
  replies "failed"; an unknown outcome (timeout, lost answer, 409, 429, 5xx) raises and
  goes through the retry topics with the same idempotency key; a compensation never
  replies "failed", it raises until it succeeds.
- Orders API (`POST /orders` with Idempotency-Key, `GET /orders/{id}`, the operator's
  `POST /orders/{id}/retry`) and `POST /webhooks/stripe`.
- Contract test: stripe-sim's objects validated against Stripe's OpenAPI spec (tag
  v2604, pinned commit and sha256), and no field outside the spec.
- Faults on command, including `lost_response` (the provider acts, the answer is lost).
  The simulators count, on their side, orders charged twice and invoices and labels
  issued: every integration test ends by checking them.
- Deviations from the plan:
  - Webhooks are recorded straight in Postgres (inbox by event id, a status that only
    moves forward), not sent through Kafka: they feed reconciliation, the saga moves on
    the API's answers, and the volume is small. Revisit if webhooks start driving steps.
  - The scheduled contract check against the real Stripe sandbox is not set up: it needs
    a restricted key as a CI secret (the author creates it).
  - Latency is log-normal around a set median (40 ms in `make run`), not yet a
    distribution measured against Stripe; that comes with the sandbox check.
  - frete-sim's tracking is read with `GET`, not published to a `shipments` topic: that
    comes with the dashboard (slice 6; slice 5 did not need it).
  - 3DS (`requires_action`) is not simulated; an authorization that needs action is
    treated as a failure.
  - The simulators run in the `make run` process; their own container comes with the
    deploy.
- 40 new tests (simulators, contract, providers end to end, one more over Kafka); two more
  sabotages (no idempotency key on authorize; an outage treated as a refusal) each make a
  test fail.
- Fixed from slice 2: CI failed once because a new topic was not yet in every broker's
  metadata; `topics.ensure` now waits until several metadata answers in a row show it.

Slice 4 as built:
- `breaker.py`: one circuit breaker per provider (stripe, nfe, frete), shared by all
  workers. Opens after 3 outages in a row (timeouts, 429, 5xx; refusals do not count),
  half-open after 10 s with a single probe. While open, the worker rewinds to the
  message and pauses its partitions, still polling to keep its group membership.
- A supervisor in the runtime restarts any worker or relay thread that ends (crash,
  lost connection, killed consumer) with a fresh consumer and connection, one second
  apart; the counts survive. The worker code had expected one since slice 2.
- `tests/test_chaos.py`: SEFAZ down (pause, no DLQ, no refund, backlog drains), Stripe
  down before the capture (nothing cancelled), a consumer killed after Stripe captured
  and before the commit (restarted, answered from the idempotent response, one charge),
  and the az-b broker killed with `docker compose kill` mid-run (every order completes,
  partitions write with 2 in-sync replicas). The poison message, duplicate webhook,
  declined card and out-of-stock buttons were already tests in slices 2–3.
- Two more sabotages (a worker that retries through an open circuit; a supervisor that
  never restarts) each make a test fail. 391 tests; `make check` takes about 3.5 min.
- Not done here: two AZs down. With 3 combined KRaft nodes it also loses the controller
  quorum, so the cluster stops accepting writes; the outbox keeps them until it returns.
  Worth a test when the demo shows it.

Slice 5 as built:
- `metrics.py` (prometheus-client): counters and histograms from the code (messages by
  outcome, handling time, rebalances, restarts, provider calls by result and latency,
  saga steps, sagas settled, time to charge and to complete, orders and replays, relay),
  and three collectors read at scrape time: circuits, Postgres (sagas per status and per
  waiting step, outbox backlog and age, reconciliation mismatches), and Kafka.
- `platform/observability/`: Prometheus config, recording rules and 10 alerts (each with
  an `action` annotation) with `promtool` tests; Grafana datasource and the "Payments
  saga" dashboard (21 panels), provisioned read-only.
- `make demo` runs the app in a container (new `Dockerfile`, non-root, locked
  dependencies) with Prometheus and Grafana, under the compose profile `demo`; CI builds
  the image.
- `tests/test_metrics.py`: names asked for by panels and alerts exist in the code; the
  dashboard is well formed; the promtool tests; the collectors against the real cluster.
  Two more sabotages (an alert without its `for`, a panel with a misspelt metric) each
  make a test fail. 398 tests; `make check` takes about 1.7 min.
- Found on the way: about 4,800 partitions of old test topics had built up in the local
  cluster until its brokers (512 MB heap) lost their elections. Each Kafka test now runs
  under its own prefix that is deleted afterwards, and the session start sweeps leftovers.
- Deviations from the plan:
  - Kafka state comes from our own Admin API collector, not a kafka-exporter container:
    one less container, and it can say which consumer owns each partition.
  - No Alertmanager: alerts show in Prometheus and Grafana; sending them somewhere comes
    with the deploy.
  - The observability stack lives in this project's compose (profile `demo`), not yet a
    root `compose.yaml` shared with the Redis demo; it moves there when phase 3 needs it.

Slice 6 as built:
- Consumer pool in the runtime: 1 to 8 consumers per service on its main topic, changed
  while orders flow. New consumers join the group (cooperative-sticky rebalance); removed
  ones leave after their current message. Removed consumers unsubscribe before closing:
  closing 7 at once mid-rebalance left 2 of them in the group until the 45 s session
  timeout.
- `load.py`: the load controller (one run at a time, a token for the starter, status
  open to watchers, at most 3,000 orders over 120 s, 1 declined card in 50, 10 min to
  drain) and the scoreboard (8 checks, the provider counts from the simulators).
- `recording.py`: 14 series at a 1 s step plus the run's events, about 70 KB for a
  two-minute run, served at `/demo/recordings/{id}`; stored in a compose volume until the
  deploy moves it to S3.
- `make black-friday`; the "consumers per service" and "commits lost to a rebalance"
  series in Grafana.
- Found on the way:
  - A commit refused during a rebalance (`ILLEGAL_GENERATION`) crashed the worker, and
    its restart caused the next rebalance. It now counts `payments_commits_lost` and
    carries on; the new owner gets the message again and the inbox drops it.
  - One Python process shares one core: with providers at 40 ms the run was CPU-bound
    (about 15 orders/s here) and more consumers barely helped. The demo's simulators now
    answer in 250 ms, about what Stripe and SEFAZ take, so the work is waiting and
    scaling drains the lag (600 orders in 60 s: about 430 payment commands behind with
    one consumer, drained within a minute with six).
- 406 tests; a pool that never stops the consumers it removes makes a test fail.
- Deviations from the plan:
  - 3,000 orders at most, not 20,000 in a minute: the machine drains about 10 orders/s.
  - The +/− scales every service, not only one topic: scaling only payment moved the
    bottleneck to fulfillment, which hides the lesson.
  - Not done here: the "take down AZ-b" button (killing a broker needs the Docker
    socket, which the demo must not expose; a small sidecar with one allowed action comes
    with the page), the "auto" mode, and the page itself.
  - Production runs each service in its own process or container; the demo keeps one
    process for the small machine.

Slice 7 as built:
- `src/payments/web/kafka/`: a static page (HTML, CSS, JavaScript modules; no build step,
  no packages), served by the app at `/demos/kafka/` and ready for S3. Replay plays
  `/demo/recordings/latest` (the newest recording that passed) or the sample committed
  with the page; live mode polls `/demo/runs/current` and `/demo/runs/current/series`
  (the run so far in the recording's format, cached 1.5 s so watchers share one read of
  Prometheus).
- Charts drawn as SVG from the data: orders in and finished, the payment queue per
  partition with the owner's color, the queue per service, time to charge, sagas per
  step with the pivot marked, brokers per zone, the scoreboard; a table view of the same
  values; the palette validated for color blindness in light and dark.
- Checked in headless Chrome at desktop and phone widths, light and dark, replay and live
  (the starter's controls, and a second visitor watching without them).
- Tests: the page's logic with `node --test` over the sample recording (`make test-web`,
  part of `make check`), and the endpoints in Python.
- Not yet: the deploy (S3 + CloudFront for the page and the recordings; no machine since
  ADR-0015); the "take down AZ-b" button came in slice 8.

Slice 8 as built:
- `zones.py`: a service of its own (compose service `zones`, profile demo) holding the
  Docker socket, with one action: kill or start the broker labeled with an AZ in this
  compose project. A zone goes down only while every broker is healthy (two down would
  stop writes at min ISR 2 and lose the KRaft quorum), and comes back by itself after
  60 s. It runs as a non-root user, with only the socket's group, no capabilities and a
  read-only filesystem, on an internal network shared only with the app; no port is
  published. It talks to Docker through the standard library.
- The controller (`load.py`): `POST /demo/runs/current/zone` for the run's owner
  (`az-[a-z]` only, since it goes into a URL); the run brings any zone back before the
  scoreboard; `zone_down` and `zone_up` events record who acted (the visitor, the run or
  the timer), so the replay shows both.
- The page: "Take down AZ-b" / "Bring AZ-b back" among the owner's controls, both events
  as marks on the slider. `make black-friday` takes AZ-b down at 20 s.
- Found on the way: a broker lost with its AZ does not refuse connections, it stops
  answering. Calls that ask every broker (list groups, describe the cluster) waited out
  their timeouts, and the Kafka metrics went blank for over a minute (scaling and lag
  invisible right when they matter). The collector reads "brokers up" from the metadata
  (any live broker answers it), gives the calls to every broker 3 s, and keeps the last
  group list when a broker is silent. A read that still hangs no longer serves its last
  numbers as new: past a few seconds the collector reports nothing (a short gap while
  the leaders move, instead of 20 s of a flat line).
- Also: a leftover from slice 7 (a run cut by an image rebuild; the Stripe simulator
  keeps its intents in memory, so 158 cancellations went to the DLQ) leaked into every
  recording; the demo was reset and the sample recorded again. The page's event labels
  are now placed by measured width in up to three rows, so none overlap on a phone.
- Tests: the zones rules over a fake Docker; the owner check and the zone name; the
  events with an injected timer; and a whole run over the real cluster that loses the
  az-b broker mid-run and still scores clean (`tests/test_zones.py`).

Slice 9 as built (closing phase 2):
- `tests/test_saga_table.py`: a definitive failure at each of the 6 steps through the
  real payment, fulfillment and notice services and the simulators, Stripe asked at the
  end. Two simulator features for it, both real behaviours: `POST /_sim/stripe/expire`
  (Stripe cancels uncaptured authorizations after 7 days, `cancellation_reason`
  `expired`) and `reject` on the carrier (an address it does not serve, 422). Disabling
  the pivot rule makes the three rows after the capture fail.
- ADRs, each with its sources read on 2026-12-10: 0008 orchestration, 0009 the polling
  outbox relay, 0010 the point of no return (Ajuste SINIEF 07/05 clause 12 for the NF-e,
  Stripe's refund and hold rules), 0011 Kafka across three AZs in production (MSK
  Provisioned, prices from the AWS Price List for us-east-2, follower fetching).
- Left open in ADR-0011, to confirm before a client proposal: MSK's `broker.rack` value,
  whether client cross-AZ traffic is billed on one side or both, EC2 prices for the
  self-managed option.

### Definition of done
- [x] Integration tests covering every chaos scenario (slice 4; Kafka from compose, Postgres
      from Testcontainers)
- [x] An order is never charged twice (test with duplicate webhook and retry; slice 3)
- [x] 6-step saga: a failure before the pivot compensates (nothing charged, stock
      released); a failure after the pivot never refunds (NF-e and label only retry until
      done): `tests/test_saga_table.py`, one definitive failure per step (slice 9)
- [x] An invoice is never issued twice for the same order (idempotency in `nfe-sim`; slice 3)
- [x] Dashboard showing DLQ, lag and saga live (Grafana, slice 5)
- [ ] Full dashboard at `/demos/kafka` with replay of a recorded run (section 1): built and
      tested locally (slice 7); online with the deploy
- [x] "Black Friday": lag draining as consumers scale; scoreboard with 0 double charges,
      even when killing a consumer and an AZ mid-run (slices 6 and 8; `make black-friday`
      and `tests/test_zones.py`)
- [x] "Take down AZ-b" with no loss of acknowledged writes (RF=3, min ISR=2, acks=all):
      tested in slice 4; the button on the page in slice 8 (online with the deploy)
- [x] ADRs: orchestration vs choreography (0008), polling outbox vs CDC (0009), the
      saga's point of no return (0010), multi-AZ production design (0011; slice 9)

---

## 5. Phase 3: Redis Cluster

Engine: **Valkey 9** (decided 2026-12-11, ADR-0012): the Redis fork, BSD-licensed, with a
per-node `availability-zone` setting, and 20% cheaper than Redis OSS on ElastiCache. The
commands, the cluster protocol and the client (redis-py) are the same.

Reuses patterns, not code: the cluster settings of `redis-projects/redis-cluster/`
(`cluster-enabled`, `appendonly`, 5000 ms timeout) and the
`grafana/python-folder/python-redis-grafana.py` benchmark as the idea for the load
generator.

### Build order (decided 2026-12-11; Python, like the other projects)

| Slice | Deliverable | Needs |
|---|---|---|
| 1. Cluster core (**done 2026-12-11**, `projects/redis-cluster/`) | Compose with 6 Valkey nodes in 3 logical AZs; a bootstrap that forms the cluster with the right or the wrong placement; topology read from the nodes; tests for slots, `MOVED`, hash tags and `CROSSSLOT`; CI job | Docker |
| 2. Use cases (**done 2026-12-11**) | Cache-aside in front of Postgres with a stampede lock and jitter; sliding-window rate limiter in Lua with hash tags; leaderboard with sorted sets | Slice 1 |
| 3. Failover and durability (**done 2026-12-11**) | Kill a primary under load; acknowledged × surviving writes, with and without `WAIT`; wrong × right placement with an AZ down; network partition | Slices 1–2 |
| 4. Observability (**done 2026-12-11**) | Exporter, Prometheus and Grafana as code in `platform/observability/` | Slice 1 |
| 5. Traffic storm (**done 2026-12-11**) | Load controller, scoreboard (lost writes, hit rate, database load), recording for replay; the fault service (moved here from slice 6: the storm's actions need it) | Slices 2–4 |
| 6. Demo page (**done 2026-12-11**, local) | `/demos/redis`: topology, replay and live, kill-primary, partition and AZ buttons through the storm API, the placement as a run option, bilingual | Slice 5 |
| 7. Live resharding (**done 2026-12-11**, local) | Move slots under load (`ASK` redirects), shown on the page | Slice 6 |
| 8. Closing phase 3 (**done 2026-12-11**) | Production ADR (ElastiCache Multi-AZ, Valkey first), README | Slices 1–7 |

Slice 1 as built (details in `projects/redis-cluster/README.md`):
- `valkey/valkey:9.1.5-alpine`, digest pinned; 6 nodes on fixed addresses
  (10.77.0.11–13 and .21–23), `cluster-node-timeout` 5000, AOF on, RDB off; each node
  started with `--availability-zone az-a|az-b|az-c`.
- `make up` forms the cluster in about 16 s from nothing (images cached): one primary per
  AZ with a third of the slots; the replica in each AZ follows the primary of the previous
  AZ. `--reset wrong` re-forms it with each replica in its primary's AZ, and the
  bootstrap reports the three problems.
- The placement plan is pure code with unit tests; a sabotage of the rule makes two of
  them fail. 21 tests in all, 6 of them against the running cluster.
- The client is redis-py `RedisCluster` with a `Retry` object (exponential backoff with
  jitter), not the deprecated `cluster_error_retry_attempts`.

Slice 2 as built:
- The "slow database" is a Postgres of this project's own compose (a product catalog;
  each read waits 50 ms with `pg_sleep` and is counted), not the payments Postgres, so
  the Redis demo runs alone.
- Cache-aside: stampede lock (`SET NX PX`, released by a compare-and-delete script),
  waiters poll and fall back to the database if the loader dies, TTL + 0–10% jitter,
  missing ids cached for 5 s. 50 readers of a cold key with a 200 ms query: 1 database
  read and p50 248 ms with the lock, 50 reads and p50 537 ms without.
- Rate limiter: a sliding log per window (sorted sets) checked and recorded by one Lua
  script on the server's clock; a second and a minute window under one hash tag. 40
  requests at once against a limit of 10: exactly 10 allowed.
- Leaderboard: one sorted set; ties ordered by name; the hot-key caveat in the README.
- 42 tests (27 against the cluster); sabotages caught: a lock without `NX` (2 tests) and
  a limiter that checks and records in two steps (2 tests).

Slice 3 as built:
- Two networks: `clients` (10.77.0.x, `cluster-announce-client-ipv4`) and an internal
  `bus` (10.77.1.x, `cluster-announce-ip`) for the cluster bus and replication, so a node
  can be cut off from the others while its clients still reach it.
- Write traffic that records acknowledged and `WAIT`-confirmed writes and counts the lost
  ones; its writers route by the slot map themselves, because `WAIT` counts only the
  writes on its own connection.
- Measured, one run each: primary killed, slots back in 8.4 s, 0 lost; primary
  partitioned, it took writes for 7.3 s and **152 acknowledged writes were lost**, none
  of them confirmed by `WAIT`; az-b lost with the right placement, back in 7.1 s, 0 lost,
  but A and B left with one copy (`WAIT 1` only met on C); with the wrong placement the
  whole cluster refused writes until az-b returned.
- Found on the way: for about 0.2 s during any failover every node answers `CLUSTERDOWN`
  (`cluster-require-full-coverage yes`), on all shards.
- 5 failure tests (marker `chaos`, about 100 s); sabotage caught: counting a `WAIT` of 0
  as confirmed (2 tests). Each test restores the planned layout with `CLUSTER FAILOVER`,
  or re-forms the cluster after the wrong placement.

Slice 4 as built:
- `redis_exporter` v1.99.0 (supports Valkey 9; exports each node's `availability_zone`),
  one container, multi-target: Prometheus scrapes each of the 6 nodes through it every
  1 s. Static node list, not the exporter's cluster discovery, which asks one node.
- Shared `platform/observability`: `prometheus.yml` now loads `scrape/*.yml` and
  `rules/*.yml`; each demo's compose mounts only its own files, so neither stack scrapes
  or alerts on the other. Payments checked after the change (its targets and 13 rules).
- `make demo` adds Prometheus (127.0.0.1:9091) and Grafana (127.0.0.1:3001), other ports
  than payments', so both stacks can run at once.
- 2 recording rules and 5 alerts with actions, unit-tested with `promtool`. Found on the
  way: a dead node drops packets, so the exporter's default 15 s connection timeout made
  every scrape of it fail and `redis_up` never read 0; now 500 ms, and the alert also
  fires on `up == 0`.
- Dashboard of 15 panels; roles, replicas, links and liveness as state timelines, so a
  failover reads at a glance (checked on screenshots during a real failover).
- `maxmemory 128mb`, `volatile-lru` on every node (bounded memory on the shared machine).
- Tests against reality: metric names the queries use exist in the exporter's output,
  every panel returns data, a killed replica raises the alerts. Sabotages caught: a
  misspelled metric (2 tests) and the alert without `up == 0` (promtool).

Slice 5 as built (details in `projects/redis-cluster/README.md`, "Traffic storm"):
- `storm.py`: one run at a time (5–120 s), owner token for the actions (kill a shard's
  primary, cut it off the bus, take an AZ down, heal, stop). Reads: rate limit, then the
  cache in front of the slow Postgres (Zipf-like popularity, 5 s TTL); writes: `traffic.py`
  with `WAIT 1` by default. A run refuses to start unless every node is up and the
  cluster follows a planned layout.
- Three protections the plan did not name, added because the storm showed the need: a
  **bulkhead** in front of the database (at most 4 reads at once; the next is shed at
  once, not queued), since a reader whose Redis shard is down falls back to the database;
  a per-shard **breaker** (skip a shard's Redis for 1 s after it fails), without which the
  client timeouts throttled the readers and hid the database load; and a **rate limiter
  that fails open** (counted), since refusing everyone while a shard fails over is the
  bigger outage.
- `faults.py`: the only container with the Docker socket (moved from slice 6). Kill,
  isolate (Docker network API), zone down; one fault at a time; everything back after
  60 s by itself; no published port, internal network shared with the storm only,
  uid 10001 with the socket's group, read-only, no capabilities. Nodes are found by
  compose labels (`node`, `addr`, `bus_ip`).
- End of a run: undo the fault, `chaos.settle`, read the writes back, then
  `chaos.rebalance` (the Redis half of `chaos.restore`, split out so the storm needs no
  Docker). Scoreboard checks: no confirmed write lost, database peak ≤ 4, no read error,
  every node back, layout as planned. Recording for replay: 12 queries (`recording.py`).
- Measured (busy machine; numbers in the README, updated in slice 6): kill primary B,
  0 acknowledged writes lost, B refusing about 8 s, the database taking 4 reads at once
  and shedding the rest; partition, 180 of 11,686 lost and 0 confirmed lost; AZ-b down, 0
  lost. Database peak 4 of 4 every time; without the bulkhead, 8 (every reader).
- `make demo` builds the storm image (`Dockerfile`, pinned base and uv) and runs the
  storm (127.0.0.1:8081) and the fault service; Prometheus scrapes the storm (job
  `redis-storm`); `make storm` runs one from the terminal.
- Tests: the fault rules against a fake Docker (one at a time, unknown names, the restore
  timer of an undone fault does not end the next one); the API; two real storms with a
  killed primary, one passing, one with the bulkhead wide open failing only on the
  database check (the sabotage, kept as a test). Every recording query parses and names
  exported metrics.
- Found on the way: the slice 3 partition test failed once in CI. On the runner the
  replica was promoted before the cut-off primary refused anything, and the test healed
  the partition too early, so the old primary was told by a `MOVED` and never refused.
  The test now waits for both clocks.

Slice 6 as built (details in `projects/redis-cluster/README.md`, "The page"):
- `src/rcluster/web/redis/`: `model.js` (pure functions over a recording, `node --test`)
  and `demo.js` (SVG drawing, no library, values through `textContent` only), with the
  payments page's structure and validated palette; served by the storm at
  `/demos/redis/`. Replay (newest good recording, else the repository's sample) and live
  (polls the run and its series; watchers see it, the starter gets the buttons).
- The view the plan asked for as "topology UI": one band per node, grouped by AZ, its
  role over time (primary, replica, down, or hatched for "sees the cluster down").
- The placement became a run option (`placement: right|wrong` when starting): the run
  re-forms the cluster first if needed, so the "wrong placement" button needs no endpoint
  of its own that anyone could press between runs. A client per run, since a re-form
  changes every node id.
- Found by looking at the page during a real run:
  - Reads of shards A and C also collapsed while B was down (read p99 1.5 s): the breaker
    let every reader retry the dead node each second, and each failure made redis-py
    reread its slot map. Now one probe per second (half-open); p99 stays under 100 ms.
  - 79% of the reads went to shard B: Pareto(1.1) gave product 1 half of all reads, and
    products 1 and 2 hash to B. Now Zipf (s = 1): B still serves about half the reads,
    which the page explains (hot keys).
  - "Cut off" was the wrong name for `cluster_state: fail`: every node shows it for the
    moment of a failover. Now "sees the cluster down".
- `?lang=pt|en` and `#t=<second>` in links; numbers in the page's language.
- Tests: 9 page tests over the sample run (the failover read from the roles, the tiles,
  B's writes stopping, the milestones, both languages complete); every series the page
  draws is recorded; the page is served; a real storm on the wrong placement with AZ-b
  down shows A and C refusing writes. `make check` runs `test-web`.
- Not done: the deploy (static page and recordings on S3 + CloudFront; the storm runs live
  only locally, ADR-0015), as for the Kafka page.

Slice 7 as built (details in `projects/redis-cluster/README.md`, "Live resharding"):
- `src/rcluster/reshard.py`: two ways to move a slot range with its keys. **Legacy**
  (`SETSLOT` IMPORTING/MIGRATING, `MIGRATE`, `SETSLOT NODE` on every primary), the whole
  range opened at once so the in-between state lasts long enough to be met (these slots
  hold a few keys each). **Atomic** (`CLUSTER MIGRATESLOTS`, Valkey 9.0+, polled with
  `CLUSTER GETSLOTMIGRATIONS`). `to_plan` moves stray slots back; `chaos.rebalance` calls
  it first, and now returns "slots", "failover" or both.
- `traffic.py` follows `ASK` (`ASKING` and the write in one round trip, map untouched),
  `MOVED` and `TRYAGAIN`, and counts each per shard.
- The storm: a `reshard {method}` action moves B's top 1,000 slots (product 2's among
  them) to C's primary, once per run, with every node up; faults are refused while it
  runs. New metrics `rcluster_redirects_total{kind}` and `rcluster_slots{node}` (sampled
  each second), both recorded. A new check when only slots moved: no write lost at all.
- The page: buttons for both ways, a chart of slots per primary, a chart of the redirects
  the writes followed, marks for the move, and its keys, time and redirects on the
  scoreboard. The sample run now moves the slots (legacy) at 5 s and kills B at 40 s.
- Measured: legacy 16–18 s for 1,000 slots under load, 14–33 `ASK`; atomic 0.1 s, no
  `ASK`, one `MOVED` per writer and key; nothing lost either way.
- Found by looking at the page during a real run:
  - The legacy move first sent each phase's 1,000 `SETSLOT` in one pipeline. Each saves
    the cluster config to disk (about 2 ms): the source was held for seconds, reads fell
    from 500/s to 80/s and the exporter saw b1 as down. Now one command at a time.
  - The redirect chart was flat: a counter born at 11 has no earlier sample, so `rate()`
    never shows the burst. Every storm counter label is exported at 0 from the start.
  - A dead primary reads `health: fail` in `CLUSTER SHARDS` (the docs say `failed`), and
    stays listed as a primary with its shard's slots: `Node.serving` checks both.
  - At 600 reads a minute every user, not only the noisy one, hit the limit after about
    50 s of a 60 s run; the minute limit is 1,200 now.
- Tests: both ways under write traffic (legacy sends `ASK`, atomic none, nothing lost,
  slots back); stray ranges found, also after a failover; a storm with a legacy move
  passes with "no write lost while the slots moved"; the page's slots and redirects read
  from the sample.
- ADR-0012: Redis 8.4 has atomic slot migration too (`CLUSTER MIGRATION IMPORT`), so it
  is a note there, not an argument.
- Found by `make check`: b1, killed by a storm test, never came back. A replica reset
  while it still held keys writes the `CLUSTER RESET` to its AOF, and Valkey 9.1.5 stops
  on an assertion replaying it, at every start. The bootstrap rewrites every AOF after a
  reset (test: a replica reset with keys, then restarted); `chaos.restore` re-forms the
  cluster when a node left it; `topology.read` skips a member with no port (a node that
  left). Not yet reported to Valkey.

Slice 8 as built:
- ADR-0013: in production, ElastiCache for Valkey, cluster mode enabled, Multi-AZ, a
  primary and two replicas per shard across three AZs, with durability (async by
  default, free; sync, +18% per node, for data kept nowhere else). Prices from the Price
  List (us-east-2, 2026-12-11), behaviour from the ElastiCache and MemoryDB guides.
  - Found: ElastiCache for Valkey gained durability in 2026 (a Multi-AZ transactional
    log; Valkey 9.0+, cluster mode enabled, R/M/C nodes, not Serverless): sync writes
    are "designed for zero data loss", which removes the loss the demo's partition test
    measures. The Price List shows it as `SyncDurability-NodeUsage`.
  - Alternatives kept: Serverless for a pure cache (no durability), MemoryDB when Redis
    is the primary database, self-managed only for a team already running Valkey.
  - Not verified: ElastiCache's restricted commands (the page did not load), ECPU per
    command, memory per node type.
- README "In production": the design in short, split brain, two replicas, durability.

### What the demo shows
- 6 nodes (3 primaries + 3 replicas) in containers, each with a logical AZ label.
  Replicas are placed by hand (`CLUSTER REPLICATE`) so they never sit in their own
  primary's AZ (section 1, "Replicas and availability zones").
- Real use cases:
  - **cache-aside** with TTL and cache-stampede protection (lock + jitter)
  - **sliding-window rate limiter** in Lua, with **hash tags** (`{user:123}`) so keys land
    in the same slot. Explaining the `CROSSSLOT` error is great teaching material.
  - **leaderboard** with sorted sets
- **Live resharding** under load.

### Load demo: "Traffic storm"

- **"Traffic storm" button** (email quota): a generator of reads and writes spread across
  the 3 primaries (an evolution of the old benchmark). The screen shows ops/s and p99
  latency **per node**.
- **During the load, a "kill primary" button**:
  1. requests for that slot range **fail for a few seconds**, and the chart shows the gap
     (`cluster-node-timeout` of 5 s + election);
  2. the replica is promoted, clients get `MOVED`, refresh their map and the load
     recovers.
- **"Acknowledged writes × surviving writes" counter**: Redis replication is asynchronous,
  so acknowledged writes **can be lost** on failover. Show the loss, then the `WAIT`
  command reducing it.
- **Business impact**: Redis acts as a **cache in front of a "slow" database** (the
  payments project's Postgres). When the node goes down, the screen shows the **cache hit
  rate** falling, the **database load** spiking and the request-avalanche protection
  (lock + jitter) holding the database.
- The AZ buttons from section 1 apply too: "take down AZ-b", "wrong × right placement" and
  "network partition".
- Event cap and one run at a time (section 1, "Load demos").

### Dashboard
- Grafana + `redis_exporter` (ops/s, memory, hit rate, replication per node).
- Topology UI: primaries, replicas, slot ranges, keys per node and failover events.
- Optional: the rate limiter protects the payments API (ties phases 2 and 3 together).

### Definition of done
- [x] `make demo` brings up the cluster and the dashboard in under 1 min (2026-12-11:
      31 s from nothing, images cached; it was 60 s, most of it Grafana's first-start
      database migrations on disk. Grafana's database is in memory now (tmpfs), in both
      demos: everything in it is provisioned from files; its first start went from 19.5 s
      to 7.4 s)
- [x] Full dashboard at `/demos/redis` with replay of a recorded run (section 1) (slice 6,
      local; the deploy is static, ADR-0015)
- [x] Automated failover test (kills a primary, checks that no write acknowledged with
      `WAIT` was lost) (slice 3; the partition test shows what is lost without `WAIT`)
- [x] "Traffic storm" with the lost-writes counter and the cache × database panel
      (slices 5–6)
- [x] "Wrong placement" takes the cluster down; "right placement" survives losing an AZ
      (tested in slice 3; on the page and in a storm test in slice 6)
- [x] README explaining slots, hash tags, split brain, why production uses 2 replicas and
      the production design on ElastiCache Multi-AZ (slice 8, ADR-0013)

---

## 6. Phase 4 (optional, decide at the end): Elasticsearch

**Dropped 2026-12-21:** it adds little next to the items in "Next" (section 7).

An idea building on the design in `course/elasticsearch/notes`: catalog search
where Postgres is the source of truth and ES is fed by events from the **phase 2 outbox**
(Kafka → indexer → ES). Shows integration between the projects.
Cost: needs ~1 GB of heap. The machine is already a t4g.large (8 GB), but ES only runs
with the load demos stopped (one demo at a time).

---

## 7. Execution order

| # | Deliverable | Depends on |
|---|---|---|
| 0 | Foundation: repo, kit, gitleaks, AWS account with Budgets/OIDC, **domain + request to leave the SES sandbox** (takes 1–2 days, start early) | — |
| 1 | Legal chat locally + eval (local Qdrant, Bedrock) | 0 |
| 2 | Legal chat on AWS (serverless) + landing | 1 |
| 3 | Email access (magic link, quota, queue, LGPD) | 2 |
| 3b | Conversations (phase 1b): follow-up questions, streaming, history, sources panel, feedback | 3 |
| 3c | Operations agent (phase 1c): slices 1–2 (rules, evals) need no Bedrock; slices 3–5 need the model; slice 6 needs the saga | 2 (slices 1–2); Bedrock or Claude Platform on AWS (3–5, ADR-0017); 4 (slice 6) |
| 4 | Payments locally (compose with 3 brokers and logical AZs, saga, DLQ, chaos tests) | 0 |
| 5 | Shared observability (Prometheus/Grafana) | 4 |
| 6 | "Black Friday" (consumer pool, Stripe simulator, scoreboard) | 4, 5 |
| 7 | ~~On-demand machine (waker, Caddy, auto-shutdown)~~ dropped 2026-12-14 (ADR-0015). Instead: explained replays for Kafka and Redis (**done 2026-12-14**), and the landing page with the replays on S3 + CloudFront (**online since 2026-12-14**, ADR-0016: `site/`, `infra/site`, CI job `deploy-site`; light and dark themes) | 6, 8 |
| 8 | Redis Cluster + "Traffic storm" + AZ buttons | 5 |
| 9 | Decide on Elasticsearch | 8 |

### Next (decided 2026-12-21)

The portfolio is public (2026-12-17). In this order:

1. **Quick fixes.**
   - [x] Kafka: after a broker loss the orchestrator sometimes never rejoins its group (the
         group ends DEAD with 0 members, every saga stuck at the first step; about 1 run
         in 50 of `tests/test_zones.py`). Find the cause and fix it, with a test.
         **Done 2026-12-21.** Cause: the group's coordinator (az-b) dies while the consumer
         is joining; librdkafka 2.16.0 (the latest stable) then, in 1 of 36 tries in that
         window, never asks the new coordinator. Fix: a watchdog in the runtime replaces
         the consumers of a group that owns no partition for 30 s, plus the
         `ConsumerGroupStalled` alert (messages waiting, no owner, 2 minutes). Tests: unit
         (`test_watchdog.py`) and over Kafka with a consumer that never joins (it fails
         without the watchdog). Two consumers per group (Kubernetes slice) add redundancy.
   - [x] Check that the chat's sign-in email reaches a non-Gmail inbox (Outlook, a company
         address); if it lands in spam, decide on an own domain and SES.
         **Done 2026-12-21:** it reached a Yahoo inbox. An own domain and SES stay deferred.
2. **Operations agent, slices 3 and 4** (section 3c): the model in the loop, the Lambda and
   the page (persona picker and free chat, the side panel of tool calls and decisions),
   then the model bake-off on the 47 scenarios with completion, wrong actions, p95 and
   US$ per task published. Paid model runs need the author's approval each time.
   **Done 2026-12-22** (section 3c); the LLM judge of the replies' wording is still open.
3. **Kubernetes for `payments-kafka`** (section 10): Helm chart, a local kind/k3d cluster,
   Argo CD; run and recorded locally, no AWS cost.
   Measure scale there: orders per second with 1, 3 and 6 replicas per service, 0 double
   charges each time; a volume number goes on the site only once measured (the card
   shows correctness under failure, not volume, since 2026-12-22).
4. **Optional, later:** Postgres failover with the outbox (section 10); agent slices 5
   (reconciliation) and 6 (the saga adapter).

Alongside: a review of the Python code with the author (good practices, DDD) and
interview preparation.

## 8. Skills, agents and external tools

- **Already have**: the ai-engineering-kit covers the whole AI side (RAG, evals,
  guardrails, LLM cost). Nothing external is needed for the chat.
- **Stripe CLI**: `stripe listen` and `stripe trigger` to test webhooks. Essential in
  phase 2.
- **Licitei/dados-publicos-mcp** (optional, development only): a local MCP for Claude Code
  to look up laws and precedents while building the chat's golden set. Not part of the
  product.
- **To evaluate before installing** (not verified yet): Stripe's official MCP server and
  the AWS Labs MCP servers (pricing and costs), useful to estimate the bill from the
  Terraform.
- **AWS and Terraform best practices (decided 2026-12-04)**, following the patterns that
  worked in the fam project:
  - **context7 MCP** (`.mcp.json`, version pinned): up-to-date docs for the Terraform AWS
    provider, boto3 and other libraries. Docs only; it never touches the AWS account.
  - **Claude Code guardrails** (`.claude/settings.json` and
    `.claude/hooks/block-secrets.py`): no reading of `.env`, `.pem`, access key files or
    `~/.aws` credentials and token caches; every AWS command that creates, changes,
    deletes or invokes, and every `terraform apply`, asks the owner first;
    `terraform destroy` is denied.
  - **Terraform checks in CI** when the first `.tf` file lands: `terraform fmt` and
    `validate`, tflint with the AWS ruleset and Trivy for misconfigurations
    (HIGH/CRITICAL fail), all through Docker images pinned by digest; layout
    `infra/bootstrap/` (state, OIDC, GitHub) and `infra/prod/`.
  - Optional, with the Terraform: a read-only `aws-infra-reviewer` subagent that checks
    each infrastructure change against section 1 (cost), least-privilege IAM and the
    Well-Architected Serverless Lens.
  - Not used: the AWS API MCP server and the AI-agent setup offered by `aws login`
    (they act on the account with the owner's credentials; the CLI already covers this
    with the guardrails above).
- For Kafka and Redis, external skills add nothing I can see. If a repeated pattern shows
  up (e.g. "create a topic with retry/DLQ"), we write a local skill in the kit.

## 9. Decisions

**Made:**
- Law source: ctresb/leis (primary) + RepoJus (cross-check). (2026-12-02)
- RAG database: Qdrant in local mode inside the Lambda; Lightsail or Qdrant Cloud as the
  scale path. (2026-12-02)
- LLM: Claude via Amazon Bedrock; embeddings via Bedrock Titan (check Portuguese in the
  eval). (2026-12-02) Embeddings superseded on 2026-12-10, see below.
- Embeddings (2026-12-10, ADR-0007): Cohere Embed v4 on Bedrock at 1024 dims,
  vector-only retrieval (recall@5 0.91 against 0.85 for BGE-M3 and 0.73 for Titan);
  BM25 is the fallback; no container-image Lambda.
- Access through a single email sign-up (magic link + 6-digit code) that unlocks
  everything: 5 chat questions, 1 Black Friday and 1 Traffic storm. Without sign-up, only
  the sample conversation.
- Page: the projects are presented as "just a few examples of what I know", with no extra
  experience section. No CV button.
- Phase 1b, conversations (2026-12-05): the legal chat grows into a ChatGPT-like product
  (follow-up questions, streaming, history, sources panel, feedback) to show clients.
  Same project, not a new one; identity from the email sign-up; no password login and
  no user uploads.
- Answer model (2026-12-16, ADR-0021): gpt-oss-120b on Bedrock writes and checks;
  DeepSeek V3.2 checks the answers that say what the law does not say. Level on quality,
  0.9 s instead of 3.6 s to write, a quarter of the cost; the daily cap stays 100.
- Answer model (2026-12-14, ADR-0018): DeepSeek V3.2 on Bedrock, chosen by the answer
  eval after the Claude Platform on AWS sign-up failed; GPT through the OpenAI API tied on
  quality but stays an eval reference (a new operator outside AWS and a stored key).
- Path to Claude (2026-12-14, ADR-0017): Claude Platform on AWS now, Bedrock when AWS
  grants the quota; the Anthropic API alternative is dropped. Anthropic's Usage Policy
  keeps the chat on general information (what the law says), not advice on a case. LGPD review updated: Anthropic would be a second
  operator (30-day retention, no ANPD clauses).
- Account (2026-12-09, ADR-0006): Paid plan and advanced features so Bedrock works as
  designed (IAM role, no stored key); a budget kill switch on Bedrock replaces the spend
  limit that activation removes.
- Operations agent (2026-12-08, ADR-0005): a separate, always-on serverless project with
  one core and three scenarios (consumer returns, charge disputes, fiscal
  reconciliation); hand-written tool-use loop in Lambda, not Bedrock Agents or AgentCore;
  the backend enforces every rule; the phase 2 saga joins later as a second adapter
  (section 3c).
- Guardrails (2026-12-05, ADR-0002): own in-process checks first (free, explainable,
  measured); the second layer for the grey zone and grounding is a Haiku call or Bedrock
  Guardrails, decided by eval. NeMo and self-hosted classifiers rejected for now.
- Page in two tracks, one repository (2026-12-04):
  - **Applied AI** (legal chat) and **Distributed systems** (Kafka + Redis), each with
    its own address (`/ai`, `/systems`) that opens the page focused on that track; the
    root shows both, with a "Show" filter to switch.
  - The split follows the infrastructure that already exists: the chat is serverless and
    always on; Kafka and Redis are public replays (ADR-0015).
  - The code stays in this single repository (shared CI, gitleaks, Terraform base and
    kit). When going public, reconsider splitting it into one repository per project
    (`git subtree split`, history kept) for more pinned repositories on the GitHub
    profile.
- The chat gets a full "inside an answer" dashboard (section 3, definition of done); it
  opens in the language chosen on the page.
- Site hosting (2026-12-14, ADR-0016): the landing page and the replays are static files
  in a private S3 bucket behind CloudFront's default domain (always-free tier), with a
  CSP and HSTS; no WAF (US$ 5+/month) and no domain yet. CloudFront's flat-rate Free plan
  (capped cost, but WAF required and no custom headers) is the answer if abuse shows up.
- Kafka and Redis get a full-screen dashboard with its own URL and a replay mode of a
  recorded run; "Run it live" asks for the email (section 1). Superseded 2026-12-14:
  public replay only, explained step by step; live runs in interviews with `make demo`;
  the on-demand machine is dropped (ADR-0015).
- The payments saga covers the whole chain (stock, authorization, capture, NF-e, label,
  notice), with capture as the point of no return; Stripe, NF-e and the carrier are our
  own simulators (section 4). (2026-12-03)
- Chat niche: **Brazilian consumer law (CDC)**. (2026-12-04)
- Kit installed in symlink mode at the portfolio root. (2026-12-04)
- GitHub repository `portfolio`, **private** until it is ready to go public; everything in
  the repo (code, comments, docs, commits) is written in English, while the demo UIs stay
  bilingual (PT/EN). (2026-12-04)
- AWS: a standalone account owned by the author, with a generic name, kept apart from
  the account used for other work. (2026-12-04)
  - Every resource is tagged `project=portfolio` (Terraform `default_tags`) and the
    Budget filters by that tag.
  - Future projects either share the account, with their own tag, or get a member account
    once Organizations is enabled in this same account.
  - Bedrock access and SES production access are requested in this account.
- Own domain: **required** (SES).
- Kafka with 3 brokers and Redis with replicas in logical AZs; t4g.large machine.
- Redis engine (2026-12-11, ADR-0012): Valkey 9, for its `availability-zone` setting, the
  BSD license and 20% lower ElastiCache prices; the client stays redis-py.
- Redis in production (2026-12-11, ADR-0013, proposed for clients): ElastiCache for
  Valkey, Multi-AZ, two replicas per shard, with durability (async free, sync +18%).
- Valkey's AOF bug after `CLUSTER RESET` (2026-12-11, owner): stay on Valkey. Redis 8.12.2
  does not have the bug (same repro: no `RESET` in the replica's AOF, clean restart), but
  the bug only hits re-forming the cluster in the demo, which the bootstrap already
  handles, and switching would lose ElastiCache durability (Valkey only), the
  `availability-zone` setting and `MIGRATESLOTS`. Rule: dependency bugs are not fixed or
  reported upstream; a dependency that breaks the application is replaced.

**Pending (owner):**
1. Chat model (Haiku, Sonnet or Opus 5.5): decided by the eval.
2. Stripe: the demos use the `stripe-sim` simulator; for the CI contract test, create a
   new restricted key (recommended) or reuse the `sk_test`?
3. Which domain to register.
4. Elasticsearch: decide after the Redis phase.
5. Before making the repository public: the section on credential files in other local
   folders is out of `PLAN.md` and of the whole history, and the commits carry GitHub's
   no-reply address instead of a personal one (history rewritten 2026-12-16).

## 10. Future work

| Item | What it is | When it makes sense |
|---|---|---|
| **Real AZs** | Optional mode with **3 small instances in 3 real AZs** (Kafka and Redis truly distributed), recorded like the other runs (the waker was dropped, ADR-0015). Shows a real zone failure and the measured cross-AZ traffic cost. Estimated cost: a few extra dollars per month + US$ 0.01/GB in each direction between AZs | After the logical AZs are done; requires cross-host networking (VPC with 3 subnets, service discovery) and orchestrating 3 machines |
| **Kubernetes, Helm, Argo CD** (decided 2026-12-14: later) | A local slice for `payments-kafka`: a Helm chart, a kind/k3d cluster, Argo CD syncing the chart from the repo (GitOps), chart checks in CI, and an ADR ("in the cloud: EKS; here local, for cost"). US$ 0. Ansible left out: no servers to configure | After the landing page and the chat; only if the roles targeted ask for Kubernetes |
| **Postgres failover and the outbox** (decided 2026-12-14: later) | In `payments-kafka`: a primary and a streaming replica, then a failover under load. With asynchronous replication a committed transaction can vanish on the promoted replica while its outbox event was already published to Kafka; synchronous replication (`synchronous_commit`) prevents it at a cost in write latency. A test counts the orders whose event exists without their row, both ways, as the Redis tests count lost writes with and without `WAIT`. Plain replication alone would repeat what Kafka and Redis already show | After the ops agent and the chat's generation |
| Qdrant server | Switch `QdrantClient(path=...)` → `QdrantClient(url=...)` (Lightsail ~US$ 7/month or Qdrant Cloud) | Beyond ~20k chunks, runtime writes or a heavy cold start |
| STJ case law in the RAG | A second collection with consumer-law decisions (RepoJus), anonymized | After the eval is stable on the CDC; triggers the move to a Qdrant server |
| Outbox via CDC (Debezium) | Replace the polling relay with change data capture | When RAM allows, or for a comparative ADR |
| Reranking | Reorder the top-k before the LLM | If the eval shows correct passages outside the top-5 |
