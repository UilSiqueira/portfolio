# ADR-0018: the legal chat's answer model: DeepSeek V3.2 on Amazon Bedrock

- **Status:** accepted (2026-12-14); the model choice replaced by ADR-0021 (2026-12-16), the path kept
- **Date:** 2026-12-14
- **Deciders:** portfolio author
- **Basis:**
  - the answer eval: [docs/evals/legal-chat-answers.md](../evals/legal-chat-answers.md)
    (87 questions, 10 models, 2026-12-14);
  - ADR-0017 (the path to Claude) and its blocked sign-up;
  - the data-protection review, updated 2026-12-14:
    [docs/governance/data-protection-legal-chat.md](../governance/data-protection-legal-chat.md);
  - AWS pages read 2026-12-14: the DeepSeek V3.2 model card (`deepseek.v3.2`, in-Region in
    us-east-2, no cross-Region profile), Bedrock data retention and abuse detection
    (DeepSeek is not among the models that require retention), Bedrock data protection
    ("model providers ... don't have access to ... customer prompts and completions"), the
    third-party model terms (DeepSeek serverless models "are sold by AWS");
  - the AWS Price List API (us-east-2) and the OpenAI API pricing page, read 2026-12-14.

## Context

The chat answers with sources only: ADR-0017 chose Claude, first through Claude Platform
on AWS, then on Bedrock once granted. Neither works in this account:

- Bedrock: Claude Haiku and Sonnet 5.5 show agreement `NOT_AVAILABLE`; the support case
  has no date.
- Claude Platform on AWS: the sign-up fails with "AWS account registration is incomplete
  or revoked". CloudTrail shows `CreateAgreementRequest` denied by AWS Marketplace with
  that message; the same account holds an active Marketplace agreement with another
  seller, so the block is specific to some sellers. OpenAI's GPT on Bedrock shows the
  same `NOT_AVAILABLE`.

Bedrock does serve other models to this account on demand. The question was whether any
of them writes answers good enough for the chat, at the portfolio's budget (US$ 7-9 a
month in total), without a new operator for the visitors' questions.

## Options

1. **Wait for Claude** (Bedrock or Claude Platform on AWS): sources only until then, no
   date.
2. **An open-weight or AWS model on Bedrock**, chosen by the eval: DeepSeek V3.2, Kimi
   K3.1, Mistral Large 3, gpt-oss-120b, Qwen3, MiniMax, Nova.
3. **GPT through the OpenAI API** (the author has an account and credit).

## Criteria

1. Answer quality on the golden set: correct, faithful to the cited law, general (explains
   the law, never decides the visitor's case), and the share of questions answered.
2. Data protection: who receives the question, where, and for how long.
3. Cost at about 300 questions a month, and its ceiling under abuse.
4. Operations: no stored key; the budget kill switch must cover it.
5. Latency.

## Analysis

The eval ran every candidate through the deployed path (gate, Cohere retrieval, prompt,
citation checks), changing only the model, and judged each answer with Mistral Large 3
(binary, not yet calibrated against human labels).

| Model | Answered | Correct | Faithful | General | p50 / p95 | US$ per 1,000 |
|---|---|---|---|---|---|---|
| DeepSeek V3.2 (Bedrock) | 0.98 | 0.95 | 0.99 | 0.96 | 3.4 s / 14.1 s | 1.20 |
| Kimi K3.1 (Bedrock) | 0.94 | 0.98 | 1.00 | 0.99 | 3.8 s / 7.3 s | ~21 |
| gpt-oss-120b (Bedrock) | 0.90 | 0.97 | 1.00 | 0.96 | 1.3 s / 23.3 s | 0.29 |
| Mistral Large 3 (Bedrock) | 0.87 | 0.96 | 0.99 | 0.97 | 1.7 s / 2.9 s | 0.96 |
| gpt-6-luna (OpenAI API) | 0.98 | 0.93 | 0.99 | 0.98 | 1.1 s / 2.7 s | 0.17 |
| gpt-6.1-terra (OpenAI API) | 0.97 | 0.96 | 1.00 | 0.98 | 2.5 s / 4.5 s | 1.77 |

The full table, with the three other Bedrock models, is in the eval report.

- **Quality is a tie among the top models.** Between 0.93 and 0.98 correct is 2 to 4
  questions out of 87, within what an uncalibrated judge can tell apart. The difference
  is in how many questions get an answer: DeepSeek and GPT answer 97-98%; Mistral fails
  the citation check on 10 questions (it invents sub-paragraph markers), gpt-oss times out
  on two, Kimi hit the account's throttling twice.
- **Kimi** is 2 questions better than DeepSeek but writes 973 output tokens per answer
  (it reasons at length): about US$ 6.30 a month at 300 questions, most of the
  portfolio's budget. The billed usage confirmed it (2026-12-15): Bedrock caches Kimi's
  prompt automatically, and the cache writes cost more than plain input.
- **GPT through the OpenAI API** is the cheapest (gpt-6-luna, US$ 0.05 a month), but it
  makes OpenAI an operator outside AWS, needs a stored API key, a new data-protection
  review and an ADR, and stops answering when the prepaid credit ends. The saving over
  DeepSeek is about US$ 0.30 a month.
- **DeepSeek V3.2 on Bedrock** keeps everything inside AWS: the Lambda's IAM role, no key,
  the AWS bill, the Budgets kill switch (it already denies `bedrock:InvokeModel*` and
  `bedrock:Converse*`), the account's retention mode `none` in us-east-2 (the eval's calls
  succeeded under it, which a model that requires retention would refuse), and no
  cross-Region routing. Its weakness is the p95 latency (14 s).

## Decision

**Answers by DeepSeek V3.2 on Amazon Bedrock** (`deepseek.v3.2`, on demand in us-east-2),
through the Converse API (`generation/bedrock.py`):

- the stack's `answer_model` picks the model; an empty value means sources only. A Claude
  id (`claude-...`) still takes the Claude Platform on AWS path of ADR-0017, which stays in
  the code for when the sign-up works;
- the role's permissions boundary (`infra/bootstrap`) lists the Bedrock models the chat may
  call (`legal_chat_answer_models`, default `["deepseek.v3.2"]`), applied by the author;
- a 2 s connect and 20 s read timeout with one retry; the function's timeout is 50 s;
- `daily_model_calls` set from the price: at US$ 0.0012 a question, 100 calls a day cost at
  most US$ 0.12 a day;
- the prompt (`answer-v2`) and the checks do not change: they are the same for every
  model, and the eval measured them.

GPT through the OpenAI API stays an eval reference only (`evals/gpt.py`).

## Consequences

- The chat can write answers with no new operator: AWS processes the question, as it
  already does for the embeddings. DeepSeek, the model's developer, has no access to the
  prompts or answers on Bedrock.
- DeepSeek is a Chinese developer's open-weight model. On Bedrock it runs in AWS's
  accounts in the US and no data reaches DeepSeek, but a reader may still ask; the README
  and the page say where it runs.
- The model card says "EOL no sooner than: Dec 01, 2026". Bedrock lists it as `ACTIVE`
  with no end date (2026-12-14). When AWS marks it `LEGACY`, the eval runs again
  (`make eval-answers`, about US$ 0.50 for three models) and `answer_model` changes; if
  the model disappears first, the chat falls back to sources only.
- The page's privacy text for this mode names AWS, in the US, with no retention.
- ADR-0017 stays accepted for the Claude path; Claude becomes an option to evaluate
  against DeepSeek when either path is granted, not a default.
- Generation on the public URL waited for the threat model's conditions (section 5). The
  author accepted the global daily cap as enough at this price (2026-12-14: 100 calls a
  day); the per-identity quota still comes with the access flow.
