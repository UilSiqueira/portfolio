# payments-kafka

An order saga over Kafka, the whole chain: stock → payment authorization → **capture (the
point of no return)** → NF-e → shipping label → customer notice. Design: `PLAN.md`,
section 4.

**Results**, on the page `/demos/kafka/` of the portfolio site (a recorded run, explained
step by step; ADR-0015):

- A whole zone's broker taken down mid-peak while consumers join and leave: every order
  settled and checked, **0 double charges**, stock matching what was sold. The burst is
  600 orders in 60 s, which is what one laptop drains with simulators that answer as
  slowly as Stripe and SEFAZ do (250 ms); it shows correctness under failure, not volume.
- Outbox and inbox on Postgres, an idempotency key at the payment provider, retry topics
  and a DLQ, circuit breakers: a provider down, repeated messages and a killed consumer
  are tests over the real cluster, none of them charging anyone twice.
- Prometheus and Grafana as code; the production design on multiple AZs in ADR-0011.

**Status:** done (slices 1–9 of `PLAN.md`). The demo runs on machines, so the public page
replays a recorded run; `make demo` runs it live.

## The saga

| Step | Kind | If it fails for good |
|---|---|---|
| 1. reserve stock | compensable | cancel; nothing to undo |
| 2. authorize payment (`capture_method=manual`) | compensable | release the stock |
| 3. capture payment | **pivot** | cancel the authorization, then release the stock |
| 4. issue NF-e | retriable | **never refund**: the saga waits for a retry |
| 5. create label | retriable | same |
| 6. notify customer | retriable | same |

Why no refund after the capture: refunding a customer who was charged because SEFAZ is
down would be worse than waiting, an NF-e can only be cancelled within 24 hours of its
authorization and only if the goods have not left, and a parcel that left only comes back
through reverse logistics. The decisions behind the design, with their sources:

- [ADR-0008](../../docs/adr/0008-payments-saga-orchestration.md): one orchestrator, not
  choreography.
- [ADR-0009](../../docs/adr/0009-payments-outbox-polling-relay.md): a polling outbox
  relay, not CDC (Debezium).
- [ADR-0010](../../docs/adr/0010-payments-saga-point-of-no-return.md): the capture is
  the point of no return.
- [ADR-0011](../../docs/adr/0011-kafka-multi-az-production.md): Kafka in production
  across three AZs (MSK Provisioned, rack-aware, follower fetching), with prices.

## How "never twice" is enforced

- **Idempotency-Key on `create_order`:** the same key and body return the same order; the
  same key with another body is refused. Concurrent requests with one key make one order.
- **The amount comes from the catalog,** never from the request.
- **Transactional outbox:** a state change and the commands it causes are written in one
  transaction. The relay publishes at least once (`FOR UPDATE SKIP LOCKED`); a failed
  publish loses nothing.
- **Inbox:** each consumer records the message ids it handled (`processed_messages`), and
  claims the id before any side effect, so a redelivery does nothing.
- **Two ids per command:** the *idempotency key* (`order:action`) is stable and goes to
  providers, so a retry never charges or issues twice; the *message id* (`order:action#n`)
  changes per attempt, so a deliberate retry is not mistaken for a redelivery and a late
  reply to an old attempt is ignored.
- **The state machine rejects** any reply that does not answer the command in flight:
  duplicates, out-of-order deliveries, replies for other orders, replies after the end.

## Kafka

```
orders API ─► Postgres (saga + outbox) ─► relay ─► saga.<service>.commands ─► service
                    ▲                                                           │
                    └──────── orchestrator ◄── saga.replies ◄── outbox ◄────────┘
```

- **Cluster:** 3 KRaft nodes in `compose.yaml`, one per logical AZ (`broker.rack` az-a,
  az-b, az-c). Topics have 3 replicas, one per AZ, and `min.insync.replicas=2`: with
  `acks=all`, an acknowledged write survives the loss of one AZ.
- **Ordering:** messages are keyed by order id, so one order's commands and replies stay
  in order on one partition.
- **Delivery:** producers are idempotent with `acks=all`; consumers commit the offset by
  hand only after the handler's transaction (inbox, state, outbox) is committed. A crash
  in between means a redelivery, which the inbox turns into a no-op.
- **Errors:** a message that cannot be parsed goes straight to `<topic>.dlq`. Any other
  error is retried through `<topic>.retry.1` (5 s) and `<topic>.retry.2` (1 min), each
  with its own consumer group, so a slow retry never blocks fresh messages. After that
  it goes to the DLQ with `x-error`, `x-attempt` and `x-original-topic` headers.
  `replay_dlq` sends dead messages back to their topic once the cause is fixed.
- **Retry versus compensation:** a Kafka retry repeats delivery of the same command (same
  message id). A business failure (a declined card) is a reply, and the saga decides:
  compensate before the capture, wait for an operator after it.

## Providers and simulators

The payment and fulfillment services call their providers over HTTP, as in production;
in the demo the providers are our own simulators, served by one app (`src/sims/`, port
12111). No real money, invoice or parcel is involved, and no key is needed.

| Simulator | Stands for | What it enforces |
|---|---|---|
| `stripe-sim` | Stripe's PaymentIntents API | Stripe's form-encoded requests and JSON shapes, manual capture, the status each action needs, Stripe's declining test cards, **Idempotency-Key** as Stripe documents it, signed webhooks |
| `nfe-sim` | an NF-e issuer (no tax authority is contacted) | one invoice per order; a 44-digit access key in the real layout with a mod-11 check digit and an all-zero CNPJ; rejection, contingency, outage |
| `frete-sim` | a carrier | no label without a valid invoice key; one label per order; tracking that moves on a clock; an address it does not serve |

- **The payment service uses the official Stripe SDK,** with only the base URL pointing
  at the simulator: switching to real Stripe is configuration (URL and key), not code.
- **Why our own simulator and not `stripe-mock`:** `stripe-mock` is stateless, so an
  authorization cannot be captured later; and Stripe asks not to load-test its sandbox.
- **Contract test:** every object the simulator returns is validated against Stripe's
  published OpenAPI spec (pinned commit, checked by sha256) and may only use fields the
  spec defines. A periodic check against the real sandbox needs a restricted key and is
  not set up yet.
- **Failures on command** (`POST /_sim/faults`): `down` (503), `error` (500),
  `rate_limit` (429), `slow`, `lost_response` (the provider acts, the answer is lost),
  `reject` for the NF-e and the label, `contingency` for the NF-e.
  `POST /_sim/stripe/expire` travels 7 days: every uncaptured authorization is cancelled
  (`cancellation_reason` `expired`), as Stripe does. Webhooks can be `duplicate`d or `reorder`ed
  (`POST /_sim/webhooks`). `GET /_sim/stats` counts, on the provider's side, orders
  charged twice, invoices and labels.

How the services read the providers' answers:

| Answer | Before the capture | After the capture |
|---|---|---|
| success | next step | next step |
| definitive refusal (declined card 402, rejected invoice 422) | compensate: cancel the authorization, release the stock | **needs attention**: nothing is refunded; the operator retries after the fix (`POST /orders/{id}/retry`) |
| unknown outcome (timeout, lost answer, 409, 429, 5xx) | raise: retry topics, same idempotency key; after 3 in a row the circuit opens and the consumer pauses | same |

The command is claimed in the inbox, the provider called and the reply queued in one
database transaction. If the call raises, the claim rolls back with it and the retry
starts clean; the provider's idempotency key makes the repeated call safe.

**Webhooks** are Stripe's own, independent account of each payment. `POST
/webhooks/stripe` verifies the signature with the SDK, drops repeats by event id and only
moves a payment's status forward, so a late or out-of-order event cannot undo a newer
one. `GET /orders/{id}` shows the payment as the service saw it and as Stripe reports it,
for reconciliation.

## Chaos

Each "chaos button" of the future demo is a test over the real cluster and the
simulators (`tests/test_chaos.py`, `make test-chaos`):

| Button | What happens | What must hold |
|---|---|---|
| SEFAZ down | NF-e calls fail; after 3 in a row the `nfe` circuit opens and the fulfillment consumer **pauses** | payments stay captured, nothing refunded, nothing in the DLQ; the backlog drains when SEFAZ returns |
| Stripe down before the capture | same, on the payment consumer | no order cancelled: an outage is not a decline |
| Consumer killed mid-step | the payment consumer dies after Stripe captured, before its transaction and offset commit | the supervisor starts a new consumer; the capture comes back and Stripe answers from the saved idempotent response: one charge |
| Take down AZ b | the az-b broker is killed (no clean shutdown) while orders flow; on the page, a button (`tests/test_zones.py`: a whole run that loses it mid-run) | every acknowledged write survives; partitions keep writing with 2 in-sync replicas |
| Poison message | not JSON, or missing fields | straight to the DLQ, other orders continue |
| Duplicate or out-of-order webhook | Stripe's events arrive twice or newest first | each recorded once; a status never moves back |
| Declined card, out of stock | a definitive "no" before the capture | compensated: nothing charged, stock released |

- **Circuit breaker** (`breaker.py`), one per provider: closed → open after 3 outages in
  a row → half-open after a cooldown (10 s), when a single probe goes through. Only
  outages count (timeouts, 429, 5xx); a declined card or a rejected invoice means the
  provider is up. While open, the worker rewinds to the message and pauses its
  partitions, still polling so it keeps its place in the group.
- **Supervisor** (`runtime.py`): any worker or relay thread that ends while the runtime
  runs is rebuilt with a new consumer and database connection; it rejoins its group and
  resumes from the last committed offset. The counts survive the restart.
- **Watchdog** (`runtime.py`): a consumer group that owns no partition for 30 s
  (`PAYMENTS_STALL_AFTER`) gets new consumers. A group with a live consumer always owns
  partitions within seconds, even with no messages. It can stay empty when the broker
  coordinating the group dies while a consumer is joining: librdkafka 2.16 then, rarely
  (1 in 36 tries in that window), never joins again, and every saga waits at its first
  step. The consumer is replaced, joins normally and the sagas carry on.

## Observability

`make demo` starts the whole thing in containers: the 3 brokers, Postgres, the app (saga,
API and simulators), Prometheus and Grafana, all bound to localhost.

| What | Where |
|---|---|
| Grafana, dashboard "Payments saga" (anonymous viewer) | http://localhost:3000 |
| Prometheus (targets, rules, alerts) | http://localhost:9090 |
| The app's metrics | http://localhost:9464/metrics |
| Orders API, simulators | http://localhost:8080, http://localhost:12111 |

- **Metrics** (`src/payments/metrics.py`, the official `prometheus-client`):
  - from the code: messages per consumer and outcome (handled, retried, dead-lettered,
    paused, ...), handling time, rebalances, worker restarts, consumers replaced by the
    watchdog, provider calls by result
    (ok, refused, outage, open circuit) and latency, saga steps by outcome, sagas
    settled, **time to charge** and time to complete (p50/p95/p99), orders created and
    idempotent replays, relay published and failed;
  - read at scrape time from Postgres: sagas per status, sagas waiting on each step,
    outbox backlog and the age of its oldest row, reconciliation mismatches with Stripe;
  - read from Kafka through the Admin API by a small collector of our own, every 5 s:
    brokers up per rack (AZ), replicas and in-sync replicas per partition,
    under-replicated partitions, messages per topic, **consumer lag** per group and
    partition, which consumer owns each partition, and messages waiting in each DLQ.
- **Dashboard** (`platform/observability/grafana/dashboards/payments-saga.json`),
  provisioned read-only: orders in versus settled, time to charge, where the sagas are
  waiting (the pivot in purple), lag per group and per partition with its owner,
  messages by outcome, provider latency and circuits, brokers per AZ and the lowest ISR
  per topic, outbox, restarts and rebalances, reconciliation.
- **Alerts** (`platform/observability/prometheus/rules/payments.yml`), each with what to
  do: metrics down, a broker down, under-replicated partitions, dead letters waiting,
  a circuit open for 2 minutes, sagas that need an operator, lag, partitions with
  messages waiting and no consumer, a stuck outbox, a slow
  charge p99, a payment that ends differently at Stripe. They are tested with
  `promtool test rules`. No Alertmanager: the demo shows them in Prometheus and Grafana.

## Black Friday

A burst of orders, then more consumers to drain it. It shows Kafka's rule that a group
works in parallel up to its partition count (6 here), and that scaling, rebalances and a
killed consumer never charge anyone twice.

```sh
make demo
make black-friday   # 600 orders in 60 s; AZ-b's broker down at 20 s; 6 consumers per service
                    # at 30 s; one killed at 40 s
```

- **Consumer pool** (`runtime.py`): each service runs 1 to 8 consumers on its main topic.
  A new consumer joins the group and the brokers move partitions to it
  (`cooperative-sticky`: only the partitions that change owner stop). A removed one
  leaves after its current message. Past 6, the extra consumers sit idle: the lesson.
- **Load controller** (`load.py`): one run at a time, at most 3,000 orders over at most
  120 s, through the same `create_order` the API uses, with one declined card in 50.
  Whoever starts a run gets a token to scale, kill or stop it; anyone can watch it.
- **Scoreboard**, when every order has settled: every order settled, no order charged
  twice, nothing refunded, Stripe and we agree on what was charged, declined cards charged
  nothing, stock matches what was sold, one invoice and one label per order that has one.
  The Stripe, NF-e and label counts come from the simulators' own records.
- **Recording** (`recording.py`): at the end, the series the demo page draws (orders in,
  lag per group and per partition with its owner, consumers, time to charge, brokers, DLQ,
  circuits) are read back from Prometheus at a 1 s step, with the run's events (scaled,
  killed, rebalances), into one JSON file of about 70 KB for two minutes. It is what the
  page will replay with the machine off.

| Endpoint | Who |
|---|---|
| `POST /demo/runs` `{orders, seconds}` | anyone, when no run is in progress (409 otherwise) |
| `GET /demo/runs/current` | anyone: status, consumers and their partitions, events, scoreboard |
| `POST /demo/runs/current/consumers` `{count}`, `/kill`, `/stop` | the `X-Run-Token` of whoever started it |
| `POST /demo/runs/current/zone` `{zone, action}` (`az-b`, `down` or `up`) | the same token; 400 while another zone is not healthy |
| `GET /demo/recordings/{run_id}` | anyone |

**The page** (`src/payments/web/kafka/`, at http://localhost:8080/demos/kafka/ after
`make demo`): plain HTML, CSS and JavaScript, no build step and no packages, in Portuguese
and English, light and dark.

- **Replay** (the default): plays the newest recording whose scoreboard passed, or the
  sample in the repository, with play, speed and a slider; the events (AZ-b down and back,
  scaled, consumer killed, burst ends) are marks on the slider that jump to that second.
  Online it is the only public mode (ADR-0015): static files on S3, so it costs nothing
  to watch; the live mode runs with `make demo`.
- **The story** (2026-12-14): the replay is told in chapters tied to the run's events
  (the burst, AZ-b down, scaling, a consumer killed, the burst ending, AZ-b back, the
  scoreboard), each as problem, cause and solution, with the numbers read from the
  recording, so a new recording tells its own story. Playing pauses at each chapter
  (optional), and the cards the chapter talks about are outlined. Terms (ISR, `acks=all`,
  rebalance, outbox, idempotency key...) are buttons that show their definition; each
  chart has a "?" that says what it shows; a glossary sits at the bottom. The header says
  when the recording was made and links to the code, `make demo` and the failure tests.
  `?chapter=3` opens a chapter, `?lang=en` a language.
- **Live**: "Start" sends 600 orders in 60 s; whoever started gets +/− consumers, "kill a
  payment consumer", "take down AZ-b" and "stop sending". Anyone else who opens the page meanwhile watches
  the same run live, without the controls. A live run and a replay arrive in the same
  format, so the same code draws both.
- What it shows at each second: orders arriving and finished; the payment queue per
  partition, with a strip in the color of the consumer that owns it (the rebalance shows
  as a gap and a change of color); the queue per service; order-to-charge p50 and p99;
  sagas waiting on each step, with the capture marked as the point of no return; brokers
  per zone; and the scoreboard at the end. Every chart has a legend and labels at the
  line ends, and a table gives the same values as text.
- The colors are a palette checked for color blindness in both themes; the page never
  writes data with `innerHTML`.

**"Take down AZ-b"** kills the az-b broker in the middle of the run, with no clean
shutdown. Writes go on with the 2 replicas left (min ISR 2, `acks=all`), leaders move,
and the scoreboard still finds every order charged once. On the page, AZ-b's broker drops
to 0 and the fewest in-sync replicas to 2. The broker comes back after 60 s, or when the
run ends, whichever is first, so a visitor cannot leave the cluster with one zone down.

Killing a container needs the Docker socket, and whoever holds the socket is root on the
machine. So the app never gets it. A separate service, `zones` (`zones.py`), holds it and
does one thing: kill or start the broker labeled with an AZ in this compose project.

- It refuses a second zone while any broker is not healthy: two zones down would stop
  every write and lose the KRaft quorum.
- It runs as a non-root user, with only the socket's group (`make demo` passes it), no
  capabilities, `no-new-privileges` and a read-only filesystem.
- It publishes no port. It sits on an internal network shared only with the app, with
  no way out to the internet; Prometheus cannot reach it either.
- It talks to Docker through the standard library: no Docker SDK.

Found while building it: a broker lost with its AZ does not refuse connections, it stops
answering. Inside the compose network, calls that ask every broker (listing the consumer
groups, finding the controller) waited out their timeouts, and the lag and broker panels
went blank for over a minute. The metrics collector now reads "brokers up" from the
metadata, which any live broker answers. It gives the calls to every broker a 3 s
timeout, and keeps the last known group list when a broker is silent. A read that still
hangs (offsets asked of a leader that just died) no longer serves its last numbers as
new: after a few seconds the collector reports nothing, so the chart shows a short gap
while the leaders move, not a flat line that looks like a stalled system.

**Why the simulators answer in 250 ms in the demo.** All the consumers share one Python
process, so they share one core for Python work. With providers answering in 40 ms the
run was CPU-bound and more consumers barely helped. Stripe and SEFAZ take hundreds of
milliseconds, so in production the consumers mostly wait, and that is when more
consumers drain the lag: with 250 ms, one payment consumer falls behind by about 430
commands in 60 s, and six drain them within a minute after the burst. In production each
service runs in its own process or container.

## Tests

- `tests/test_saga.py`: every path of the state machine, and 300 random runs (random
  failures, duplicated and stale replies, operator retries) checked against the
  invariants: no compensation after the capture; a cancelled saga undid every compensable
  step it did; one idempotency key per action.
- `tests/test_store.py`: the saga over a real Postgres (Testcontainers): idempotent order
  creation (including 8 concurrent requests with one key), every path, every message
  delivered twice, a failed relay, and stock conserved across many orders.
- `tests/test_kafka.py`: the saga over the real cluster, each test on its own topic
  prefix: replicas spread over 3 racks with min ISR 2; 10 orders end to end, each provider
  called once per action; a transient error retried through both retry topics; retries
  exhausted into the DLQ, then replayed after the fix; poison messages dead-lettered while
  other orders continue; a redelivered command that changes nothing; a declined payment
  compensated.
- `tests/test_sims.py`: the simulators, stripe-sim through the official SDK: every
  status transition, declines, idempotent replays and conflicts, each fault, signed
  webhooks verified by the SDK (and a tampered one refused), duplicated and reordered
  webhooks, NF-e keys and their check digit, labels that need an invoice.
- `tests/test_contract.py`: stripe-sim's PaymentIntents, refunds, events and error bodies
  against Stripe's OpenAPI spec.
- `tests/test_providers.py`: the whole saga through the API, the real services and the
  simulators: a declined card, out of stock, a lost authorization answer retried with no
  second charge, a rejected invoice that waits for the operator with nothing refunded,
  SEFAZ down then back, contingency, every message delivered twice, duplicated and
  out-of-order webhooks, a forged webhook. Each test ends by asking the simulators
  whether anything was charged or issued twice.
- `tests/test_kafka.py` also runs the real services over Kafka against the simulators,
  with a declined card and an NF-e outage drained through the retry topics.
- `tests/test_saga_table.py`: the saga table as one test: a definitive failure at each of
  the 6 steps through the real services and simulators (out of stock, declined card, an
  authorization that expired before the capture, a rejected invoice, a refused label, a
  refused notice). Before the capture: cancelled, compensations in reverse order, stock
  back, nothing charged. From the capture on: waiting for an operator, charged once,
  nothing refunded. Disabling the pivot rule makes the last three rows fail.
- `tests/test_breaker.py`: the breaker's state machine on a fake clock.
- `tests/test_chaos.py`: the chaos table above.
- `tests/test_load.py`: the pool over the real cluster (3 consumers split the 6 partitions
  2/2/2, 8 leave two idle, back to 1 takes them all); a run through the API with the real
  services and simulators, scaled and with a consumer killed mid-run, that scores clean;
  only the starter's token controls a run; the recording's format.
- `tests/web/model.test.mjs` (`make test-web`, node only): the page's logic over the
  sample recording: who owns each partition before and after scaling, the milestones in
  order, the final numbers, both languages complete.
- `tests/test_load.py` also serves the page: the sample recording has every series and no
  token; replay picks the newest recording that passed; watchers of a live run share one
  read of Prometheus.
- `tests/test_worker.py`: a commit refused because a rebalance moved the partition is not
  a crash (the new owner gets the message again); any other commit failure still is.
- `tests/test_metrics.py`: every metric a dashboard panel or an alert asks for is one the
  code exports; the dashboard is well formed; provider calls are counted by result; the
  alert rules pass their `promtool` tests (pinned Prometheus image); and the collectors
  read the real cluster: 3 brokers on 3 racks, ISR 3, lag 0 after the run, an owner for
  each partition, a poison message waiting in the DLQ, sagas per status.
- The tests were checked by sabotage: removing the inbox, the all-or-none reservation or
  the pivot rule, accepting stale attempts, compensating in the wrong order, authorizing
  without the idempotency key, treating an outage as a refusal, the simulator returning
  a status or a field Stripe does not define, a worker that retries through an open
  circuit, a supervisor that never restarts, an alert that fires without waiting, a
  dashboard panel that asks for a metric nobody exports, or a pool that never stops the
  consumers it removes each makes a test fail.

## Commands

```sh
make up         # 3 Kafka brokers + Postgres (Docker), waits until healthy
make run        # the saga, the orders API (:8080) and the simulators (:12111)
make demo       # everything in containers, plus Prometheus (:9090) and Grafana (:3000)
make black-friday  # a load run against `make demo`, with the scoreboard at the end
make sims       # only the simulators
make test       # all tests; Postgres via Testcontainers, Kafka from `make up`
make test-unit  # no Docker: state machine, simulators, Stripe contract, metric names
make test-web   # the demo page's logic (node --test)
make test-kafka # only the tests over the real cluster (chaos included)
make test-chaos # the chaos scenarios (one of them kills and restarts the az-b broker)
make lint       # ruff
make check      # lint + test
make down       # stop everything (the demo too) and delete its data
```

Without `make up` the Kafka tests are skipped locally; in CI they fail.

Try it after `make up` and `make run`:

```sh
curl -X POST localhost:8080/orders -H 'Idempotency-Key: demo-0001' \
  -H 'Content-Type: application/json' \
  -d '{"customer_ref": "cust_001", "items": [{"sku": "SKU-DEMO", "quantity": 1}],
       "payment_method": "pm_card_visa"}'
curl localhost:8080/orders/<order_id>
curl -X POST localhost:12111/_sim/faults -H 'Content-Type: application/json' \
  -d '{"target": "nfe", "mode": "down", "count": 2}'    # SEFAZ down for two calls
```

`make run` seeds a small catalog (`SKU-DEMO`, `SKU-PHONE`, `SKU-CASE`) when it is missing.
Declining test cards: `pm_card_visa_chargeDeclined`,
`pm_card_visa_chargeDeclinedInsufficientFunds`.
