# ADR-0003: Personal data in legal-chat: minimize first, us-east-2 for the demo, lawyer before phase 1b

- **Status:** accepted for the preview; the phase 1b items wait for the lawyer's review
- **Date:** 2026-12-06
- **Deciders:** portfolio author
- **Basis:**
  - review: [docs/governance/data-protection-legal-chat.md](../governance/data-protection-legal-chat.md);
  - project skill `lgpd-review` and its sources.

## Context

The chat receives free text. People will type CPFs, debts and health conditions, because
questions about health plans are in scope. Today the chat stores nothing tied to a
person. Phase 1b adds an email identity, conversation history and feedback.

The project's AWS account is limited to us-east-2 (US). The ANPD recognizes only the EU
as adequate (Res. 32/2026). AWS's public pages do not show the ANPD standard clauses.

## Options

| | Option | For | Against |
|---|---|---|---|
| A | **Minimize, in us-east-2:** never log raw text, mask before logs, short retention enforced by configuration, delete on request; transfer mechanism confirmed by a lawyer | Works now; least data means least risk and least work for rights requests | The transfer basis for the US is still open (ADR text, section 5 of the review) |
| B | Move everything to São Paulo (`sa-east-1`) | No international transfer for storage | The account policy denies it; the model call may still leave Brazil; more cost and setup for a demo |
| C | Keep full questions in logs for quality work | Richer debugging and eval mining | Stores sensitive data for no user benefit; conflicts with the principle of necessity (art. 6 III) |

## Decision

**A.**

**Preview (in force):**

- no raw question in logs;
- PII masked before the trace;
- CloudWatch retention of 14 days, in Terraform;
- no analytics or cookies;
- nothing used for training.

**Phase 1b (conditions to start it):**

- the lawyer has reviewed the data-protection document;
- the privacy notice and the contact channel are published;
- "delete all my data" and the history export exist;
- the incident runbook exists;
- TTL enforced on every table holding personal data.

**Clients:** offer storage in `sa-east-1` as an option. Decide per client after checking
model availability there.

**Revisit:**

- when Bedrock is enabled, for prompt retention;
- if PL 2338/2023 becomes law;
- if the review's open questions change the transfer basis.

## Consequences

- Quality work uses the golden sets and user feedback, which is given with explicit
  consent, instead of mining logs.
- Rights requests stay simple: logs cannot be tied to a person, and they expire in 14 days.
- The same review becomes a sellable deliverable for client deployments (`lgpd-review`).
