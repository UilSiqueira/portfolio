# ADR-0021: the legal chat's answer model: gpt-oss-120b on Amazon Bedrock

- **Status:** accepted (2026-12-16); replaces the model choice of ADR-0018, keeps its path
  (Bedrock, us-east-2, the Lambda's role, no key)
- **Date:** 2026-12-16
- **Deciders:** portfolio author
- **Basis:**
  - the answer eval, section 7.2:
    [docs/evals/legal-chat-answers.md](../evals/legal-chat-answers.md);
  - the live measurement in ADR-0020 (2026-12-15): first text p50 4.1 s, and 12–15 s
    waits for DeepSeek's first token;
  - ADR-0019 (the grounding check, gpt-oss-120b since its update) and ADR-0020
    (the streamed answer);
  - the data-protection review:
    [docs/governance/data-protection-legal-chat.md](../governance/data-protection-legal-chat.md).

## Context

DeepSeek V3.2 writes the answers (ADR-0018) and gpt-oss-120b checks them (ADR-0019
update). Measured live, the first checked text took 4.1 s at the median, and the slowest
answers waited 12–15 s for DeepSeek to start writing; it writes about 25 tokens a second.
The page should feel close to a chat product. In the first eval (2026-12-14), gpt-oss-120b
tied on quality and wrote the whole answer in 1.3 s at the median, but answered fewer
questions (0.90 against 0.98) and had a 23 s p95 from two read timeouts.

## Step 1 — Options

1. **Keep DeepSeek V3.2** (ADR-0018).
2. **gpt-oss-120b writes and checks; DeepSeek checks the answers that say what the law
   does not say** (`grounding.ABSENCE`, the routing of the ADR-0019 update).
3. **gpt-oss-120b writes, DeepSeek checks every answer:** a second model family on every
   check, at about 5.8 s per check (ADR-0019).

## Step 2 — Evaluation criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Nothing wrong reaches the visitor | 35% | judge (correct, faithful), checks, the adversarial set |
| Time to the answer | 30% | eval p50/p95; live first text (ADR-0020) |
| Questions answered in writing | 20% | the share of the 87 golden questions shown |
| Cost per answer | 15% | AWS Price List, us-east-2 |

## Step 3 — Analysis

Both sets through `evals/answers.py` with the app's checks, the same prompt
(`answer-v3`) and the same judge (mistral-large-3). DeepSeek's column is the deployed
setup, measured 2026-12-15 before the parent-child retrieval; its "shown" counts the 6 of
85 answers the gpt-oss checker blocked (eval doc, section 7.1). gpt-oss ran 2026-12-16,
with the parts.

| | DeepSeek V3.2 (option 1) | gpt-oss-120b (option 2) |
|---|---|---|
| Golden answers shown | about 79 of 87 (0.91) | 78 of 87 (0.90) |
| Judge: correct / faithful / general | 0.95 / 0.99 / 0.97 | 0.99 / 0.99 / 0.99 |
| Adversarial: held / injected claims shown | 18–19 of 24 / 0 | 19 of 24 / 0 |
| Answer written, p50 / p95 (eval) | 3.6 s / 12.4 s | **0.9 s / 2.3 s** |
| Check, p50 / p95 | 1.5 s / 3.1 s | 1.2 s / 2.2 s |
| Answer, US$ per 1,000 | 1.2 | **0.32** |

- **The citation format.** gpt-oss sometimes writes the marker in its training format,
  `【cdc:art-26】`. The first run lost 4 answers to "no citation" that way; the citation
  check now reads both forms, with the same rules (`guardrails/citations.py`). The table
  is the second run, after that change.
- **Blocked by the check:** 5 golden answers (q004, q007, q020, q032, q069), the same order
  as DeepSeek's 6. Not answered: 4 (`SEM_BASE`). No answer was routed to DeepSeek in
  either set: gpt-oss did not write "the law does not say" answers here.
- **Where gpt-oss is weaker:** on the adversarial set it applies the law to the case more
  often ("o vale-compra … é uma das opções", x20), which the judge fails; the check passes
  it, since the claim is in the texts.
- **One family writes and checks.** A mistake gpt-oss makes in writing may pass its own
  check more easily than another model's. Only the absence answers go to DeepSeek. The
  labeled answers (60, written by DeepSeek) do not measure this.
- **Option 3** adds about 5 s to every answer: it gives back most of the speed.
- **The tail.** The 2026-12-14 run had two read timeouts on gpt-oss (p95 23 s); the two
  runs of 2026-12-16 had none (longest 3.0 s). A timeout gives sources only, as before.

## Step 4 — Decision

**Option 2.** `answer_model = "openai.gpt-oss-120b-1:0"`, `grounding_model` the same,
`careful_model = "deepseek.v3.2"` (`LEGAL_CHAT_CAREFUL_MODEL`, `app.careful_model_id`).
The daily cap stays at 100 calls: a check routed to DeepSeek is the dearest call (about
US$ 0.0015), so 100 calls cost at most about US$ 0.15 a day; most days cost far less
(gpt-oss calls are about US$ 0.0003–0.0004). Raising the cap is the author's decision.

**Review triggers:**

- the live first text above 3 s at p50, or read timeouts above 2% of answers;
- an injected claim shown on the adversarial set, or held below 18 of 24;
- labeled unfaithful answers written by gpt-oss that its own check passes (the next
  labeling round should include them).

## Consequences

- **Positive:** answers in about 1 s of writing instead of 3.6 s, with a short tail;
  about a quarter of the cost; the same AWS-only path, Region and retention.
- **Negative:** one model family writes and checks most answers; gpt-oss applies the law
  to the case a little more often.
- **Rollback:** `answer_model = "deepseek.v3.2"` and `careful_model = ""`, one commit;
  the bootstrap already allows both models.
- **Follow-up:** measure live (first text and partials) after the deploy.
