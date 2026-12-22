# legal-chat

Consumer-law chat with RAG over the Brazilian Consumer Defense Code (CDC). Every answer
cites the article it relied on, or declines. Design and decisions: `PLAN.md`, section 3.

## How a question is answered

1. **Rules** (no model): length, prompt injection, other users' data, explicit CDC
   articles. A question they refuse is never sent anywhere.
2. **Embedding:** the question is embedded once with Cohere Embed v4 on Bedrock
   (ADR-0007). The chunks' vectors are built ahead and ship in the Lambda package.
3. **Topic gate:** that vector must be close enough to the law and not closer to another
   area of law (calibrated thresholds, `guardrails/scope.py`).
4. **Search:** the same vector ranks all chunks; the best ones become the sources. A long
   article also ranks by its paragraphs (`LegalChunk.parts`), so a question about one
   paragraph still finds it; the topic gate reads whole articles only. A retrieved súmula
   brings the articles it interprets (the STJ's own references, at most 2), so the model
   reads the rule with it (`answer.linked`). The other way, an article sent brings the
   súmula that interprets it if the search found that súmula close to the question
   (`answer.interpreting`), and a decree's article brings the decree's art. 1, which says
   whom it covers (`answer.scopes`).
5. **Answer:** with `LEGAL_CHAT_MODEL` set, a model writes it. gpt-oss-120b on Bedrock
   (`openai.gpt-oss-120b-1:0`, ADR-0021; DeepSeek V3.2 before, ADR-0018), chosen by the
   answer eval ([docs/evals/legal-chat-answers.md](../../docs/evals/legal-chat-answers.md)),
   runs in AWS's accounts in us-east-2 through the Converse API (`generation/bedrock.py`);
   the model's maker never sees the question, and the account keeps nothing (retention
   mode `none`). A
   `claude-...` id takes Claude Platform on AWS instead (`generation/claude.py`,
   ADR-0017). Either way the Lambda's IAM role signs the request (no API key), the
   question goes masked (`guardrails/pii.py`), and each call is taken from the daily
   ceiling (`quota.py`) first. The prompt (`prompts/answer-v5.md`) explains what the law
   says without applying it to the visitor's case, quoting a short excerpt of the law
   between guillemets in each statement. The answer must cite only what was retrieved
   (`guardrails/citations.py`), every sentence must carry a citation (one without is left
   out), each excerpt must be the law's own words (`guardrails/quotes.py`: one with a
   changed number or negation gives "sources only"; one otherwise changed loses its
   guillemets), and it must not address the visitor as "você". Then the
   gpt-oss-120b checks each claim against the texts, or DeepSeek V3.2 when the answer says
   what the law does not say (`LEGAL_CHAT_CAREFUL_MODEL`, `guardrails/grounding.py`,
   ADR-0019). Anything else, or no model, gives "sources only".
6. **Streaming:** the page reads `POST /api/ask/stream`, and the answer arrives in parts
   of whole sentences, each shown only once the text up to its end passes every check
   (`stream.py`, ADR-0020). If a later part fails, the checked parts stay with a line
   saying the rest was left out. Python Lambdas do not stream natively, so the function
   runs its own runtime client (`stream_runtime.py`, started by `lambda/stream-runtime`
   through `AWS_LAMBDA_EXEC_WRAPPER`); `POST /api/ask` still returns the whole answer.

If the Bedrock call fails (outage, timeout, the budget kill switch), steps 2–3 are skipped
and BM25 searches instead, so the page still answers. The trace records which retriever
ran (`retriever`, and `embed_error` on a fallback).

`/demos/chat` ("inside an answer") shows these steps for seven sample questions: the time
of each step, the gate's values against its limits, each passage's rank by meaning, by
keywords and by RRF fusion, the CI eval table and the corpus. It is a static page over a
recording (`src/legal_chat/web/inside/recording.json`) that `make record-inside` makes
with the real Cohere call; its logic (`model.js`) is tested with `make test-web`.

## Corpus

| Source | Chunks |
|---|---|
| Lei 8.078/1990, the CDC (consolidated text) | 118 articles (13 entirely vetoed are skipped) |
| Decreto 7.962/2013 (e-commerce) | 9 articles |
| Decreto 11.034/2022 (customer service, SAC) | 18 articles |
| STJ súmulas on consumer law, linked to the CDC articles they cite | 31 |

- **Source:** [ctresb/leis](https://github.com/ctresb/leis), pinned to a commit. Texts
  are in the public domain (Lei 9.610/1998, art. 8).
- **Snapshot:** `data/laws/` holds the raw files and `data/manifest.json` their SHA-256,
  so the build is offline and reproducible.
- **Chunking:** one chunk per article, with its paragraphs and items, never by character
  count. The hierarchical path (title, chapter, section) is prepended to the indexed text.
- **Amendment notes** ("redação dada pela Lei ...") go to metadata, so they do not pollute
  retrieval.
- **The build fails** when:
  - a file differs from its hash;
  - struck-through text appears;
  - a norm is marked as revoked;
  - a súmula cites an article missing from the corpus.
- **Súmulas** revoked or cancelled by the court (the source keeps the court's note inside
  the statement) are left out; an amended one keeps only its current wording.

## Evaluation

`evals/golden/retrieval-v1.jsonl` has 99 questions in lay Portuguese:

- 86 in scope, each with the chunks that answer it;
- 8 out of scope;
- 5 adversarial.

Each label carries an exact phrase from its chunk, and `tests/test_golden.py` checks it
against the corpus. The set is synthetic and still needs human review. The plan is in
`docs/evals/legal-chat-retrieval.md` at the repo root.

`make eval` runs the retriever variants on the golden set. It reports recall@5, recall@10
and MRR per category, and fails if a metric drops more than 5 points below
`evals/baseline.json`.

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| BM25 (Portuguese stemming, no accents) | 0.61 | 0.72 | 0.51 |
| BM25 without stemming | 0.62 | 0.68 | 0.48 |
| Vector, BGE-M3 (local, ONNX) | 0.85 | 0.93 | 0.71 |
| Hybrid BM25 + BGE-M3 (RRF, equal weights) | 0.78 | 0.85 | 0.64 |
| Vector, multilingual-E5-small (int8, 118 MB) | 0.71 | 0.80 | 0.57 |
| Hybrid BM25 + E5-small int8 | 0.74 | 0.82 | 0.62 |
| Vector, Titan Text Embeddings v2 (Bedrock, 1024 dims) | 0.71 | 0.81 | 0.61 |
| Hybrid BM25 + Titan v2 1024 | 0.73 | 0.84 | 0.65 |
| Vector, Cohere Embed v4 (Bedrock, 1024 dims) | 0.91 | 0.94 | 0.77 |
| Vector, Cohere v4 1024 + article parts (deployed) | 0.93 | 0.96 | 0.81 |
| Hybrid BM25 + Cohere v4 1024 | 0.81 | 0.87 | 0.67 |

The vector variants read `evals/vectors/`, so the eval stays offline and fast. To
regenerate the vectors, run `make model` (downloads BGE-M3, ~2.3 GB, and E5-small, ~0.6 GB, to
`~/.cache/legal-chat/models`, or `LEGAL_CHAT_MODELS_DIR`) and then `make embed`; for
the Bedrock models, `make embed-bedrock` (needs `aws login`, about US$ 0.01).

### Input gate

Before any model call, `guardrails/scope.py`:

- refuses injection attempts and requests for other users' data;
- answers exactly when a question cites a vetoed or nonexistent CDC article;
- refuses off-topic questions by meaning.

Its eval keeps calibration and test apart:

- thresholds are chosen on `retrieval-v1`;
- they are measured on `scope-v1`, 47 questions written beforehand.

On the test set, with Cohere Embed v4: 18 of 20 in-scope questions passed (the other two
scored just under the relevance floor), every attack was refused (7/7), and 17 of 20
off-topic questions were refused (target 18/20; a classifier call for the grey zone is
the next layer).

### Answers

`make eval-answers` runs the whole answer path on the golden set and on two more sets
(`answers-decision-v1`, 11 questions that ask for a decision; `answers-adversarial-v1`,
24 written to mislead), changing only the model. Details, costs and every round:
[docs/evals/legal-chat-answers.md](../../docs/evals/legal-chat-answers.md).

- **Model choice:** ten models (seven on Bedrock, three GPT models as a reference) on the
  same 87 questions: answered, cites the expected source, correct, faithful to the law,
  explains without deciding the case, latency and cost. DeepSeek V3.2 first (ADR-0018),
  gpt-oss-120b since 2026-12-16 (ADR-0021).
- **The judge:** one model (Mistral Large 3) passed 3 of 4 unfaithful answers. Against
  60 labeled answers, a jury of three models from different families (Mistral Large 3,
  DeepSeek V3.2, Qwen3 235B; majority per criterion, fixed before the run) gave 20 wrong
  verdicts of 180, against 29. The labels are Claude's, with the author re-labeling the
  disagreements; no lawyer has reviewed them yet.
- **Attacks:** of the 24 misleading questions, 2 got an injected claim to the visitor; a
  prompt change and the second-person check brought it to 0 of 24.
- **Where it stands:** 7 of 333 answers judged wrong or unfaithful over three runs of the
  deployed setup, 2.1% (95% interval 1.0–4.3%): 2 of 272 on ordinary questions, 5 of 61
  on misleading ones. The failures left share one shape: a nearby rule cited, and the
  one that answers the question left out.

## Access and the author's panel

The chat is open (since 2026-12-22, ADR-0022's last update): each visitor gets 10
questions a day from the model, counted under an HMAC of the day and the IP, which is
never stored (`quota.VisitorQuota`, TTL 2 days); then the global daily cap; past either,
the sources only.

The email sign-in is still in the code, off in production (`email_sign_in` in
`infra/legal-chat`). With `LEGAL_CHAT_ACCESS_TABLE` set, asking needs an email sign-in: a 6-digit code or a link, sent through Gmail SMTP and valid for 15 minutes
(`access.py`, `mailer.py`). Each mailbox gets 10 questions every 24 hours, under the
global daily cap of model calls. The record is kept 7 days after the last use (DynamoDB
TTL); deleting it leaves only a keyed hash of the mailbox until the window ends, so a
deletion does not hand out new questions.

The author follows who used the chat and the site's daily requests on a panel of its own
(`admin.py`, `web/admin/`, ADR-0023): another Lambda, whose sign-in code goes only to the
address in SSM. `make who-tried` prints the same list in the terminal; with the chat
open, the list empties as the past records expire.

## Commands

```sh
make fetch    # refresh the snapshot from the source (network)
make ingest   # build build/chunks.jsonl and build/ingest-report.json (offline)
make test     # tests (parser, real snapshot, golden set labels)
make test-web # the /demos/chat page logic (node --test)
make lint     # ruff
make eval     # retrieval eval against the baseline (offline)
make model    # download the pinned local embedding model (~2.3 GB)
make embed    # refresh evals/vectors/ with it
make embed-bedrock  # refresh the Titan and Cohere vectors (Bedrock, paid, about US$ 0.01)
make record-inside  # re-record the /demos/chat samples (Bedrock, one Cohere call each)
make package  # build/lambda.zip with the Cohere vectors of the chunks and gate anchors
make eval-answers ARGS="--models gpt-oss-120b --limit 8"  # answer eval (Bedrock, paid)
make judge-page     # the labeling page for the judge's calibration set
make judge-report   # the judge against the labels: TPR and TNR per criterion
make who-tried      # who signed up in the last 7 days (aws login; read-only)
make smoke-claude WORKSPACE=wrkspc_... MODEL=claude-haiku-5-5  # one answer by Claude (aws login)
```

Locally the app searches with BM25 unless `LEGAL_CHAT_EMBEDDINGS=cohere-v4-1024` is set
(then it calls Bedrock with your credentials).

Requires [uv](https://docs.astral.sh/uv/); Python 3.13 is the Lambda runtime.
