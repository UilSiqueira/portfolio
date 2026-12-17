# ADR-0020: the legal chat streams its answer, each part shown only once checked

- **Status:** accepted (2026-12-15)
- **Date:** 2026-12-15
- **Deciders:** portfolio author
- **Basis:**
  - ADR-0019 (the grounding check, and its update: gpt-oss-120b checks in p50 1.5 s);
  - the kit's knowledge base: a conversational agent targets time to first token under
    1 s (`16-case-studies/02-conversational-agent.md`); "stream tokens so the user's wait
    is TTFT" (`00-interview-prep/04-whiteboard-exercises.md`);
  - AWS docs read 2026-12-15: Lambda response streaming
    (`configuration-response-streaming.html`: "Lambda supports response streaming on
    Node.js managed runtimes"; other languages use a custom runtime or the Lambda Web
    Adapter; 200 MB; the first 6 MB uncapped, then 2 MBps; no function URL streaming in
    a VPC); custom runtimes (`runtimes-custom.html`:
    `Lambda-Runtime-Function-Response-Mode: streaming`, chunked encoding, the
    `Lambda-Runtime-Function-Error-Type` and `-Body` trailers);
  - the HTTP prelude for a function URL (`application/vnd.awslambda.http-integration-response`,
    a JSON object with `statusCode`, `headers`, `cookies`, then 8 NUL bytes) as the AWS
    Rust runtime sends it (`lambda_runtime` 0.8.1, `src/streaming.rs`); the Lambda docs
    pages read do not describe it;
  - output guardrails on streams: NeMo Guardrails (checks chunks of the stream), OpenAI
    Guardrails (checks in parallel and accepts that text may show before a block), Akka's
    guide (release a unit only after its verdict; fail closed).

## Context

The visitor sees nothing until DeepSeek has written the whole answer and gpt-oss has
checked it: 7.5–9 s on the live chat for a three-sentence answer (2026-12-15). Production
chats show the first words in about a second. Two things decide how close this chat can
get: how a Python Lambda streams at all, and what may be shown before it is checked.

Constraints: the threat model's rule that no model text reaches the visitor unchecked
(T3, T11); the cost ceiling (`daily_model_calls`); no managed service running 24/7
(ADR-0001); the function URL stays the only endpoint.

## Step 1 — Options

**How to stream from Python:**

1. **A. Lambda Web Adapter** (AWS Labs): a layer whose binary runs as the runtime client
   and proxies to a web server the app starts (`AWS_LWA_INVOKE_MODE=response_stream`).
2. **B. Our own runtime client** in the standard library: the managed Python 3.13 runtime
   starts it through `AWS_LAMBDA_EXEC_WRAPPER`, and it streams to the Runtime API itself.
3. **C. Rewrite the handler in Node.js**, the one runtime that streams natively.

**What to show before the check:**

1. **D. Tokens as written,** checked afterwards (and taken back if the check fails).
2. **E. Whole sentences, in parts; each part shown only once the text up to its end
   passes the code checks and the grounding check.**
3. **F. Each sentence checked alone,** in parallel.

## Step 2 — Evaluation criteria

| Criterion | Weight | How it is measured |
|---|---|---|
| Nothing unchecked reaches the visitor | 35% | the threat model's rule; what a failed check leaves on the page |
| Time to the first text | 25% | live calls with the deployed models |
| Same checks as measured | 15% | does the check read what ADR-0019 calibrated (whole answers)? |
| Supply chain and code owned | 15% | third-party binaries; lines we maintain and test |
| Cost | 10% | model calls per answer, against `daily_model_calls` |

## Step 3 — Analysis

- **A** works and is maintained by AWS Labs, but adds a binary layer from another account
  to a function with Bedrock permissions, a web server process inside the function, and a
  second way to run the app locally.
- **B** is about 150 lines (`stream_runtime.py`), tested against a fake Runtime API and run
  inside the official `public.ecr.aws/lambda/python:3.13` image with its emulator. Its risk:
  the prelude format is not on the Lambda docs pages read; it is what AWS's Rust runtime
  and the Web Adapter send.
- **C** rewrites retrieval, the gate and the checks, or adds a Node.js proxy and a second
  function.
- **D** shows text the check may then block: a visitor can read and copy an injected claim
  before it is taken back (OpenAI's guardrails accept this; the threat model does not).
- **F** checks a sentence without the ones before it ("isso", "nesse caso"), which the
  calibration never measured, and costs one call per sentence.
- **E** checks the text up to each part's end, so the last check reads the whole answer,
  as calibrated. Parts grow with the check's latency, and at most 3 checks run.

Measured 2026-12-15, three questions, DeepSeek V3.2 streaming and gpt-oss-120b checking,
called locally (us-east-2):

| | First text shown | Whole answer | Checks |
|---|---|---|---|
| Buffered (live chat, one question, warm) | — | 9.1 s in the function | 1 |
| Streamed, E | 3.1 to 5.5 s | 7.5 to 8.4 s | 3 per answer |

The first part waits for the search, DeepSeek's first token (0.6–1.2 s), its first
sentence (DeepSeek writes about 25 tokens a second) and the check (1.0–1.5 s).

## Step 4 — Decision

**B and E:** our own runtime client streams NDJSON events from `POST /api/ask/stream`; the
answer goes out in parts of whole sentences, each shown only once the text up to its end
passes every check (`stream.py`). `streaming` in `infra/legal-chat` (default true) sets the
function URL to `RESPONSE_STREAM` and `AWS_LAMBDA_EXEC_WRAPPER`; false restores the
buffered path, which stays in the code (`POST /api/ask`, `handler`).

- **What a failed check leaves:** if the first part fails, "sources only", as before. If
  a later part fails, the checked parts stay, followed by a line saying the rest could
  not be checked, and the sources (kind `partial`). Nothing shown is taken back.
- **Text with no citation** is held until a cited sentence arrives; an answer that never
  cites is never shown.
- **Cost:** each check takes one of the day's model calls; an answer takes up to 4 (one
  to write, three to check), so `daily_model_calls = 100` covers at least 25 answers a
  day. The ceiling in dollars does not change: it counts calls, and a check is the
  cheaper call (about US$ 0.0004 against 0.0013).

**Review triggers:**

- AWS documents a different prelude, or a Python managed runtime streams natively;
- the first text takes more than 5 s at p50 on the live chat;
- partial answers above 5% of written ones.

## Consequences

- **Positive:** the first checked sentence shows in about 3–5 s instead of the whole
  answer in 7–9 s; the rule "nothing unchecked is shown" holds.
- **Negative:**
  - the function owns its runtime client: a Lambda runtime change could break it (the
    rollback is `streaming = false`);
  - three checks per answer instead of one: fewer answers fit in the daily cap;
  - a `partial` answer is new to the visitor;
  - the first text still waits for a check: about 2 s more than an unchecked stream.
- **Follow-up:** measure the first-text time on the live chat over the golden set; a
  faster answer model (DeepSeek writes about 25 tokens a second) would cut it most.

## Measured live (2026-12-15)

- **Deploy incident.** The first deploy left every answer as sources only:
  `ConverseStream` needs `bedrock:InvokeModelWithResponseStream`, and the role and its
  boundary granted `bedrock:InvokeModel` only. The local tests ran with a person's
  credentials, so they did not catch it. Both now grant the two actions.
- **Sample.** 20 golden questions (every fourth row with expected sources, plus q042)
  through the deployed `/api/ask/stream`, from Brazil, on warm and cold instances. The
  daily cap of 100 model calls allows about 25 answers a day, so the full set was not
  run.

| Measure | Value | Trigger |
|---|---|---|
| First text, p50 | 4.1 s | above 5 s |
| First text, p90 | 7.4 s | |
| First text, max | 22.3 s | |
| Whole answer, p50 | 5.9 s | |
| Written answers | 18 of 20 | |
| Partial answers | 1 of 19 written (q061) | above 5% |
| Sources only | 1 (q042, ungrounded) | |

- **Neither trigger fires on p50,** but the partial rate (1 of 19, about 5%) sits on the
  line: with 20 rows, one answer more or less moves it by 5 points. Re-measure on more
  rows before acting on it.
- **The slow tail is the answer model.** The two slow answers (15 s and 22 s) waited 12
  and 15 s for DeepSeek's first token; their checks took 0.7–2.2 s.
- **Checks per answer:** 1 to 3 (mean 2.0).
- **q042 ("negativado sem aviso"):** retrieval now brings CDC art. 43 (rank 5, parent-child
  parts, `docs/evals/legal-chat-retrieval.md`), but DeepSeek answers from Súmula 404
  alone. Live, the check blocked the first sentence. Locally, two runs were shown in
  full, and neither cited art. 43 § 2º, the rule that the person must be told in
  writing.
