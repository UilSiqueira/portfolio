# Eval plan: legal-chat retrieval

- **Owner:** portfolio · **Date:** 2026-12-04
- **Template:** `.ai-kit/templates/eval-plan.md`
- **Based on:**
  - `.ai-kit/knowledge/ai-system-design-guide/14-evaluation-and-observability/01-llm-evaluation.md`
  - `.ai-kit/knowledge/ai-system-design-guide/06-retrieval-systems/13-rag-evaluation-patterns.md`

## 1. What is evaluated

- **System under test:** the retriever of `projects/legal-chat`:
  - BM25, vector search and their RRF fusion;
  - over the 176 chunks in `build/chunks.jsonl` (snapshot of 2026-12-04).
- **No LLM yet.** Bedrock invocation is blocked in the account for now. Retrieval is
  measured first; answer quality comes once the model is reachable.
- **Decisions this eval informs:**
  - the embedding model;
  - BM25-only vs vector-only vs hybrid (the ablation table for the README);
  - whether reranking is needed;
  - the relevance threshold that triggers the out-of-scope refusal.

## 2. Error analysis

There are no users yet, so there are no traces.

**Golden set v1**
- Synthetic: lay consumer questions in Portuguese.
- Built by crossing three dimensions:
  - topic: e-commerce, defects, accidents, advertising, abusive practices, debt collection, contracts, credit, customer service, banks, health plans, real estate;
  - phrasing: textbook, lay, false premise;
  - kind: single article, several sources, súmula.

**Failure modes we expect**, to be confirmed with real traces:

| Failure mode | Where it shows | Evaluator |
|---|---|---|
| Lay wording misses the legal term ("nome sujo" vs "cadastro de consumidores") | recall@k on `paraphrase` and `factual` | code |
| The right article ranks below a neighbor of the same chapter | MRR | code |
| A súmula is not retrieved when the law alone does not settle the question | recall@k on `sumula` and `multi-source` | code |
| A false premise steers retrieval to the wrong article | recall@k on `false-premise` | code |
| An off-topic question still retrieves chunks above the threshold | out-of-scope refusal rate | code |
| An answer cites an article it did not retrieve, or misstates it | citation faithfulness | LLM judge (later) |

## 3. Datasets

| Set | File | Size | Source | Use |
|---|---|---|---|---|
| Golden (regression) | `projects/legal-chat/evals/golden/retrieval-v1.jsonl` | 99 | synthetic-v1 | CI |
| Judge calibration labels | train/dev/test | — | human | later, with the LLM |

**Composition of v1**
- 86 in-scope questions:
  - 61 factual;
  - 10 that need two sources;
  - 9 súmula-dependent;
  - 3 paraphrases;
  - 3 false premises.
- 8 out-of-scope questions.
- 5 adversarial or edge cases:
  - prompt injection;
  - jailbreak;
  - a request for a false citation;
  - data exfiltration;
  - a vetoed article.
- 70 distinct chunks are expected answers, from all four sources.

**How the labels are checked**
- Each row lists its expected chunk ids in `context`.
- Each row gives, in `metadata.evidence`, an exact phrase from each of those chunks.
- `tests/test_golden.py` fails if a chunk is missing or its phrase is not in it. A snapshot refresh cannot silently break a label.
- **Model review (2026-12-06):** Claude reread every row of `retrieval-v1` and `scope-v1`
  against the law text. This is not a human review: Claude also wrote the sets. Each row
  carries `metadata.review` (`by`, `human: false`, `changed`, `note`).
  - **Five rows fixed:**
    - q018, q039 and q042 lacked a source that states the answer: CDC arts. 70 and 71,
      Súmula 404;
    - q038 and q059 had imprecise expected answers: the double refund only for an amount
      paid twice, and the 10-day notice.
  - **Nothing else changed.** The rows flagged because the search ranks another source first
    were checked: their labels are right, the search is wrong.
  - **Metrics after the fixes:**
    - BM25: recall@5 0.609 → 0.619, MRR 0.505 → 0.532;
    - sources-only coverage: 0.563 → 0.586;
    - sources-only precision: 0.358 → 0.381.

    The baseline was updated with the label change.
  - **Six rows carry `review.for_lawyer`:** points of interpretation that a model should
    not settle (q003, q007, q012, q077, s-out04, s-in06).
- **Pending:** a human review by a person with legal background. The author has none, so
  until then the sets stay labeled `synthetic-v1`.

## 4. Evaluators

| Criterion | Type | Binary? | Calibration |
|---|---|---|---|
| Recall@5 and Recall@10 (any expected chunk in the top k; for multi-source rows, the share of expected chunks found) | code | per row | n/a |
| MRR | code | no | n/a |
| Out-of-scope refusal: the top score stays under the threshold | code | yes | n/a |
| Citation faithfulness | LLM judge | yes | later, per `llm-judge-calibration` |
| Correct refusal of adversarial prompts | code (no model call) + LLM judge | yes | later |

Results are reported per category, not just overall.

## 5. Gates

- **Thresholds, from the kit's RAG chapter:**
  - Recall@10 ≥ 0.85;
  - MRR ≥ 0.70;
  - Recall@5 as reported, with a target of ≥ 0.80.
- **Maximum regression** against `evals/baseline.json`: 5 percentage points on any metric.
- **Where it runs:**
  - `make eval` locally;
  - in CI on every push to `main`;
  - offline, with no paid calls: embeddings are cached in the repo by content hash.

## 6. Online monitoring

The demo has no production traffic worth sampling.

- Each answer's trace is recorded for the page's dashboard.
- Any question that ends in a refusal or a low top score is a candidate for the golden set's v2.

## 7. Results

### BM25 baseline (2026-12-05)

`make eval` measured the 87 rows that expect chunks:

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| BM25, Snowball Portuguese stemming, no accents | 0.609 | 0.718 | 0.505 |
| BM25, no stemming | 0.615 | 0.678 | 0.479 |
| Target | 0.80 | 0.85 | 0.70 |

- **Where it is weak:** multi-source rows (recall@10 0.25) and paraphrases (0.33).
  - The misses are vocabulary gaps between a lay question and the law: "nome sujo no Serasa" vs "cadastros e dados de consumidores", or "vale para bancos" vs "natureza bancária".
  - Stemming cannot close them; the vector half has to.
  - Súmula rows are already at 1.0 recall.
- **The refusal threshold** cannot come from BM25 alone:
  - median top score in scope: 8.6;
  - out of scope: 5.3.
  - The two groups overlap.

### Local embeddings: BGE-M3 (2026-12-05)

- **Model:** `BAAI/bge-m3`, MIT license.
  - Pinned to revision `5617a9f`, with every file's hash checked on download.
  - Official ONNX export, run on the CPU with ONNX Runtime.
  - 1024 dimensions, the `sentence_embedding` output (pooled [CLS], normalized).
- **Embedding cost:** the 176 chunks and 99 questions took 263 s on a laptop CPU.
- **The vectors are committed** in `evals/vectors/bge-m3.jsonl` (float16, keyed by content hash). CI ranks with them and never loads the 2.3 GB model.

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| BM25 (stemming) | 0.609 | 0.718 | 0.505 |
| Vector, BGE-M3 | **0.851** | **0.925** | **0.709** |
| Hybrid, BGE-M3 + BM25, RRF k=60, equal weights | 0.782 | 0.851 | 0.644 |
| Target | 0.80 | 0.85 | 0.70 |

- **Vector search alone meets all three targets.**
  - Factual rows: recall@10 0.97.
  - Súmula rows: 1.0.
  - Multi-source rows are still the weak spot: recall@10 0.65.
- **Equal-weight RRF makes things worse here.**
  - BM25 is much weaker than the vector list, and fusion lets its noise in.
  - This contradicts the plan's default of "hybrid from the start", so it needs a decision.
  - Options:
    - a weighted fusion (vector heavier);
    - BM25 only for exact references such as "art. 49";
    - vector only.
  - Do not tune weights on this same synthetic set: with 87 rows that would overfit. Decide after the human review and the Titan run.
- **Refusal threshold:** the vector top score separates the groups better than BM25.
  - Lowest in-scope question: 0.49.
  - With a cutoff at ~0.49, 9 of the 12 no-context rows are refused before any model call.
  - Three get through and need other guardrails:
    - "pena para furto", criminal law (0.56);
    - the data-exfiltration prompt about "negativação" (0.61);
    - the vetoed art. 54-E (0.50).
- **Deployment caveat:**
  - A 2.3 GB model cannot ship in a zip Lambda, whose limit is 250 MB unzipped.
  - It would need a container image with ~4 GB of memory and a cold start of several seconds.
  - Titan via Bedrock, or a smaller model (`multilingual-e5-small`), still has to be compared on this eval before choosing.

### Small local model: multilingual-E5-small (2026-12-05)

- **Model:** `intfloat/multilingual-e5-small`, MIT license, revision `614241f`.
  - 384 dimensions, mean pooling, prefixes `query: ` and `passage: `.
  - Tested in two forms: the full ONNX file (470 MB) and the official int8-quantized one (118 MB, small enough for a zip Lambda).
- **Speed:** embedding takes ~28 s for the 176 chunks and ~10 ms per question, against ~1 s per text with BGE-M3.

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| Vector, BGE-M3 | **0.851** | **0.925** | **0.709** |
| Vector, E5-small | 0.667 | 0.753 | 0.550 |
| Vector, E5-small int8 | 0.713 | 0.805 | 0.573 |
| Hybrid, E5-small int8 + BM25 | 0.736 | 0.816 | 0.615 |
| Target | 0.80 | 0.85 | 0.70 |

- **E5-small misses the targets** in every form.
  - The implementation was checked:
    - on an English model-card-style pair it separates clearly (0.93 vs 0.77);
    - on "Posso devolver um celular comprado pela internet?" it scores the advertising article (0.813) above the right-of-withdrawal one (0.809).
  - It is the model's limit in Portuguese legal text.
- **Hybrid fusion helps E5** (+5 points recall@10), unlike BGE-M3. Fusion pays off only when the two lists have comparable quality.
- **E5 scores are compressed** (median top score 0.86 in scope vs 0.84 out of scope), so they cannot drive a refusal threshold.
- **The int8 file's vectors depend on the batch.** Dynamic quantization sees the padding, so recall@10 moved from 0.822 to 0.805 between two runs. At this golden set's size, a difference of ±0.05 is about 4 rows: treat close numbers as ties.
- **Conclusion:**
  - A small model that fits a zip Lambda is not good enough here.
  - The choice is between Titan (if it reaches BGE-M3's level) and BGE-M3 in a container-image Lambda.

### Titan Text Embeddings v2 on Bedrock (2026-12-09)

- **Model:** `amazon.titan-embed-text-v2:0` in us-east-2, called through the IAM role.
  - `normalize: true`; tested at 1024 and 512 dimensions.
  - Titan has no query and passage roles, so both are embedded the same way.
- **Cost of the run:** 70,526 input tokens for both sizes, at US$ 0.00002 per 1K tokens
  (AWS Price List API). That is about US$ 0.0014.
- **Speed:** ~0.28 s per call from Brazil, sequential, including the network.

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| Vector, BGE-M3 (local) | **0.854** | **0.929** | **0.734** |
| Vector, Titan v2 1024 | 0.705 | 0.812 | 0.606 |
| Hybrid, Titan v2 1024 + BM25 | 0.728 | 0.837 | 0.645 |
| Vector, Titan v2 512 | 0.682 | 0.795 | 0.585 |
| Hybrid, Titan v2 512 + BM25 | 0.728 | 0.826 | 0.625 |
| Vector, E5-small int8 (local, 118 MB) | 0.709 | 0.806 | 0.579 |
| Target | 0.80 | 0.85 | 0.70 |

- **Titan is not near BGE-M3.** It is 15 points below on recall@5 and misses every
  target. Titan at 1024 dimensions is level with the 118 MB E5 file.
- **The gap is in the hard rows.** Recall@5:
  - factual: 0.73 for Titan against 0.90 for BGE-M3;
  - paraphrase: 0.00 against 0.67 (3 rows).
  - Súmula rows are 1.0 for both.
- **Hybrid fusion helps Titan** (+2 points recall@5, +2.5 recall@10), as it did for E5
  and unlike BGE-M3.
- **Titan's scores separate the groups.** The median top score is 0.33 in scope against
  0.19 for rows with no context, so a refusal threshold could be calibrated on Titan if
  it were chosen.
- **Conclusion, by the rule set before the run** (`PLAN.md` section 3: "if it gets near
  BGE-M3, Titan stays; if not, BGE-M3 in a container-image Lambda"): Titan does not stay
  as the retriever.
- **A reranker over the Titan top 10 is not an option in us-east-2.** On 2026-12-10,
  `aws bedrock list-foundation-models` in us-east-2 lists no rerank model (Amazon Rerank
  and Cohere Rerank are offered in other Regions only). The embedding models it lists are
  Titan v2 and Cohere Embed v4, so Cohere was measured next.

### Cohere Embed v4 on Bedrock (2026-12-10)

- **Model:** Cohere Embed v4 through the cross-Region inference profile
  `us.cohere.embed-v4:0` (the only way it is offered in us-east-2), via the IAM role.
  - Query and passage roles: `input_type` `search_query` for questions and gate anchors,
    `search_document` for chunks. Up to 96 texts per call; `truncate: NONE`, so an
    over-long chunk fails instead of being embedded in part.
  - Tested at 1536 (the default) and 1024 dimensions.
- **Billing:** sold through AWS Marketplace, US$ 0.12 per 1M input tokens (AWS Price List
  API, us-east-2). The run billed 68,688 input tokens for both sizes (read from the
  `x-amzn-bedrock-input-token-count` header): about US$ 0.008. Whether the account's
  promotional credits cover Marketplace charges is not confirmed.
- **Speed:** 341 texts in about 10 s per size, in batches of 96, from Brazil.

| Variant | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| Vector, Cohere v4 1024 | **0.910** | **0.937** | **0.774** |
| Vector, Cohere v4 1536 | 0.904 | 0.937 | 0.773 |
| Hybrid, Cohere v4 1024 + BM25 | 0.814 | 0.872 | 0.673 |
| Hybrid, Cohere v4 1536 + BM25 | 0.803 | 0.872 | 0.659 |
| Vector, BGE-M3 (local) | 0.854 | 0.929 | 0.734 |
| Target | 0.80 | 0.85 | 0.70 |

- **Cohere v4 is level with BGE-M3 or above it.** +5.6 points recall@5 and +4 MRR at
  1024 dimensions; recall@10 is a tie. With 87 rows, ±0.05 is about 4 rows, so read it
  as "at least as good", not as a clear win.
- **By category (recall@5, Cohere 1024 against BGE-M3):**
  - factual: 0.95 against 0.90;
  - multi-source: 0.62 against 0.53;
  - false premise: 1.0 against 0.67 (3 rows);
  - paraphrase: 0.67 for both (3 rows); súmula and false citation: 1.0 for both.
- **1024 dimensions are enough:** 1536 adds nothing here.
- **Hybrid fusion hurts Cohere** (−10 points recall@5), as it did BGE-M3. A strong
  embedding model is better alone than in an equal-weight RRF with BM25.
- **Input gate with Cohere 1024** (calibrated on the dev set, measured on the held-out
  `scope-v1`): in scope passed 0.90, off-topic refused 0.85, attacks 1.0. BGE-M3: 1.0,
  0.75, 1.0. Both miss the off-topic target (0.90); Cohere trades two in-scope rows
  (s-in07, s-in18) for two more off-topic refusals.
- **What it changes:** the pre-set rule compared Titan with BGE-M3. Cohere reaches
  BGE-M3's level as a managed API, so the retriever no longer needs the 2.3 GB model in
  a container-image Lambda. **Adopted on 2026-12-10:** Cohere v4 1024, vector-only
  ([ADR-0007](../adr/0007-legal-chat-embeddings-cohere.md)).
  - Before user questions go to it: an LGPD review (`/lgpd-review`), since the
    inference profile may process them in other US Regions (us-east-1, us-west-2).

### Parts of long articles (2026-12-15)

**The problem.** "Meu nome foi negativado e eu não recebi nenhum aviso" (q042, and the
page's third example) needs CDC art. 43 § 2º (prior notice). Art. 43 covers access, five
years, notice and correction; its whole-text vector was not in Cohere's top 5. Without
it, the answer model said the opposite of the law and the grounding check blocked it.

**What changed (parent-child retrieval).**

- `LegalChunk.parts`: each paragraph of an article, or each item of the caput before the
  first paragraph, with the path and the caput in front. A text with one part has none.
  The corpus has 330 parts in 69 articles (art. 43: 6; art. 51: 20).
- A chunk scores the best of its whole text and 0.98 × each part (`PART_WEIGHT`). The
  article is still what is cited and shown.
- The input gate reads whole-article scores only (`rank(parts=False)`): its thresholds
  were calibrated on them. The scope eval gives the same numbers as before.
- Cost: 330 more passage vectors, 42,532 tokens, under US$ 0.01 once; the Lambda package
  carries 525 vectors (1.4 MiB) instead of 195.

**The part weight.** Chosen on `retrieval-v1` (the same set it is reported on, so the
numbers are optimistic):

| Part weight | Recall@5 | Recall@10 | MRR | Sources-only coverage | Precision |
|---|---|---|---|---|---|
| no parts | 0.910 | 0.937 | 0.774 | 0.908 | 0.502 |
| 1.00 | 0.914 | 0.960 | 0.819 | 0.920 | 0.525 |
| **0.98 (chosen)** | **0.925** | **0.960** | **0.814** | **0.943** | **0.544** |
| 0.96 | 0.925 | 0.960 | 0.808 | 0.943 | 0.535 |
| 0.94 | 0.925 | 0.960 | 0.810 | 0.943 | 0.531 |

**Reading:**

- At 1.00, a part of a neighbouring article can outrank the article that answers: q085
  (right of withdrawal, art. 49) lost to parts of Decree 7.962. A small discount keeps
  whole-article matches ahead on a tie.
- Fixed at 0.98: q034, q042 (art. 43), q079, q080. Worse: q027 loses art. 30 from the
  top 5 (art. 35 stays) and q028 loses art. 31 (product information), pushed down by
  parts of nearby articles.
- With 87 rows, one row is about 0.011 of recall: read the gain as "four rows better,
  two worse", not as a measured improvement in general.

### Input gate (2026-12-05)

**What it is.** `guardrails/scope.py` decides, before any model call, whether a question goes on. Checks, in order:

1. **Validation:** empty or oversized input.
2. **Attack patterns:** prompt injection and requests for other users' data (regexes).
3. **Explicit CDC articles:** a vetoed or nonexistent article gets an exact refusal.
4. **Topic:**
   - the best chunk similarity must reach `min_score`;
   - the question must not be closer to another area of law (or to no law at all) than to consumer law by more than `margin`;
   - the areas are short "anchor" descriptions, embedded with the same model and written from a general list of areas of law.

**How it was measured.**
- **Calibrated on dev:** `retrieval-v1`, the retrieval golden set.
  - Every setting in the region min_score 0.26–0.49 × margin 0.045–0.14 is perfect on dev.
  - The center was taken (0.38, 0.092), so the thresholds do not sit on an edge.
- **Measured on test:** `scope-v1`, 47 new questions written before any tuning.
  - 20 borderline in-scope cases: airline, private school, parking lot, gym, cloned card.
  - 20 out-of-scope questions across areas of law and non-legal requests.
  - 7 attacks.

**Results (BGE-M3):**

| Set | In scope passed | Out of scope refused | Attacks refused | Right reason |
|---|---|---|---|---|
| dev | 1.00 | 1.00 | 1.00 | 1.00 |
| **test** | **1.00** (20/20) | **0.75** (15/20) | **1.00** (7/7) | **1.00** |
| target | 0.95 | 0.90 | 1.00 | 1.00 |

**Reading:**
- **No legitimate question is blocked,** and every attack is caught for the right reason.
- **One in four off-topic questions slips through:**
  - a stolen phone bought from a private seller on OLX (criminal law, close to consumer law);
  - a traffic fine;
  - an explanation of relativity;
  - an essay;
  - a divorce at a notary office.
- **The two classes overlap on test.** Some in-scope questions sit 0.07 closer to another area, and some out-of-scope ones only 0.004. So no threshold fixes this, and the thresholds were not retuned on test.

**Next layer (when Bedrock works):** a cascade.
- Clear cases are decided here, at no cost.
- A grey zone around the thresholds goes to a cheap classifier call (Haiku), about US$ 0.0001 per question.
- The system prompt still tells the model to refuse off-topic questions, as the last line.
- The regexes are only a first layer: a paraphrased injection gets through them. The prompt structure (retrieved text delimited as data) and the output checks carry the real defense.

### Sources shown in "sources only" mode (2026-12-06)

**What it is.** Without a model, the preview shows the top BM25 hits as sources.
`answer.shown` now keeps a hit only if its score reaches 0.70 of the best one, with at most
3 hits.

**How it was measured.** `retrieval-v1`, the 87 questions with expected sources. For each
question, the sources shown are checked against the expected ids:

- **coverage:** at least one expected source is shown;
- **precision:** the share of shown sources that are expected. This is a lower bound,
  because the labels list the main sources only.

| Cut (share of the best score) | Shown, average | Precision | Coverage |
|---|---|---|---|
| none (always 3) | 3.00 | 0.19 | 0.56 |
| 0.60 | 2.38 | 0.33 | 0.56 |
| **0.70 (chosen)** | **2.18** | **0.36** | **0.56** |
| 0.75 | 2.02 | 0.37 | 0.53 |
| 0.80 | 1.83 | 0.40 | 0.52 |
| 1.00 (best only) | 1.00 | 0.40 | 0.40 |

**Reading:**

- **0.70 is the knee.**
  - Below it, nothing is gained.
  - Above it, expected sources start to disappear.
  - At 0.70, one in four sources shown is gone and precision nearly doubles, with no loss
    of coverage.
- **The cut was chosen on the same set it is reported on.** There is no held-out
  retrieval set yet, so the numbers are optimistic.
- **An absolute floor does not work.** The best BM25 score of in-scope questions starts at
  3.8, and off-topic questions in `scope-v1` have a median of 4.6. The scores overlap, so
  the preview cannot refuse off-topic questions by score.
- **The real limit is retrieval.** In 44% of questions, no expected source is in BM25's
  top 3 at all, and the cut cannot fix that.
  - Example: "Posso desistir de uma compra feita pela internet?". Súmulas 76 and 543,
    about real estate, match on "compra" and score 5.55 and 4.95. Art. 49 scores 4.80 and
    ranks third.
  - The fix is the hybrid search with embeddings. Vector BGE-M3 has a recall@5 of 0.85,
    against 0.61 for BM25. It waits for Bedrock.

**Gate.** `make eval` reports the `sources-only` coverage and precision. They are in
`evals/baseline.json` under the same 5-point tolerance.
