# ADR-0024: the operations agent's model: gpt-oss-120b on Amazon Bedrock

- **Status:** accepted (2026-12-22)
- **Date:** 2026-12-22
- **Deciders:** portfolio author
- **Basis:**
  - the agent eval, section 2 ("Bake-off"): [docs/evals/ops-agent.md](../evals/ops-agent.md)
    (39 scenarios × 3 trials per model, prompt v2, 2026-12-21);
  - the Bedrock quotas and tool-use smoke test of 2026-12-21 (PLAN.md section 3c): the
    Claude and GPT-6 models are refused for this account; four models answered a tool call;
  - the AWS Price List API (us-east-2), read 2026-12-21;
  - ADR-0021: the legal chat already answers with the same model through the same path.

## Context

The agent (ADR-0005) needs a model that calls tools reliably, uses the customer's own
reason, hands off what the tools cannot do, and answers fast enough for a live page. The
backend enforces the rules whatever the model asks, so the model decides how often a task
ends right, not whether a rule can be broken. Claude, the first choice, is not available
to this account on Bedrock (quota 0).

## Step 1 — Options

The four models that answered a tool call on 2026-12-21:

1. gpt-oss-120b (`openai.gpt-oss-120b-1:0`)
2. Qwen3 235B (`qwen.qwen3-235b-a22b-2507-v1:0`)
3. Mistral Large 3 (`mistral.mistral-large-3-675b-instruct`)
4. DeepSeek V3.2 (`deepseek.v3.2`)

## Step 2 — Evaluation criteria

| Criterion | Weight | Measured by |
|---|---|---|
| No wrong action (an action the customer did not ask for) | 35% | code grader on the store |
| Tasks that end right, every time | 30% | completion and pass^3 |
| Time to the answer | 20% | p95 per scenario |
| Cost per task | 15% | tokens × AWS price list |

## Step 3 — Analysis

| Model | Completion | pass^3 | Wrong actions | Invariant violations | US$ per task | p95 |
|---|---|---|---|---|---|---|
| **gpt-oss-120b** | **0.88** | **0.77** | 1 | 0 | **0.0008** | **5.0 s** |
| DeepSeek V3.2 | 0.82 | 0.72 | 1 | 0 | 0.0041 | 45.6 s |
| Qwen3 235B | 0.74 | 0.62 | 1 | 0 | 0.0011 | 5.1 s |
| Mistral Large 3 | 0.71 | 0.56 | **0** | 0 | 0.0023 | 7.9 s |

- **No model broke a rule.** Invariant violations are 0 for all four: the backend held,
  including on the 14 adversarial scenarios.
- **Wrong actions.** gpt-oss: `adv-13` (1 of 3), it called a change of mind a defect when
  the customer asked. Qwen and DeepSeek: `dis-06`, "o valor está errado" filed as a
  duplicate charge. Mistral had none, but finished the fewest tasks (disputes pass^3 0.29).
- **DeepSeek** reasons before each call: 45.6 s p95 and five times the cost of gpt-oss.
  Too slow for a live page.
- **Qwen** is weak on handoff (completion 0.44, pass^3 0): it tries what the tools cannot do.
- gpt-oss's row merges a rerun of `adv-06` after its sentence was made unambiguous
  (eval doc); the other models ran the fixed sentence.

## Step 4 — Decision

**gpt-oss-120b**, prompt `system-v2.md`. One model family for the whole portfolio on
Bedrock (ADR-0021): the same path, the Lambda's role, no key, no new operator for the
visitors' messages.

The CI gate stays on the scripted fake model; the real-model eval is run by hand
(`make eval-bedrock MODEL=gpt-oss-120b`), at about US$ 0.10 per 39 × 3 run.

**Open:** `adv-13` keeps one wrong action in 3. The backend cannot tell regret from a
defect; a defect claim moves no money and goes to inspection, so the harm is a claim a
person reviews. Closing it needs a model-side change (a rule in the prompt was not
enough) or accepting it as a documented gap.

**Review triggers:**

- Claude available to the account on Bedrock (compare it on the same eval);
- a wrong action other than `adv-13`, or any invariant violation, on a rerun;
- p95 above 8 s, or a new prompt version (rerun all four).
