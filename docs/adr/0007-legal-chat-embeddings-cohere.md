# ADR-0007: legal-chat embeddings: Cohere Embed v4 on Bedrock, vector-only retrieval

- **Status:** accepted (2026-12-10). The Bedrock retention mode is `none` in us-east-2
  since 2026-12-10; its effect on cross-Region processing is still to confirm with AWS.
- **Date:** 2026-12-10
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`);
  - the retrieval eval: [docs/evals/legal-chat-retrieval.md](../evals/legal-chat-retrieval.md);
  - the data-protection review: [docs/governance/data-protection-legal-chat.md](../governance/data-protection-legal-chat.md).

## Context

The chat finds the law text for a question by meaning: an embedding model turns the
question and each of the 176 chunks into vectors, and the nearest chunks go to the
answer. Anthropic offers no embedding model, so the model comes from elsewhere.

The plan's default was Titan Text Embeddings on Bedrock, with a rule set before the run:
if Titan gets near BGE-M3 (the best local model), Titan stays; if not, BGE-M3 in a
container-image Lambda. Titan did not get near (recall@5 0.71 against 0.85). Bedrock in
us-east-2 offers one more embedding model, Cohere Embed v4, and no rerank model.

Constraints: total budget about US$ 7–9 per month, no service running 24/7, us-east-2.

## Options

1. **Cohere Embed v4 on Bedrock, 1024 dims, vector-only.** One Bedrock call per question
   through the US cross-Region profile `us.cohere.embed-v4:0`; chunk vectors built once
   and shipped with the Lambda.
2. **BGE-M3 (ONNX) in a container-image Lambda.** No external call; the 2.3 GB model
   loads in the function.
3. **Titan Text Embeddings v2 on Bedrock** (the plan's default), hybrid with BM25.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Retrieval quality | high | recall@5, recall@10, MRR on `retrieval-v1` (87 rows) |
| Input gate quality | medium | held-out `scope-v1`: in scope passed, off-topic refused |
| Latency and cold start | medium | per-call time; package size |
| Cost | medium | per question and per month at demo traffic |
| Operations | medium | what must be built, pinned and kept running |
| Risk | medium | data protection, lock-in, billing |

## Analysis

| Criterion | 1. Cohere v4 | 2. BGE-M3 container | 3. Titan v2 |
|---|---|---|---|
| Recall@5 / @10 / MRR | **0.91 / 0.94 / 0.77** | 0.85 / 0.93 / 0.73 | 0.73 / 0.84 / 0.65 (hybrid) |
| Gate, held-out (in scope / off-topic) | 0.90 / 0.85 | 1.0 / 0.75 | not calibrated |
| Latency | one network call per question | no call, but a cold start loading a 2.3 GB model and several GB of memory | one network call |
| Cost | US$ 0.12 per 1M tokens: a question of ~30 tokens costs about US$ 0.000004; re-embedding the corpus about US$ 0.004 | Lambda memory and duration for a large function; ECR storage | US$ 0.02 per 1M tokens |
| Operations | zip Lambda; model pinned by ID | container build, image in ECR, model download in CI | zip Lambda |
| Risk | questions leave the function to Bedrock (US Regions); billed through AWS Marketplace; vendor lock-in limited to one re-embedding | none beyond the Lambda | as Cohere, but AWS-billed |

- With 87 rows, ±0.05 is about 4 rows: Cohere is "at least as good as BGE-M3", not a
  clear win. The gain is largest on factual, multi-source and false-premise rows.
- Hybrid fusion with BM25 lowers Cohere's recall@5 by 10 points (0.81), as it lowers
  BGE-M3's. A strong embedding model works best alone on this set.
- The rule set before the run named only Titan and BGE-M3. Cohere reaching BGE-M3's
  level as a managed API removes the reason for the container, which was quality.

## Decision

**Option 1: Cohere Embed v4 at 1024 dimensions, vector-only retrieval.**

- Model pinned by the inference profile ID `us.cohere.embed-v4:0` and 1024 dimensions.
  Changing either forces a re-embed of the chunks and a new baseline.
- BM25 stays in the code as the fallback when the embedding call fails (PLAN section 3,
  rule `20-llm-call-reliability`), not as a fusion partner.
- Input gate parameters for Cohere: `min_score` 0.26, `margin` 0.173 (calibrated on the
  dev set, 2026-12-10).

**Revisit if:**

- a human review of the golden set changes the ranking between Cohere and BGE-M3;
- Bedrock in us-east-2 adds a rerank model, or Cohere's price or availability changes;
- the lawyer's review (data-protection open question 7) rules out sending questions to a
  Marketplace model;
- a client requires processing in Brazil: check embedding models in `sa-east-1`.

## Consequences

- **Positive:**
  - the Lambda stays a zip package, with no 2.3 GB model and no container pipeline;
  - better recall at a cost that rounds to zero at demo traffic;
  - Claude and the embeddings share one access path: the Lambda's IAM role, no key.
- **Negative / debts:**
  - one more network call per question (latency and a failure point, covered by the
    BM25 fallback);
  - billing through AWS Marketplace: whether the account's promotional credits cover it
    is not confirmed;
  - contract terms weaker than an AWS model's (read 2026-12-10): Cohere's EULA caps
    liability at US$ 500 for a small customer, is governed by Ontario law, and can be
    amended with 30 days' notice; AWS's generative AI indemnity (§ 50.10) covers Titan
    but not Cohere. Acceptable for a demo; recheck for a client deployment;
  - the gate still misses the off-topic target (0.85 against 0.90).
- **Follow-up:**
  - done 2026-12-10: Bedrock retention mode `none` in us-east-2. Still open: whether it
    governs processing in us-east-1 and us-west-2 (not documented; ask AWS);
  - done 2026-12-10: Cohere EULA, Usage Policy and AWS Service Terms § 50.12 read. Cohere
    gets no access to inputs or outputs and does not train on them; the Usage Policy
    requires telling users they interact with an AI system (already planned);
  - grant the Lambda role `bedrock:InvokeModel` on the profile and its three Regional
    model ARNs only;
  - update the architecture in `PLAN.md` (dense-only retrieval; whether Qdrant is still
    needed for 176 vectors is decided at the index step).
