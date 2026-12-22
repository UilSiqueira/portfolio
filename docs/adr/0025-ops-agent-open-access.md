# ADR-0025: the agent's page is open, with per-visitor and daily limits

- **Status:** accepted (2026-12-22)
- **Date:** 2026-12-22
- **Deciders:** portfolio author
- **Basis:**
  - the data-protection review: [docs/governance/data-protection-ops-agent.md](../governance/data-protection-ops-agent.md);
  - the cost per task measured in the bake-off (ADR-0024): about US$ 0.0008 with gpt-oss-120b;
  - ADR-0022 (the legal chat's email sign-in) and ADR-0023 (the author's panel).

## Context

The agent's page calls a paid model for every message. The portfolio's budget is US$ 7–9
a month in all. A recruiter should be able to try it at once; a visitor with bad
intentions should not be able to run up the bill, nor use up the day so that the next
visitor (the recruiter) finds nothing.

## Step 1 — Options

1. **Email sign-in, as the legal chat** (ADR-0022): a code by email, a quota per address.
2. **Open, with limits:** no sign-in; a per-visitor limit counted by a keyed hash of the
   IP; a daily spend cap for everyone; recordings of real runs when the limit is reached.
3. **Open, with only a global cap.**

## Step 2 — Evaluation criteria

| Criterion | Weight |
|---|---|
| A recruiter sees the demo work, at once | 35% |
| The bill is bounded whatever a visitor does | 30% |
| Personal data collected | 20% |
| What one visitor can take from the others | 15% |

## Step 3 — Analysis

| | Email sign-in | Open, with limits | Global cap only |
|---|---|---|---|
| Recruiter, at once | a form, an email, a code: many give up | **yes** | yes, until the cap is used |
| Bill bounded | yes | **yes:** checked before each message, US$ 0.10 a day plus at most one message (about US$ 3 a month) | yes |
| Personal data | email kept 7 days; Gmail as a provider | **a keyed hash of the day and IP for 2 days** | none |
| One visitor against the others | one quota per address | 10 messages a day per IP; beyond that, many IPs. The ready-made cases still play **recordings** of real runs | one visitor can use the whole day |

- A company network can put several visitors behind one IP: they share 10 messages a
  day. Rare for this audience, and the recordings still work.
- The author's panel cannot show who visited, only daily numbers (conversations,
  messages, distinct visitors, cases, live or recorded, decisions, cost, the referring
  site). Knowing who would need a sign-in or links tagged per company; the author
  declined both (2026-12-22).

## Step 4 — Decision

**Option 2.** `limits.py`: 10 messages and 30 conversations per visitor a day, US$ 0.10 a
day for everyone (`OPS_AGENT_DAILY_CAP_USD`), 6 messages per conversation. The
conversation is signed and kept by the page, so the server stores no transcript
(`signing.py`).

If abuse shows up, the next steps, in order: lower the cap; an anti-bot check (Turnstile,
studied in ADR-0022); the email sign-in.

The author also wants the legal chat open on the same model (its email sign-in off,
`access_flow`), which degrades to sources only when its own cap is reached. That change
gets its own update of ADR-0022 and of the chat's data-protection review.
