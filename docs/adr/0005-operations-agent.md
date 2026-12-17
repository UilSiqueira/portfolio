# ADR-0005: Operations agent: a separate serverless project, one core, own tool-use loop

- **Status:** accepted (open to change while slices 1–3 are built)
- **Date:** 2026-12-08
- **Deciders:** portfolio author
- **Basis:** Tradeoff Analysis Framework, `.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`

## Context

The portfolio has a RAG chat (phase 1) and two distributed-systems demos (phases 2 and 3),
but no agent: nothing where the model **takes actions**. Roles that mention agents ask for
tool use, evals, guardrails, human approval and cost control. Research done on 2026-12-08
(job postings, production cases, hiring-manager advice, Brazilian SMB market) found:

- Hiring managers value narrow agents with evals, a baseline and published cost; the
  customer-support agent is the vendors' standard demo
  ([OpenAI CS agents demo](https://github.com/openai/openai-cs-agents-demo),
  [claude-quickstarts](https://raw.githubusercontent.com/anthropics/claude-quickstarts/main/README.md)),
  so it only stands out with rules enforced in code, adversarial evals and cost per task
  ([Bouchard, 2026](https://www.louisbouchard.ai/what-i-look-for-when-hiring-ai-engineers/)).
- Customer support has the most documented production results, almost all reported by
  the companies or their vendors. Remote job postings lean to back-office work in
  regulated domains (hand count of about 50 agent posts in
  [HN "Who is hiring?", December 2026](https://news.ycombinator.com/item?id=50716606)).
- Deployed agents rely on bounded steps and human evaluation
  ([Pan et al., arXiv 2512.04123, Dec 2025](https://arxiv.org/abs/2512.04123)).
- Bedrock AgentCore shows up mostly in AWS consultancy postings.

Constraints:

- Whole portfolio within about US$ 7–9/month; nothing running 24/7.
- The account is on the AWS Free plan with credits. AgentCore is exclusive to the Paid
  plan, and the upgrade cannot be reversed.
- Bedrock model access is still blocked (support case pending).
- The Kafka saga (phase 2) runs on a machine that sleeps; with it off, visitors see a
  recorded replay.
- The author has no legal or accounting background.

## Step 1: Options

1. **A. Agent inside the Kafka saga demo.** Support agent whose tools call the order API;
   the orchestrator accepts a cancel before the pivot and refuses it after.
2. **B. Separate agent on Bedrock AgentCore.** Managed runtime, memory, gateway and
   identity.
3. **C. Separate agent on Bedrock Agents (classic).** Managed orchestration with action
   groups (Lambda).
4. **D. Separate agent with a hand-written tool-use loop in Lambda**, one core and three
   scenarios (consumer returns, charge disputes, fiscal reconciliation), tools behind an
   interface with a DynamoDB adapter now and a saga adapter later.
5. **E. Like D, on a framework** (e.g. LangGraph) instead of a hand-written loop.
6. **F. Defer** until phase 1 is closed.

## Step 2: Evaluation criteria

| Criterion | Weight | How it is measured |
|---|---|---|
| Always available to a recruiter | high | works at any hour without starting a machine |
| Cost | high | idle cost and US$ per task against the monthly budget |
| Control and evaluability | high | can the loop, budgets and gates run in CI with a fake model? |
| Hiring signal | high | matches what postings and hiring managers name |
| Operational complexity and lock-in | medium | moving parts, plan upgrades, vendor-specific APIs |
| Legal risk | medium | how much the agent's output looks like legal or tax advice |

## Step 3: Analysis

| Criterion | A. Inside the saga | B. AgentCore | C. Bedrock Agents | D. Own loop, separate | E. Framework, separate |
|---|---|---|---|---|---|
| Always available | no: replay when the machine sleeps | yes | yes | yes | yes |
| Cost | machine hours + tokens | needs the irreversible Paid upgrade | tokens + orchestration calls (pricing and Free-plan availability not verified) | tokens only; Lambda + DynamoDB ~US$ 0 idle | tokens only; larger package |
| Control and evaluability | high | medium: managed runtime | low: orchestration prompt is managed | high: every step is our code | high, with the framework's abstractions |
| Hiring signal | rare and strong (pivot rule) | AWS consultancies | low | strong if rules, evals and cost are published | LangGraph is named in some postings |
| Complexity and lock-in | needs phase 2 first | high | high | low: ~a few hundred lines | medium: dependency churn |
| Legal risk | low | n/a | n/a | medium: deadline calculator; mitigated by escalation | same as D |

Evidence: the research notes of 2026-12-08 (kept outside the repo); `PLAN.md` section 1
(cost) and section 3c; the AWS Free plan state checked on 2026-12-07 (AgentCore: Paid
plan only).

## Step 4: Decision

**D.** A separate, always-on serverless agent with a hand-written tool-use loop in
Lambda and one core shared by three scenarios, built in the order of `PLAN.md` section
3c: deterministic rules and evals first (no Bedrock needed), then the loop.

- **The agent proposes, the system decides.** Every action goes through a backend that
  applies the rule (CDC deadlines, refund amount limit, human approval of reconciliation
  fixes) and can refuse whatever the model asks.
- **A becomes an adapter, not a separate agent:** when the saga exists, the same agent
  points at its order API, and the "cancel before and after the pivot" case is recorded
  for replay mode.
- **Interpretive legal points are escalated:** the deadline calculator refuses them and
  hands off to a person; reconciliation stays simulated and never gives tax advice.

Revisit if:
- the target shifts to AWS consultancy roles (AgentCore becomes worth the Paid upgrade
  and a budget review);
- the hand-written loop grows past what is easy to read (consider E);
- Bedrock stays blocked after slices 1–2 (use Claude through the Anthropic API, already
  the recorded alternative; the decision itself does not change);
- the remote international market becomes the focus (build reconciliation before the
  chat scenarios).

## Consequences

- Positive:
  - a recruiter can try it at any hour, at near-zero idle cost;
  - reuses the legal chat's retriever, scope gate, eval pattern, CI gate and OIDC deploy;
  - slices 1–2 can start while Bedrock is blocked;
  - the phase 2 saga joins later without rewriting the agent.
- Negative / debt taken on:
  - a fourth project to maintain;
  - our own loop, budgets and handoff code to test, with no managed runtime;
  - token cost grows with visitors: daily quota and model choice by eval are required;
  - a support agent is a common demo; it only stands out if the evals and cost are
    published.
- Follow-up actions:
  - threat model for the agent (prompt injection through order notes, another person's
    order, "ignore the rules");
  - `/lgpd-review` before storing any transcript;
  - ADR for the model choice after the bake-off (slice 4);
  - check the Decreto 13.135/2026 text at Planalto before citing it (the research says it
    replaced Decreto 11.034/2022 on customer service; not verified).
