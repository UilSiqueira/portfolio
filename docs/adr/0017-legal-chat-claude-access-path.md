# ADR-0017: the path to Claude for the legal chat: Claude Platform on AWS now, Bedrock when granted

- **Status:** accepted (2026-12-14). **Update, same day:** the Claude Platform on AWS
  sign-up failed (AWS Marketplace refused the agreement: "AWS account registration is
  incomplete or revoked"), so the answers come from DeepSeek V3.2 on Bedrock
  ([ADR-0018](0018-legal-chat-answer-model-bedrock.md)). This path stays in the code
  (`answer_model = "claude-..."`) for when either Claude path is granted.
- **Date:** 2026-12-14
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`);
  - PLAN.md section 3 ("LLM: Claude via Amazon Bedrock", decided 2026-12-02), ADR-0006
    (the account plan and the Bedrock kill switch);
  - the data-protection review, updated 2026-12-14:
    [docs/governance/data-protection-legal-chat.md](../governance/data-protection-legal-chat.md);
  - pages read 2026-12-14 (URLs in [lgpd-reference.md](../governance/lgpd-reference.md)):
    - Claude Platform on AWS: "Anthropic operates Claude Platform on AWS"; "Anthropic is
      the data processor for inference inputs and outputs"; "follows the same data
      retention policy as the first-party Claude API"; IAM and SigV4 authentication;
      billing through AWS Marketplace in Claude Consumption Units; spend limits in the
      Claude Console; new organizations start at the Start tier;
    - the Anthropic pricing page and the AWS Price List API (`AmazonBedrockFoundationModels`,
      us-east-2): Bedrock's global price equals the Anthropic API price; Bedrock's
      geographic (`us.`) profiles and Anthropic's `inference_geo: "us"` both cost 1.1x;
    - Anthropic's Commercial Terms, DPA, retention article and data-residency page.

## Context

The chat retrieves the law text for a question; Claude is meant to write the answer from
it. The plan chose Claude through Amazon Bedrock (2026-12-02): no API key, the AWS bill,
the Budgets kill switch. Bedrock works for embeddings (Cohere, ADR-0007), but the Claude
Haiku and Sonnet 5.5 token quotas in this account are still 0. The support case was
escalated to a specialized team with no date for a decision (AWS reply, 2026-12-14).
Until then the chat answers with sources only, and the operations agent (phase 1c)
cannot start its model slices.

Anthropic now offers the same models through Claude Platform on AWS: Anthropic runs the
platform on AWS infrastructure, and access, identity and billing go through the AWS
account. This ADR decides which path to use, and when to switch.

Volume for cost: the chat at ~4k input and ~500 output tokens per question; the agent at
5 calls of ~5k input and ~300 output per task; a portfolio month of ~300 questions and
~50 tasks.

## Options

1. **Amazon Bedrock** (the current plan): `AnthropicBedrockMantle` client, US
   cross-Region profile, IAM role.
2. **Claude Platform on AWS:** the Claude API, operated by Anthropic, reached with the
   `AnthropicAWS` client and the Lambda's IAM role (SigV4), a workspace bound to
   us-east-2, billed through AWS Marketplace.
3. **The Anthropic API** (the plan's recorded alternative): an API key in SSM, a separate
   bill.
4. **Wait** for the Bedrock case, with no generation meanwhile.

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Works now | high | can the Lambda call Claude this month? |
| Personal data | high | operators, retention, transfer mechanism (the review) |
| No stored secret | high | IAM role, or a key to keep and rotate |
| Cost control | high | a hard stop before the budget is gone |
| Cost | medium | US$ per 1,000 questions and per month |
| Features and operation | low | prompt caching, new models, SDK, quotas |

## Analysis

| | Bedrock | Claude Platform on AWS | Anthropic API | Wait |
|---|---|---|---|---|
| Works now | **no**: quota 0, case open | yes, after a self-serve sign-up in the AWS Console | yes, after a Console sign-up | no |
| Operators | AWS only; Anthropic gets no prompts or completions | **Anthropic** (processor, its DPA); AWS for billing and identity | Anthropic | — |
| Retention | none: account mode `none` in us-east-2 | up to 30 days; up to 2 years if flagged; zero only by agreement | same as Claude Platform on AWS | — |
| Transfer (art. 33) | AWS DPA, no ANPD clauses shown | Anthropic DPA: EU SCCs, no ANPD clauses, California law | same | — |
| Secret | none (IAM role) | none (IAM role, SigV4) | **API key** in SSM | — |
| Cost stop | Budgets kill switch denies `bedrock:*` (works today) | Claude Console spend limit (requests fail above it; figures lag ~2 h); the kill switch must add `aws-external-anthropic:CreateInference` | Console spend limit | — |
| Bill | AWS | AWS (Marketplace, monthly in arrears) | a second bill, card | — |
| Features | Bedrock's release schedule | same day as the Claude API, minus a short list (fast mode, among others) | first | — |
| One-time setup | done | `aws iam enable-outbound-web-identity-federation`; IAM for the workspace | key creation and storage | — |

**Cost** (US-only inference on every path; the same price on all three):

| Model | Per 1,000 questions | Per 100 agent tasks | Month (300 + 50) |
|---|---|---|---|
| Claude Haiku 5.5 | ~US$ 0.72 | ~US$ 0.36 | ~US$ 0.40 |
| Claude Sonnet 5.5 | ~US$ 14 | ~US$ 7.2 | ~US$ 7.9 |
| Claude Opus 5.5 | ~US$ 29 | ~US$ 14 | ~US$ 16 |

Prompt caching lowers these on all three paths. The price does not separate the options.

- **Option 1** is the best on data: one operator, nothing retained, the kill switch in
  place. Its only problem is that it does not work, and when it will is AWS's call.
- **Option 2** works without that case and keeps the IAM role and the AWS bill. Its cost
  is a second operator: Anthropic keeps requests up to 30 days, and its DPA has no ANPD
  clauses. Both gaps are the kind the lawyer already has to answer for AWS (questions 3,
  11 and 12 of the review); the retention one is new, and health conditions arrive in
  free text. Masking before the call narrows it.
- **Option 3** has the same data profile as option 2, plus a key to keep and a second
  bill. Option 2 dominates it.
- **Option 4** blocks the chat's answers and the agent's model slices indefinitely.

## Decision

**Claude Platform on AWS (option 2) now, while Bedrock is blocked; Bedrock (option 1)
when AWS grants the quota.** The author chose not to wait (2026-12-14). The move to
Bedrock later is for the data: one operator and no retention at the model provider. The
Anthropic API (option 3) is dropped: option 2 does the same without a stored key.

The application keeps one seam for this: the model client is built in one place from
configuration, so the move changes the client and the IAM policy, not the prompts or the
eval. The model is chosen by the eval, and the eval is re-run on Bedrock before the move.

Both paths are bound by Anthropic's Usage Policy (effective 2026-12-08). Advising a
person "on their legal rights ... in a specific legal matter" needs a qualified person's
review; "explaining what a law says ... without applying it to the individual's
circumstances" does not. The chat stays on the second side: the prompt and the golden set
hold that line, and the chat says it is an AI.

Before the first request through Claude Platform on AWS:

- **Author:** subscribe in the AWS Console (Marketplace; it accepts Anthropic's
  Commercial Terms); run `aws iam enable-outbound-web-identity-federation` once; create
  the workspace in us-east-2; set a monthly spend limit in the Claude Console with an
  email recipient.
- **Bootstrap (author applies):** the kill switch policy also denies
  `aws-external-anthropic:CreateInference`.
- **`infra/legal-chat`:** the Lambda role gets `aws-external-anthropic:CreateInference`
  on `arn:aws:aws-external-anthropic:us-east-2:<account>:workspace/<id>` and
  `sts:GetWebIdentityToken` plus `sts:TagGetWebIdentityToken`; the workspace id goes in
  SSM (it is an identifier, not a secret).
- **Code:** `inference_geo: "us"` on every request, with a test; `pii.py` masks the
  question before the model call, not only before logs.
- **Data protection:** the actions marked "before Claude Platform on AWS" in section 12 of
  the review, the lawyer's questions 11 and 12 included.

Revisit if: the lawyer makes a zero-retention agreement a condition for option 2; the
eval on Bedrock is worse than on option 2; or the eval needs a feature only one path has.

## Consequences

- Positive: the chat and the agent's model slices no longer wait on a support case; the
  path needs no stored key and keeps one AWS bill; the eval and prompts stay the same on
  both paths.
- Negative:
  - while on Claude Platform on AWS, Anthropic is a second operator, with 30-day
    retention by default and a contract without the ANPD clauses;
  - the cost stop on Claude Platform on AWS leans on Anthropic's spend limit, which lags
    about two hours, plus our own daily model-call ceiling (`quota.py`), which acts
    before each call. Whether Marketplace charges show in AWS Budgets in time for the kill switch is
    to be seen after sign-up;
  - a move to Bedrock later, with a re-run of the eval; the seam keeps it to one module.
- Follow-up: PLAN.md section 3 (path table and definition of done) and the checklist
  items for the data-protection gaps.
