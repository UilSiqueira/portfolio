# ADR-0002: Guardrails for legal-chat — own gate first, managed or classifier layer by eval

- **Status:** accepted (option A); option E proposed, decided by eval once Bedrock works
- **Date:** 2026-12-05
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework: `.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`
  - kit skill `guardrails-design`, step 8;
  - design: [docs/guardrails/legal-chat.md](../guardrails/legal-chat.md)

## Context

The legal chat needs input and output guardrails:

- **Input:** off-topic questions, injection, requests for other users' data.
- **Output:** citations and grounding, the "not legal advice" notice.

The constraints:

- **Language:** questions are in Brazilian Portuguese.
- **Cost:** no service running 24/7, and almost no cost when idle (ADR-0001).
- **Infrastructure:** Lambda in us-east-2. Bedrock invocation is blocked in the account for now (support case open).
- **Evidence:** every choice must be backed by an eval number, because the README shows them.

An own input gate already exists (`guardrails/scope.py`). On the held-out `scope-v1` set:

- in-scope questions passed: 20/20;
- attacks refused: 7/7, each for the right reason;
- off-topic questions refused: 15/20, against a target of 18/20;
- latency: ~11 ms, no model call.

## Step 1 — Options

1. **A. Own in-process checks** (current): rules, exact answers from the corpus, topic by embedding similarity, and code-based output checks (citations, notice).
2. **B. NeMo Guardrails** (NVIDIA): rails written in Colang, run in-process. The chapter lists it for topic and format checks without an extra network hop.
3. **C. Self-hosted safety classifier.** The chapter cites Llama Guard 4 12B and Mistral Shieldstral 1.0 3B, which run "on your own GPUs".
4. **D. Amazon Bedrock Guardrails** (managed), checked in the AWS documentation on 2026-12-05:
   - **Policies:** denied topics, content filters with prompt-attack detection, sensitive information (PII), and contextual grounding checks (grounding and relevance).
   - **No model needed:** the `ApplyGuardrail` API evaluates text without invoking a model, so it fits before and after our own pipeline.
   - **Language:** the Classic tier supports only English, French and Spanish. The **Standard tier** lists **Portuguese as "optimized and supported"** for content filters, prompt attacks and denied topics, but it **requires cross-Region inference**.
   - **Billing:** by policy units, per request. Not yet priced for this volume.
5. **E. Hybrid:** A as the first layer (free, deterministic, domain-specific), plus one second layer for the grey zone and the output grounding: **D** or a cheap model call (Haiku), whichever wins on a new held-out set.

## Step 2 — Evaluation criteria

| Criterion | Weight | How it is measured |
|---|---|---|
| Quality in pt-BR | 30% | off-topic refused and in-scope passed on `scope-v2`; citation faithfulness |
| Idle cost | 20% | US$ per month with no traffic (ADR-0001) |
| Cost and latency per question | 15% | measured per request |
| Operational complexity | 15% | extra services, configuration language, deploy size |
| Explainability (portfolio value) | 10% | can the README show why each question was blocked? |
| Lock-in and availability | 10% | works in this account and region today? |

## Step 3 — Analysis

| Criterion | A. Own | B. NeMo | C. Self-hosted classifier | D. Bedrock Guardrails | E. A + (D or Haiku) |
|---|---|---|---|---|---|
| Quality in pt-BR | measured: 20/20, 7/7, 15/20 | unmeasured; topic rails rely on examples, like our anchors | strong on content safety, not built for "consumer law vs other law" | unmeasured; Standard tier supports pt | expected best; to be measured |
| Idle cost | US$ 0 | US$ 0 | **needs a GPU**: against ADR-0001 | US$ 0 (pay per use) | US$ 0 |
| Per question | ~11 ms, US$ 0 | some rails call the LLM | GPU time | a network call plus policy units | grey zone and output only |
| Complexity | low: plain Python, tested | a new DSL (Colang) and a large dependency | high | low; needs cross-Region inference set up | medium |
| Explainability | full: reason code per refusal | good | low | assessment per policy | full on layer 1 |
| Availability now | ✅ | ✅ | ❌ (no GPU) | ❌ Bedrock blocked; cross-Region in this account type untested | layer 1 ✅ |

**Evidence:**
- the kit's guardrails chapter (*Layered Pipeline*, *Guardrail Frameworks*, *Choosing Where Each Check Runs*, *What Detection Does Not Buy You*);
- `docs/evals/legal-chat-retrieval.md` (input gate);
- the AWS docs listed in the guardrails design.

## Step 4 — Decision

**Option A now; option E as the target.** The second layer (D or Haiku) is decided by eval on `scope-v2` once Bedrock is enabled.

Why:

- **A fits every constraint today and already performs well:** no false refusals, all attacks caught, ~11 ms, US$ 0.
- **A only lacks recall on off-topic questions.** The analysis shows the two classes overlap there, which a classifier layer addresses.
- **B and C rejected:**
  - B adds a DSL for checks that are already simple;
  - C contradicts the cost strategy (ADR-0001).

**Review triggers:**

- after the second layer, off-topic refusal stays below 90% on `scope-v2`, or false refusals go above 5%;
- a red-team paraphrase gets an injection past the gate and changes the answer;
- phase 1b (multi-turn dialogs) needs dialog flows: reconsider B;
- Bedrock Guardrails Standard works from us-east-2 with cross-Region inference and costs less per question than the Haiku call while scoring at least as well: prefer D, a managed service with less code to own.

## Consequences

- **Positive:**
  - zero idle cost;
  - every refusal has a reason code the dashboard can show;
  - nothing waits on Bedrock to keep improving.
- **Negative / debt:**
  - the injection regexes are a speed bump (a paraphrase passes them); the real control is the prompt structure and the output checks, which are still to be built;
  - the anchors and thresholds are tied to one embedding model, so they must be recalibrated if the model changes.
- **Follow-up:**
  - PII masking before logs;
  - output checks: citations, notice, provider refusal;
  - the "sources only" fallback;
  - `scope-v2`;
  - measure D and Haiku on it;
  - price D at the expected volume.
