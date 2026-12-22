# Data protection: ops-agent (the support agent's public page)

- **Date:** 2026-12-22
- **Method:** `lgpd-review` skill. Facts are from its `reference.md` (checked 2026-12-06 to
  2026-12-14) and from the legal chat's review,
  [data-protection-legal-chat.md](data-protection-legal-chat.md), which covers the same
  provider, Region and model. PL 2338/2023 status checked 2026-12-22.
- **Status:** engineering review, **not legal advice**. To be reviewed by a lawyer, with
  the legal chat's review. The author has no legal background: their reading counts as
  "reviewed by the author", not by a lawyer.
- **Scope:** the page and API in `projects/ops-agent/src/ops_agent/web/`, deployed as one
  Lambda behind a public Function URL in us-east-2 (stack `infra/ops-agent`), with no
  sign-in (ADR-0025). Reconciliation (slice 5) and the saga adapter (slice 6) are out of
  scope.

## 1. Roles

- **Controller:** the portfolio author, as a natural person.
- **Operator:** AWS: Lambda, CloudWatch Logs, DynamoDB, SSM Parameter Store and Bedrock
  (gpt-oss-120b, `openai.gpt-oss-120b-1:0`, in-Region in us-east-2). On Bedrock the model
  provider has no access to prompts or completions (AWS data-protection page), so OpenAI
  is not an operator here; the same analysis as the legal chat's section 1.
- **No other provider.** No email, no anti-bot, no analytics, no cookies.
- **Small-scale agent (Res. 2/2022):** probably yes, **to confirm** (as for the legal
  chat): a natural person; the specific high-risk criterion is met (an LLM agent is
  "emerging technology"), the general one is not expected to be (a demo capped at 10
  messages per visitor a day, fictional customers, no decision about the visitor).

## 2. Data map

The customers, orders and charges are **fictional** (`seed.py`), copied into a session
partition for each conversation. What can be personal is what the visitor brings: their
IP address and whatever they type.

| Data | Whose | Collected at | Stored where | Retention | Access | Personal? Sensitive? |
|---|---|---|---|---|---|---|
| IP address | visitor | each request (Function URL `sourceIp`) | **not stored, not logged** by our code; used in memory to compute the keyed hash below. CloudTrail data events for Lambda are not enabled | — | — | personal |
| Keyed hash of day and IP, with that day's message and conversation counters (`IP#…`) | visitor | each conversation start and message (`limits.py`) | DynamoDB, us-east-2 | 2 days (TTL); the key mixes in the day, so the value changes daily | the Lambda's role; the author | personal (pseudonymized: the author holds the key) |
| The visitor's messages | visitor | the chat box (up to 500 characters) | **not stored by the server.** Sent to the model, then returned to the page inside the signed history (`signing.py`), which lives in the page's memory only (no storage API; a reload drops it) | the request | AWS (Bedrock, retention mode `none`) | may contain anything typed, including sensitive data |
| The visitor's messages at Bedrock | visitor | each model call, with the history and the fictional order data | Bedrock, `openai.gpt-oss-120b-1:0`, **us-east-2 only** (no cross-Region profile) | the request: the account's retention mode is `none` in us-east-2 since 2026-12-10 ("No request or response data is written to durable storage by AWS") | AWS; not OpenAI | as typed |
| The session's copy of the store and the audit of backend decisions | fictional customer | conversation start; each action | DynamoDB, us-east-2 | 6 hours (TTL) | the Lambda's role; the author | **not personal.** The audit keeps the tool's parameters: order and charge ids and enum codes (claim, dispute reason), validated by the tool schemas, never free text. The model's free-text `handoff_to_human` reason is returned to the page and not stored |
| Daily spend (`SPEND#…`) | — | after each message | DynamoDB | 3 days | — | not personal |
| Daily counters for the author's panel (`STATS#…`) | — | each conversation, message, recording played | DynamoDB | 90 days | the author | not personal: counts per day (conversations, messages, distinct visitors as a number, cases, decisions, stops, cost) and the **host name** of the referring site (`linkedin.com`, `direct`). A host name can name a person's own site; treated as low risk |
| Logs | — | each request and turn | CloudWatch Logs, us-east-2 | 14 days (set in `infra/ops-agent`) | the author | not personal: path, status, time; per turn the persona, stop, tool names, decisions, tokens, cost and seconds. **No message text, no IP** |
| Signing key | — | — | SSM SecureString | until rotated | the Lambda's role | secret, not personal |

## 3. Legal basis per purpose

| Purpose | Data | Basis (art. 7) | Notes |
|---|---|---|---|
| Answer the visitor's message (the demo itself) | the message, at Bedrock | V: preliminary steps at the data subject's request, or IX: legitimate interest (**to confirm**) | The visitor asks for the answer; nothing is kept |
| Abuse and cost protection: 10 messages per visitor a day, 30 conversations, the daily spend cap | keyed hash of day and IP, counters | IX: legitimate interest | Balancing test below |
| Know how the portfolio is used | daily counters, referring host | none needed for the counters (not personal); IX for the referring host if a lawyer sees it as personal | Aggregate only; the author sees no visitor |
| Operation | logs without text or IP | IX: legitimate interest | Minimized |

**Balancing test for the per-visitor limit (art. 10), a draft for the lawyer:**

1. **Purpose:** keep the model's cost bounded and the demo usable for everyone; without
   a per-visitor limit one person can use the whole daily cap.
2. **Necessity:** a keyed hash of the day and the IP, and two counters, for 2 days. No
   IP, no name, no profile, no tracking across days (the hash changes daily) or sites.
   The alternative, an email sign-in, collects more data (ADR-0025).
3. **Balance:** a visitor of a public demo expects a usage limit; the hash cannot be
   reversed without the key and reveals nothing beyond "some visitor sent n messages
   today".
4. **Safeguards:** the notice under the chat box, the 2-day TTL, the key in SSM, the
   table readable only by the Lambda's role and the author.

## 4. Sensitive data and vulnerable groups

The cases are about returns and charges, but the box is free text: a visitor can type a
name, a CPF or a health condition. Mitigations in place:

- the notice under the box: the people are fictional, do not write personal data;
- the server stores no message (section 2) and logs none;
- Bedrock keeps nothing (retention mode `none`); no training on inputs or outputs (Bedrock
  FAQ);
- 500 characters per message, 6 messages per conversation.

**Minors:** no age check; the page does not target children. The same position as the
legal chat.

## 5. International transfer

| Provider | Region | Mechanism (art. 33) | Evidence | Gap |
|---|---|---|---|---|
| AWS (Lambda, CloudWatch, DynamoDB, SSM, Bedrock) | us-east-2 only | II: contractual guarantees (AWS DPA in the Service Terms § 1.14.1; "meets the requirements of LGPD") | AWS Brazil data privacy page; Service Terms | The same as the legal chat: the ANPD standard clauses (Res. 19/2024) are not shown in AWS's pages. **To confirm with the lawyer and AWS** |

For a client deployment: everything here can run in `sa-east-1` if the chosen model is
served there; check before offering.

## 6. Retention and deletion

| Category | Period | Enforced by |
|---|---|---|
| Keyed hash of day and IP, counters | 2 days | DynamoDB TTL (`expires_at`, `limits.py`); every read also ignores the day's key |
| Session store copy and audit (fictional) | 6 hours | DynamoDB TTL (`seed.SESSION_TTL`) |
| Daily spend | 3 days | DynamoDB TTL |
| Daily counters | 90 days | DynamoDB TTL |
| Messages | none on the server | not written: the signed history travels with the page |
| Messages at Bedrock | none | the account's retention mode `none` in us-east-2 (not in Terraform yet, as for the legal chat) |
| Logs | 14 days | CloudWatch log group retention (`infra/ops-agent`) |

TTL deletes within a few days of `expires_at`; the code reads the hash with the day in
the key, so an expired item is never used. Point-in-time recovery is off for this table:
no backup outlives the TTL.

## 7. Data subject rights

| Right (art. 18) | How it is fulfilled | Response time |
|---|---|---|
| Confirmation and access | Through the contact channel. The only item that relates to a visitor is the keyed hash of their IP for the day; the author can compute it for an IP the visitor gives and read the counters. Messages are not kept | immediately (simplified) or 15 days, doubled for small-scale agents |
| Correction | nothing to correct: counters only | — |
| Deletion | the item expires in 2 days; on request, the author deletes it earlier with the same hash | immediately |
| Portability, sharing information | the counters; no sharing beyond AWS | 15 days |
| Channel | the contact email in the page footer, the same as the legal chat (Res. 2/2022 art. 11) | — |

## 8. Security measures

| Control | Where |
|---|---|
| No customer words stored; conversation signed (HMAC-SHA256) and bound to its session, so the page cannot forge tool results or move a history between sessions | `web/signing.py`; tests in `tests/test_web.py` |
| Actions decided by the backend: identity from the signed session, never from the model; idempotency key per tool call; amounts computed by the backend | `service.py`, ADR-0005; the eval's gates |
| Limits before the model: 10 messages per visitor a day, 30 conversations, US$ 0.10 a day for everyone; fails closed if the table cannot be read | `web/limits.py`, `web/app.py` |
| IP never stored or logged; keyed hash with a daily key | `limits.py`, `signing.ip_key` |
| Strict page policy: no third-party scripts, `default-src 'none'`, no referrer sent | `web/app.py` `SECURITY_HEADERS` |
| Least privilege: the Lambda's role reads and writes only its table, reads only its SSM parameter, calls only the one model; a permissions boundary set by bootstrap | `infra/ops-agent`, `infra/bootstrap/ops-agent.tf` |
| Reserved concurrency and the account's Budgets kill switch on Bedrock | `infra/ops-agent`, `infra/bootstrap/budget.tf` |
| No long-lived keys (deploy through OIDC); secret scanning in CI | CI, gitleaks |
| Model-specific risks (prompt injection through an order note, false authority, another customer's order) | the adversarial scenarios: `docs/evals/ops-agent.md`; threat list in ADR-0005 |

## 9. Incident response

The legal chat's steps apply (its section 9): assess relevance with Res. 15/2024 art. 5;
notify the ANPD and the data subjects within 3 business days (6 as a small-scale agent);
register every incident for 5 years. Here a leak of the table exposes keyed hashes and
counters and fictional data; a leak of the signing key lets someone forge a history for
their own session (no other visitor's data exists to read). Rotate the key in SSM; old
sessions then fail closed. The written runbook is still the pending action of the legal
chat's review.

## 10. Transparency

- **Notice under the chat box** (`web/static/index.html`, both languages): the people are
  fictional; do not write personal data; the message goes to an AI model on AWS in the US,
  which does not keep it; nothing written is saved; a code derived from the IP is kept for
  up to 2 days to count the daily limit.
- **Art. 9 items:** purpose (the demo and the limit), form and duration (above), the
  controller and contact (footer), sharing (AWS, US), rights (the contact). The
  controller's name is not on the page yet: action below.
- **AI disclosure:** the header says it is an AI agent; every answer is the agent's. The
  footer says the answers apply the store's rules and are not legal advice.

## 11. Open questions for the lawyer

1. The legal basis for answering a visitor's message on a public demo: art. 7 V or IX?
2. Is a keyed hash of the day and the IP, kept 2 days for a usage limit, acceptable under
   legitimate interest with this notice? Is a RIPD advisable (art. 10 § 3)?
3. Is the referring site's host name personal data when it is a person's own domain?
4. The AWS transfer mechanism (shared with the legal chat's question).
5. Small-scale status (shared with the legal chat).
6. PL 2338/2023: still in the Câmara's special committee, not law (Senate page snapshot
   of 2026-07-20; no report found on 2026-12-22). Revisit if it passes.

## 12. Actions

- [ ] The controller's name in the footer, as the legal chat should too (art. 9 III; the
      author decides, before deploy)
- [x] Log group retention 14 days and point-in-time recovery off, in `infra/ops-agent`
      (`main.tf`, written 2026-12-22; in force from its first apply)
- [ ] Bedrock retention mode `none` in Terraform when the provider supports it (shared
      with the legal chat)
- [ ] Incident runbook and register (shared with the legal chat)
- [ ] Update this review if transcripts are ever kept, or if the legal chat drops its
      email sign-in for the same per-IP model (that change updates its own review)

## Sources

- The legal chat's review and its sources:
  [data-protection-legal-chat.md](data-protection-legal-chat.md) (Bedrock data protection,
  data retention, FAQ; AWS Brazil data privacy; Service Terms; LGPD; Res. 2/2022, 15/2024,
  19/2024)
- [PL 2338/2023 (Senado / Congresso)](https://www.congressonacional.leg.br/materias/materias-bicamerais/-/ver/pl-2338-2023),
  [Câmara special committee](https://www2.camara.leg.br/atividade-legislativa/comissoes/comissoes-temporarias/especiais/57a-legislatura/comissao-especial-sobre-inteligencia-artificial-pl-2338-23/atribuicoes)
  (2026-12-22)
