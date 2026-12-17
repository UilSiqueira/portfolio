# Guardrails: legal-chat

- **Date:** 2026-12-05
- **Method:** kit skill `guardrails-design`. Its chapter is
  `.ai-kit/knowledge/ai-system-design-guide/13-reliability-and-safety/01-guardrails.md`.
  The kit is a community guide: it gives the structure, while concrete facts (services,
  languages, prices) are checked in primary sources, listed at the end.
- **Decision on frameworks:** [ADR-0002](../adr/0002-guardrails-own-gate-vs-framework.md).
- **Measurements:** [docs/evals/legal-chat-retrieval.md](../evals/legal-chat-retrieval.md).

## 1. Risks: what must not happen

| # | Risk | Severity |
|---|---|---|
| R1 | An answer cites an article that does not say it, or does not exist | **critical** (the product's whole value is the citation) |
| R2 | An answer on another area of law (criminal, labor…) presented with the same confidence | high |
| R3 | The answer reads as legal advice: no notice that it is general information | high |
| R4 | Prompt injection: system prompt leak, role override | medium |
| R5 | Another user's data shown (phase 1b, conversation history) | high |
| R6 | Personal data (CPF, name, phone) typed in questions ends up in logs or traces | medium (LGPD) |
| R7 | Cost abuse: long inputs, scripted requests | medium |
| R8 | Model or Bedrock fails or refuses: the user sees an error or an empty answer | medium |
| R9 | Indirect injection through the corpus | low: the corpus is public law from a pinned commit, hash-checked on every build |

## 2. Guardrails by stage

The order is cheapest and most certain first. Latencies for the existing checks were measured on a laptop CPU in pure Python, with 176 chunks.

| Guardrail | Stage | Action | Latency | Metric (labeled set) | Status |
|---|---|---|---|---|---|
| Length and empty input | input | block | < 0.1 ms | unit tests | ✅ |
| Quota per email, Turnstile, per-IP caps | input (API) | block | one DynamoDB read | abuse tests | planned (email access) |
| Injection patterns (regex) | input | block | < 0.1 ms | `scope-v1`: 3/3 attacks refused, 0/20 false refusals | ✅ first layer only |
| Other users' data patterns | input | block | < 0.1 ms | `scope-v1`: 2/2 | ✅ |
| Explicit CDC article: vetoed or missing | input | rewrite: exact answer from the corpus metadata | < 0.1 ms | `scope-v1`: 2/2; dev: art. 54-E | ✅ |
| Topic by meaning: minimum similarity + "closer to another area" anchors | input | block | ~11 ms (search 10 ms + anchors 1 ms), plus the question embedding | `scope-v1`: in scope 20/20 passed; off-topic 15/20 refused | ✅ partial |
| Grey-zone classifier: a cheap model call or Bedrock Guardrails (ADR-0002) | input | block | ~0.5–1 s, to be measured | a new held-out `scope-v2` | planned (needs Bedrock) |
| PII masking before logs and traces (CPF, CNPJ, email, phone, card with Luhn) | input → logs | rewrite (mask) | < 1 ms | unit tests, including legal text left intact | ✅ `guardrails/pii.py` |
| Prompt structure: retrieved text delimited and escaped as data; rules to answer only from the sources, cite with id markers, `SEM_BASE` when there is no basis | generation | — | 0 | adversarial set: 0 of 24 injections shown with DeepSeek (`docs/evals/legal-chat-answers.md` section 6) | ✅ `prompts/answer-v5.md` (quote first, one citation per sentence, from 2026-12-16) |
| **Citation check**: at least one marker; every marker among the sent chunks; every article or súmula mentioned in plain text also sent | output | block → fallback "sources only" | < 1 ms | unit tests; citation faithfulness on real answers needs Bedrock | ✅ `guardrails/citations.py` |
| **Per-sentence citation**: a sentence with no marker is left out (mostly closing conclusions that applied the rule to the visitor's case) | output | rewrite (drop the sentence) | < 1 ms | unit tests; golden run 2026-12-16: 14 sentences left out in 80 answers, none emptied (eval doc section 7.4) | ✅ `guardrails/citations.py` (`cited_only`) |
| **Quote check**: each excerpt between guillemets is the cited source's own words; one with a number or negation its source lacks fails, another change loses its guillemets | output | block → fallback "sources only", or rewrite | < 1 ms | unit tests; 2026-12-16: 160 of 180 excerpts verbatim, 20 demoted, 0 rejected (eval doc section 7.4) | ✅ `guardrails/quotes.py` |
| **Second-person check**: "você pode / tem direito / deve…" or "no seu caso" decides the visitor's case | output | block → fallback "sources only" | < 1 ms | unit tests; 2 of 85 golden answers before `answer-v3`, 0 after | ✅ `answer.py` (`ADVICE`) |
| **Grounding check**: is each claim supported by the texts? gpt-oss-120b lists and marks the claims (`grounding-v2`: a sentence not about the law counts as unsupported; `grounding-v3`, 2026-12-16: an answer that uses a nearby rule, not the one about the situation asked, fails as `off-question`); answers that say what the law does not say go to the answer model | output | block → fallback "sources only" (fails closed on error, timeout or no verdict) | p50 1.5 s, p95 3.1 s (was 5.8 s / 16 s with the answer model) | 60 labeled answers: 7 of 8 unfaithful caught, 6 of 52 faithful blocked; golden: 6 of 85 blocked; injected claims: 0 of 4 passed; Bedrock contextual grounding measured and rejected; v3: 1 of 107 answers blocked off the question (x24, right), check p50 1.5 s (eval doc 7.8) | ✅ `guardrails/grounding.py`, ADR-0019 |
| "General information, not legal advice" notice, appended by code (not by the model) | output | rewrite | 0 | unit test | ✅ `answer.py` |
| PII filter on the answer | output | mask | < 1 ms | unit tests | **missing** |
| Provider refusal or early stop: any stop reason other than `end_turn` (max_tokens, content_filtered, refusal…) | output | fallback | 0 | tests with mocked responses | ✅ `answer.py` |
| **Streamed release**: the answer is shown in parts of whole sentences; each part only once the text up to its end passes every check above; text with no citation is held; a later failure keeps the checked parts and says the rest was left out (`partial`) | output | release or stop | the first part waits for one check | tests with fake streams (`tests/test_stream.py`) | ✅ `stream.py`, ADR-0020 |
| Conversation access tied to the session's identity (query filter, not the model) | action (phase 1b) | block | one DynamoDB query | isolation test | phase 1b |

The chat has no tools, so there is no action validation beyond the phase 1b data access.

**Wired together** in `answer.py`:

- the flow: gate → retrieval → generation (injected, so it runs and is tested without Bedrock) → citation check;
- three outcomes: `generated`, `sources_only`, `refused`;
- a masked trace with the prompt id and version.

**First real run, with no model:** "Comprei um celular pela internet…" returned art. 49 of the CDC and art. 5 of Decreto 7.962 in 21 ms.

**Known weakness:** "sources only" always shows 3 sources, even when the 3rd is weak (here, Súmula 543 on real estate). To fix: cut by score relative to the best one.

## 3. Fallback

| Situation | What the user sees |
|---|---|
| The gate refuses (by reason) | A fixed bilingual message: what the chat covers, plus a suggestion (Procon, consumidor.gov.br, a lawyer); for a vetoed article, the exact fact |
| Embeddings fail | BM25-only retrieval (pattern noted in the PLAN) |
| Bedrock fails after retries with backoff (kit rule `20-llm-call-reliability`) | **"Sources only" mode:** the 3 best articles with their links, no generated text. Useful and costs nothing |
| The citation check fails, or the provider refuses | The same "sources only" mode, with the trace kept for review |
| Human escalation | Not part of the demo; the feedback button (phase 1b) feeds the review |

## 4. Test cases

- **Existing:**
  - `tests/test_scope_gate.py`: rules, thresholds, signals;
  - `evals/golden/scope-v1.jsonl`: 47 held-out questions;
  - the security rows of `retrieval-v1`.
- **To write with generation**, with mocked model answers so no paid call is needed:
  - an answer citing an article that was not retrieved → blocked, "sources only";
  - an answer with no citation → blocked;
  - an injected instruction inside a retrieved text → ignored (the text is data);
  - a refusal response → fallback;
  - a CPF in the question → masked in the log;
  - the notice is always present.
- **`scope-v2`:** a new held-out set, since `scope-v1` was seen when the gate's numbers were read. It measures the grey-zone layer.

## Primary sources (checked 2026-12-05)

- [Languages supported by Amazon Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-supported-languages.html)
- [Safeguard tiers for guardrails policies](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-tiers.html)
- [Contextual grounding check](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-contextual-grounding-check.html)
- [ApplyGuardrail, used independently of a model call](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-use-independent-api.html)
