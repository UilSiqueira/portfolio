# Data protection: legal-chat

- **Date:** 2026-12-06
- **Method:** the author's LGPD review checklist. Facts come from
  [lgpd-reference.md](lgpd-reference.md), checked on 2026-12-06 in primary sources.
- **Status:** engineering review, **not legal advice**. A lawyer reviews it before phase 1b
  (sign-up and history), which is when the chat starts storing data about identified people.
- **Decisions:** [ADR-0003](../adr/0003-legal-chat-data-protection.md);
  [ADR-0007](../adr/0007-legal-chat-embeddings-cohere.md) for the embedding model;
  [ADR-0017](../adr/0017-legal-chat-claude-access-path.md) for the path to Claude;
  [ADR-0018](../adr/0018-legal-chat-answer-model-bedrock.md) for the answer model.
- **Updated 2026-12-10:** question embeddings move to Cohere Embed v4 on Bedrock, through
  the US cross-Region profile; Bedrock data retention checked (sections 1, 2, 5, 8, 11, 12).
- **Updated 2026-12-12:** the access emails (sign-in link and code) go out through a
  Gmail account used only for the portfolio, over SMTP, instead of SES
  ([ADR-0014](../adr/0014-access-email-gmail-smtp.md)). Google's role and the copies in
  the account's Sent folder are new (sections 1, 2, 3, 5, 6, 8, 9, 10, 11, 12). The flow
  is not built yet: nothing is stored or sent until the actions in section 12 marked
  "before the access flow" are done.
- **Updated 2026-12-14:** Claude Platform on AWS reviewed as the path for the answers
  while Bedrock is blocked (ADR-0017). Unlike Bedrock, it makes **Anthropic an
  operator**, under its own DPA, with 30-day retention by default (sections 1, 2, 4, 5,
  6, 7, 8, 9, 10, 11, 12). Nothing is sent to Anthropic until the actions in section 12
  marked "before Claude Platform on AWS" are done.
- **Updated 2026-12-14, later:** the Claude Platform on AWS sign-up failed (AWS
  Marketplace refused the agreement), so nothing goes to Anthropic. The answers are
  written by **DeepSeek V3.2 on Bedrock** instead (ADR-0018): AWS stays the only operator,
  in us-east-2, with retention mode `none` (sections 1, 2, 5, 6, 10, 12).
- **Updated 2026-12-16:** gpt-oss-120b on Bedrock writes the answers as well as checking
  them (ADR-0021); DeepSeek V3.2 checks only the answers that say what the law does not
  say. No new operator, Region or data: both models already received the same masked
  question and law text (section 2).
- **Updated 2026-12-16, later:** the access flow is designed before it is built
  ([ADR-0022](../adr/0022-access-flow-data-minimization.md)). The address is kept
  **7 days in DynamoDB** (us-east-2), so the author can see who tried the chat
  (`make who-tried`); no Turnstile at first, so Cloudflare receives nothing; a
  legitimate-interest balancing test for the quota and the list; the sent copy is removed
  from Gmail by the sending code. Google's Brazil section and
  Cloudflare's Turnstile terms read verbatim (sections 1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12).
- **Updated 2026-12-22:** the chat opens: no email sign-in (ADR-0022, last update). A
  visitor gets 10 questions a day from the model, counted under an HMAC of the day and the
  IP (the IP is not stored; TTL 2 days). The chat no longer collects addresses and no
  longer sends email, so Google stops receiving visitors' data for it; the records
  already kept expire with their TTL, within 7 days. The access table stays for the
  author's panel, whose sign-in code goes to the author only. Rows marked *access flow*
  below describe the past flow until its records are gone (sections 2, 3, 6, 7, 10, 12).

## 1. Roles

- **Controller:** the portfolio author, as a natural person. They decide the purpose and the means.
- **Operators:**

  | Operator | What it does | Status |
  |---|---|---|
  | AWS | Lambda, CloudWatch; Bedrock (Cohere Embed v4 for question embeddings; DeepSeek V3.2 for answers, ADR-0018); DynamoDB (the daily model-call counter, no personal data; later sign-up and quota) | in use |
  | Cloudflare | Turnstile, the anti-bot check | not used at first (ADR-0022): per-IP and per-email caps instead. If added: "a data processor of Signals that we process to provide the Turnstile service", but "a data controller of Signals that we process to improve Turnstile's bot detection capabilities" (Turnstile Privacy Addendum, read 2026-12-16) |
  | Google (Gmail, a personal account) | sends the sign-in email; keeps a copy of each in the account's Sent folder | from the access flow (ADR-0014) |
  | Anthropic, PBC (Claude Platform on AWS) | would write the answer from the question and the retrieved law text | not in use: the sign-up failed on 2026-12-14; the path stays in the code (ADR-0017) |

  **Google is not an operator under a contract.** Google's processor terms (the Cloud
  Data Processing Addendum, "Google is a processor and Customer is a controller") cover
  Google Workspace and Google Cloud accounts; no processor terms for personal accounts
  were found. Google's privacy policy (effective 2026-12-10, Portuguese text read
  verbatim on 2026-12-16), section "Requisitos do Brasil": "Para usuários localizados no
  Brasil, … o controlador de dados responsável por suas informações é a Google LLC". It
  cites no LGPD legal basis. For the visitor's address in a sent email, Google may
  therefore be a separate controller rather than our operator (question 9 in section 11).

  On Bedrock, the model providers (Cohere, Anthropic, DeepSeek) have no access to prompts or
  completions, per AWS's data-protection page, and retained data "are not shared with
  third-party model providers" (data-retention page). AWS runs the models in accounts
  it owns, so the providers are not operators here. Their models are licensed through
  AWS Marketplace under each provider's EULA. Cohere's (read 2026-12-10) says "Cohere
  will not have access to or receive any Customer Data" except support data the customer
  sends, and "nor will Cohere train its models on Customer Data"; it has no DPA or
  processor clause. DeepSeek serverless models "are sold by AWS" (third-party model
  terms, DeepSeek section, read in a summary on 2026-12-14; the verbatim text is **to
  confirm**), under the model's own license, linked from the model card.

  **Claude Platform on AWS is different.** Anthropic, not AWS, runs it: "Anthropic is the
  data processor for inference inputs and outputs. AWS processes billing and identity
  metadata under the marketplace model." Sign-up accepts Anthropic's Commercial Terms,
  which incorporate its Data Processing Addendum ("Customer is the controller and
  Anthropic is Customer's processor"). On that path Anthropic is an operator under a
  contract, and AWS stays the operator for everything else.
- **Small-scale agent (Res. 2/2022):** probably yes, **to confirm**.
  - A natural person qualifies.
  - The high-risk test needs a general criterion and a specific one:
    - Specific criterion: met. A chat with an LLM is "emerging or innovative technology".
    - General criterion: not expected to be met. A portfolio demo with a quota of a few
      questions per email is not large scale. General legal information does not
      significantly affect anyone's rights.
  - If it holds, the incident and response deadlines double and an encarregado is not
    mandatory, but a contact channel is.
- **Client deployment:** the client is the controller and we are an operator. Section 5
  changes, and the client's own review prevails.

## 2. Data map

| Data | Whose | Collected at | Stored where | Retention | Access | Personal? Sensitive? |
|---|---|---|---|---|---|---|
| Question text | visitor | the page, `POST /api/ask` | not stored raw. Lambda memory only during the request | the request | — | may contain anything typed: CPF, name, **health condition**, debts |
| Masked question plus trace (gate decision, retrieved ids, timings) | visitor | `app.py`, one log line per answer | CloudWatch Logs, us-east-2 | **14 days** (Terraform `log_retention_days`) | the author's AWS account | still personal if a name or address was typed. `pii.py` masks only CPF, CNPJ, email, phone and card |
| IP address | visitor | Function URL | not logged by our code. CloudTrail data events are not enabled | — | — | personal |
| *Open chat (since 2026-12-22):* keyed hash of the day and the IP (`/portfolio/access/hash-key`), questions asked that day | visitor | `POST /api/ask` that reaches the model (`quota.VisitorQuota`) | DynamoDB counter table, us-east-2; never logged | **2 days** (TTL) | the chat Lambda's role (update only); the author's AWS account | personal (pseudonymized: the author holds the key) |
| *Access flow (ADR-0022):* email address, sign-up time, consent time and notice version, first and last sign-in, number of sign-ins, the 24-hour window's start and questions, questions in all and per day, last question's time, sends of the day | signed-up visitor | sign-up form | DynamoDB, us-east-2; never logged (`pii.mask`) | **7 days after the last sign-in or question** (TTL moved by each use) | the chat Lambda's role, item by item; the panel's role and the author (the panel, ADR-0023; `make who-tried`; the DynamoDB console) | personal |
| *Access flow:* keyed hash of the IP, sign-ups that day | visitor | sign-up request | DynamoDB, us-east-2 | 24 h (TTL) | the author's AWS account | personal (pseudonymized) |
| *Access flow:* magic-link token and 6-digit code | signed-up visitor | the sign-in email | DynamoDB (a hash of each, not the value) | 15 minutes, single use | — | authentication data (incident criterion) |
| *Access flow:* the sign-in email (visitor's address, link, code) | signed-up visitor | the chat Lambda, over `smtp.gmail.com:587` | Google: delivered, and a copy saved automatically in the account's Sent folder ("Sent messages are automatically copied to the Gmail/Sent folder if your email client uses SMTP"); Google's data centers worldwide | until deleted; the sending code (`mailer.py`, ADR-0022) moves its own copy from Sent to Trash over IMAP right after sending and expunges it there; whether it then sits in Trash up to 30 days depends on the account's IMAP expunge setting (section 6) | the account holder (the author); Google | personal; the link and code are authentication data until they expire (15 minutes) |
| *Access flow:* session cookie (random token; the server keeps its hash and the email hash) | signed-up visitor | browser | browser; DynamoDB, us-east-2 | 24 h (cookie `Max-Age` and TTL) | — | personal (identifier) |
| *Phase 1b:* conversation history and titles | signed-up visitor | chat | DynamoDB, us-east-2 | 30 days (TTL); the delete button acts at once | the user's session; the author | as for the question text |
| *Phase 1b:* feedback and comment | signed-up visitor | 👍/👎 | with the trace | to define | the author | as for the question text |
| *If Turnstile is added:* "client IP address, TLS Fingerprint, User-Agent Header and Sitekey and associated origin" | visitor | sign-up form | Cloudflare | no Turnstile-specific period found | Cloudflare | personal |
| *With Bedrock:* question text sent to Cohere Embed v4 to search the law (ADR-0007) | visitor | the retriever | Bedrock, profile `us.cohere.embed-v4:0`: called from us-east-2, processed in us-east-1, us-east-2 or us-west-2 | the request: the account's Bedrock retention mode is `none` in us-east-2 since 2026-12-10. Whether that setting also governs the part processed in us-east-1 or us-west-2 is **not documented** (section 12) | AWS; not Cohere | as for the question text |
| *With Bedrock (ADR-0018, ADR-0021):* masked question plus retrieved law text sent to gpt-oss-120b to write the answer (DeepSeek V3.2 until 2026-12-16), and again with the answer to check its claims (ADR-0019): to gpt-oss-120b, or to DeepSeek when the answer says what the law does not say. Since the answer streams (ADR-0020) the check runs up to three times, each on the answer so far: up to four calls per question, the same data | visitor | `answer.py`, `guardrails/grounding.py` | Bedrock, `deepseek.v3.2` and `openai.gpt-oss-120b-1:0` on demand **in us-east-2 only** (in-Region model ids, no cross-Region profile; gpt-oss: `ON_DEMAND`, `ACTIVE`, read 2026-12-15) | the request: retention mode `none` in us-east-2. Neither model is among those that require retention, and the eval's calls succeeded under `none`, which would block such a model | AWS; not DeepSeek, not OpenAI (open-weight models served by Bedrock) | as for the question text, minus what `pii.py` masks |
| *With Claude Platform on AWS (ADR-0017, while Bedrock is blocked):* question plus retrieved law text sent to Claude | visitor | `answer.py` | Anthropic, on AWS infrastructure (a workspace created after 2026-09-18 and bound to us-east-2); inference pinned to the US with `inference_geo: "us"`; storage at rest in the US (workspace geo `us`, the only value) | Anthropic's API policy: deleted within **30 days**; up to **2 years** if flagged as violating the Usage Policy. No zero-retention agreement (it is given on request, per organization) | Anthropic; AWS sees billing and identity metadata | as for the question text |

The corpus (laws, súmulas) and the golden sets hold no personal data. The golden questions are synthetic.

## 3. Legal basis per purpose

**Proposals for the lawyer, not decisions.**

| Purpose | Data | Basis (art. 7) | Notes |
|---|---|---|---|
| Answer the question | question, trace during the request | V: steps requested by the data subject | The visitor asks for the answer |
| Abuse and cost protection: quota, per-IP caps | email, IP hash, counters; since 2026-12-22 only the keyed hash of the day and the IP, and its counter | IX: legitimate interest | Balancing test below; the ANPD may request a RIPD (art. 10 § 3). Open chat: the hash lives 2 days and is said next to the question box |
| Know who tried the portfolio (a recruiter or a curious visitor) | email, sign-ins, questions in all and per day | IX: legitimate interest | Balancing test below; said on the form; 7 days after the last use |
| Send the sign-in email | email address | V: steps requested by the data subject | The visitor asks for the link; the email goes through Google (section 5) |
| Transfer of the address to Google (US) | email address | art. 33 VIII: specific, highlighted consent, with prior notice of the international transfer | A separate checkbox on the form, unticked; proposal for the lawyer (questions 9 and 15) |
| Logs for operation and quality | masked trace, 14 days | IX: legitimate interest | Minimized: masked, short retention |
| Sign-up and history | email, history | I: consent (planned checkbox) **or** V | Consent can be revoked. Revocation must delete the history at once |
| Feedback | rating, comment | I: consent, given by the click itself, with a notice next to the button | |
| "Who tried what" list | email, sign-up time, questions used | see "know who tried" above | A command (`make who-tried`), not a page (ADR-0022) |
| Later contact | email | I: separate opt-in | Already in the PLAN; not built |

**Balancing test for the quota and the list (art. 10), a draft for the lawyer:**

1. **Purposes:** keep the model's cost bounded and the chat usable for everyone (without
   a per-person limit, one visitor can use the day's global cap of model calls, 200 since
   2026-12-16); and
   let the author, who runs the portfolio to find work, know who tried it.
2. **Necessity:** the address, counters (questions in the 24-hour window, in all and
   per day; sign-ins) and a few times (sign-up, consent, sign-ins, last question), until
   7 days after the last use; a keyed hash of the IP for one day, to cap sign-ups. No name,
   no profile, no tracking across sites, no question text, no later contact.
3. **Balance:** the visitor asked for access and is told, on the form, that the author
   sees the address and when it was used, until 7 days after the last use. A recruiter who tries a candidate's
   portfolio expects the candidate to know. The risk is low: the record shows that an
   address asked some questions; the questions are not linked to it.
4. **Safeguards:** notice on the form, deletion on request (section 7), TTL of 7 days
   after the last use,
   the table readable only by the chat Lambda's role and the author.

## 4. Sensitive data and vulnerable groups

Questions about health plans are in scope for the chat, so people will describe health
conditions. That is **sensitive data** (art. 5 II), arriving through free text.

**Mitigations:**

- **Today:**
  - the question is never logged raw;
  - CPF, phone, email and card are masked;
  - logs are kept 14 days;
  - nothing is used to train models (Bedrock FAQ; Anthropic's Commercial Terms: "Anthropic
    may not train models on Customer Content").
- **Action:**
  - a line in the UI: "não escreva dados pessoais nem de saúde";
  - mask more categories only if a measurement shows a need (names are hard to
    mask without breaking legal text);
  - never send traces to third-party analytics;
  - with Claude Platform on AWS, mask the question with `pii.py` **before the model call**
    too, not only before logs: the answer does not need a CPF, an email or a card number,
    and Anthropic keeps the request up to 30 days.

**Minors:** no age check. The chat gives general consumer-law information and does not
target children. A notice in the terms of use is enough for a demo.

## 5. International transfer

us-east-2 is in the US. Every Region outside Brazil is a transfer. The only adequate
jurisdiction recognized by the ANPD is the EU (Res. 32/2026), so a mechanism from art. 33
is needed.

| Provider | Region | Mechanism (art. 33) | Evidence | Gap |
|---|---|---|---|---|
| AWS (Lambda, CloudWatch, DynamoDB, SES, Bedrock) | us-east-2; Bedrock model calls also us-east-1 and us-west-2 (US profiles) | II: contractual guarantees. AWS's DPA is part of the Service Terms (§ 1.14.1), and AWS says it "meets the requirements of LGPD" | AWS Brazil data privacy page; Service Terms | AWS's pages do not show the **ANPD standard clauses** (Res. 19/2024), which must be adopted without changes. EU SCCs are not recognized as equivalent. **To confirm with the lawyer and AWS** |
| Cloudflare (Turnstile, not used at first) | global | II: its Customer DPA (version 6.4, effective 2026-04-03): "the appropriate standard contractual clauses and additional safeguards shall apply" | DPA section 6 names EU SCCs, the UK Addendum, the Swiss FADP, the EU-US DPF and the Global CBPR | **No mention of Brazil, the LGPD or the ANPD clauses** (read in part verbatim, the rest in a summary); and for "improve Turnstile's bot detection capabilities" Cloudflare is a controller, outside the DPA. One more reason to start without it |
| Anthropic (Claude Platform on AWS, ADR-0017) | US: inference with `inference_geo: "us"` ("Inference runs only in US-based infrastructure"), storage in the US. Without it, inference "may run in any available geography" | II: contractual guarantees. The DPA is incorporated in the Commercial Terms | Anthropic DPA (effective 2025-02-24): EU SCCs, UK and Swiss addenda | **No mention of Brazil, the LGPD or the ANPD clauses** (the same gap as AWS). Governing law is California's. Subprocessors are listed "Worldwide" (AWS, Google Cloud, Azure); the Claude Platform on AWS page says it runs on AWS infrastructure. **To confirm with the lawyer** |
| Google (Gmail, personal account) | worldwide: "Temos servidores em todo o mundo"; "suas informações podem ser processadas em servidores localizados fora do país em que você vive" (privacy policy, verbatim, 2026-12-16) | **none found for a personal account**: no processor terms, so no contractual guarantees under art. 33 II | Cloud Data Processing Addendum (Workspace and Cloud only); Google privacy policy | The widest gap in this review. Options for the lawyer: accept for a demo with specific consent under art. 33 VIII at sign-up (the form says the email is sent by Google, outside Brazil); or move sending to SES with a domain (AWS DPA, ADR-0014) |

**For clients:**

- offer storage in **São Paulo (`sa-east-1`)**: DynamoDB, logs and S3;
- the model call is the hard part: check whether Bedrock serves the chosen model in
  `sa-east-1`, or whether only a cross-Region profile does, and what that means for
  transfer;
- DeepSeek V3.2 is listed in-Region in `sa-east-1` (model card, 2026-12-14), so a client
  deployment could keep the whole answer path in Brazil;
- Claude Platform on AWS does not help here: its storage geography is `us` only, and
  `inference_geo` offers `us` or `global`, whatever AWS Region the workspace uses.

This account's policy allows only us-east-2 (PLAN section 1). The US cross-Region
profiles stay inside the US: AWS says traffic is encrypted between Regions and stays on
its network. They add Regions, not countries, so the transfer analysis above does not
change.

## 6. Retention and deletion

| Category | Period | Enforced by |
|---|---|---|
| Masked traces | 14 days | CloudWatch retention, set in Terraform ✅ |
| Email, consent record, quota, use history | 7 days after the last sign-in or question | DynamoDB TTL, moved by each use (access flow) |
| IP hash and sign-up counter | 24 h | DynamoDB TTL (access flow) |
| Keyed hash of the day and the IP, with the day's questions (open chat) | 2 days | DynamoDB TTL (counter table, `quota.VisitorQuota`) |
| After "Apagar meus dados": keyed hash of the mailbox and questions used (no address) | until the current 24-hour window ends | DynamoDB TTL (access flow; ADR-0022, implementation) |
| Session | 24 h | cookie `Max-Age` and DynamoDB TTL (access flow) |
| History (phase 1b) | 30 days | DynamoDB TTL |
| Magic-link token and code | 15 min, single use | application plus TTL (access flow) |
| Question and law text at Bedrock (DeepSeek V3.2, embeddings) | none: the request only | the account's Bedrock retention mode `none` in us-east-2 (set 2026-12-10; not yet in Terraform, section 12) |
| Question and law text at Anthropic (Claude Platform on AWS, not in use) | up to 30 days; up to 2 years if flagged; 0 only with a ZDR agreement | Anthropic's policy, not our configuration. Minimized by masking before the call (section 4) |
| Copies of sent sign-in emails in Gmail | seconds in Sent: the sending code deletes the copy over IMAP right after sending (ADR-0022). Then: archived, in Trash up to 30 days ("After 30 days: … The message is permanently deleted"), or deleted at once, depending on the account's IMAP setting for expunged messages, whose options are documented only in Google's developer reference and user reports (**to confirm** with a test on the account) | the chat Lambda (`mailer.py`); the account's IMAP setting (author) |
| Delete button and consent revocation | immediate | application (phase 1b) |
| Terraform state | contains no personal data | — |
| Backups | none for these tables | — |

DynamoDB TTL is not instantaneous: AWS deletes expired items in the background. The
application must also ignore expired items when it reads.

## 7. Data subject rights

| Right (art. 18) | How it is fulfilled | Response time |
|---|---|---|
| Confirmation and access | Access flow: the visitor writes to the contact channel; the author reads the one item for that address (questions used, sign-up and consent times). Phase 1b: the history sidebar. Logs hold no identifier tied to the email, so they cannot be searched by person | immediately (simplified) or 15 days, doubled for small-scale agents |
| Correction | Nothing to correct beyond the email: sign up again | same |
| Deletion, consent revocation | Since 2026-12-22 the open chat keeps no address; a record from the past flow is deleted on request through the contact channel (the page's button left with the sign-in), or expires within 7 days. The visitor hash cannot be found from a request without the IP and the day, and expires in 2 days. Past access flow: "Apagar meus dados" in the signed-in page removes the address's item and the session, and leaves only a keyed hash of the mailbox with the window's questions, until the 24-hour window ends, so that deleting does not reset the quota (the notice says so); or by the contact channel. Phase 1b adds the history. Logs expire in 14 days | immediately |
| Portability | Phase 1b: export the history as JSON | 15 days |
| Information on sharing | the privacy notice lists AWS, Cloudflare and Google (the sign-in email), and Anthropic if Claude Platform on AWS is used | — |
| Channel | the contact email in the page footer (in place since 2026-12-06). This is the channel required of small-scale agents (Res. 2/2022 art. 11). It moves to the dedicated portfolio address (ADR-0014) | — |

## 8. Security measures

| Measure | Where |
|---|---|
| Masking before logs | `projects/legal-chat/src/legal_chat/guardrails/pii.py`, called in `answer.py` |
| No raw input or stack trace in errors | `app.py` handler; tested in `tests/test_app.py` |
| Least privilege | the Lambda role writes only its own log group (`infra/legal-chat/main.tf`) |
| No long-lived keys | GitHub OIDC roles (`infra/bootstrap/github.tf`); Bedrock through the IAM role |
| Secret scanning | gitleaks in CI and in the pre-commit hook |
| State bucket | encrypted, public access blocked, TLS only (`infra/bootstrap/state.tf`) |
| Model-specific risks | input gate and citation check (`docs/guardrails/legal-chat.md`) |
| Bedrock retention | account retention mode `none` in us-east-2 (set 2026-12-10 with `aws bedrock put-account-data-retention`; read back with `get-account-data-retention`): "No request or response data is written to durable storage by AWS". Not in Terraform yet |
| Browser | CSP without inline script, `frame-ancestors 'none'`, rendering through `textContent` only |
| Cross-user leaks (phase 1b) | history is read by a query keyed by the session's identity, never by a model choice |
| Email account (access flow) | a Gmail account used only for the portfolio, 2-Step Verification on; the app password is an SSM SecureString readable only by the chat Lambda's role, typed by the author without echo; changing the account password revokes it (ADR-0014) |
| Claude Platform on AWS (ADR-0017) | no API key: the Lambda role signs requests (SigV4) and needs `aws-external-anthropic:CreateInference` on the workspace ARN plus `sts:GetWebIdentityToken` and `sts:TagGetWebIdentityToken`; a monthly spend limit in the Claude Console; the budget kill switch (`infra/bootstrap/budget.tf`) denies only Bedrock actions today and must also deny `aws-external-anthropic:CreateInference` |
| Sign-in secrets at rest | only hashes of the link token and the code in DynamoDB; the values exist only in the email |
| Email at rest (ADR-0022) | DynamoDB, encrypted at rest by AWS, 7-day TTL; read only by the chat Lambda's role (item by item), the panel's role and the author; never in logs |
| The author's panel (ADR-0023) | its own Lambda and role; sign-in by a code sent only to the author's address in SSM, the same reply for any other address, 10 codes a day; `__Host-admin` cookie, `HttpOnly`, `Secure`, `SameSite=Strict`, 12 h; only hashes of code and cookie stored |
| Sign-up abuse | sign-ups per IP hash per day (keyed hash, key in SSM), one resend per minute and a few per day per address, a global cap of emails a day well under Gmail's 500 (ADR-0022) |
| Session cookie | random, `HttpOnly`, `Secure`, `SameSite=Strict`, 24 h; the server keeps only its hash |
| Link scanners | the link opens a page with a button; the token is spent only on the POST (PLAN, section 1) |

## 9. Incident response

1. **Assess.**
   - Was personal data affected? Is the risk relevant (Res. 15/2024 art. 5)?
   - For this chat, the criteria that can apply:
     - **sensitive data**, health in free text;
     - **financial data**, debts and cards described in questions;
     - **authentication data**, magic-link tokens in phase 1b.
   - **Gmail account compromised** (access flow): the Sent folder should be empty, but
     Trash (up to 30 days) may hold visitors' addresses, depending on the IMAP setting.
     Revoke the app password, change the password (which also revokes it), check the
     account's activity, and assess as above.
   - **Access table read by someone else** (access flow): up to 7 days of visitors'
     addresses and use counts, no questions. Assess as above; the addresses are the
     data subjects to notify, if relevant.
   - **Sign-in tokens:** they live 15 minutes and are stored only as hashes; a leak of
     the table alone does not give a working link.
   - **Anthropic** (if Claude Platform on AWS is used) must tell us of a breach "without
     undue delay, but in any event within 48 hours" (DPA G.1); our clock starts when we
     know personal data was affected.
2. **Communicate,** if relevant.
   - To the ANPD and the data subjects: 3 business days from knowledge, **6 for a
     small-scale agent**. There is no doubling when physical or moral integrity is at risk.
   - The notice to data subjects follows the art. 9 items of Res. 15/2024.
3. **Register** every incident, communicated or not, for **5 years**.
4. **Runbook:** to write with the kit template `runbook.md` before phase 1b.

## 10. Transparency

- **Privacy notice (access flow),** covering the art. 9 items, short and bilingual, next
  to the sign-up form:
  - I purpose: send the sign-in link and code; count the 10 questions per email every
    24 hours; let the author see who tried the portfolio;
  - II form and duration: the address, when it signed in and how many questions it
    asked each day, until 7 days after the last use; the sign-in email itself is sent by Gmail and removed from the
    sending account;
  - III–IV controller and contact: the portfolio author, the contact email;
  - V sharing: AWS (US) stores and runs everything; Google (US) delivers the email;
  - VI responsibilities: each provider's terms (AWS DPA; Google as its own controller);
  - VII rights: access and deletion through "Apagar meus dados" and the contact email;
  - the separate, unticked checkbox for the transfer to Google outside Brazil
    (art. 33 VIII), and that the questions themselves go to AWS's models in the US.
- **Open chat (since 2026-12-22):** the form and its notice left with the sign-in. Next
  to the question box the page says that, to count each visitor's 10 written answers a
  day, a code computed from the IP, which cannot be turned back into the IP, is kept for
  up to 2 days (`web/index.html`, `privacyOpen`).
- **Contact channel,** published on the page.
- **AI disclosure** (also required by Cohere's Usage Policy for public-facing apps that
  interact with people: "disclose to the users that they are interacting with an AI
  system"):
  - the page already says the preview searches the law and shows sources;
  - with a model on, it says the answer is written by AI from the cited law, and where
    the question goes (`web/index.html`: AWS in the US with no retention for Bedrock;
    Anthropic for Claude);
  - every answer already carries the "general information, not legal advice" notice.
- **Anthropic's Usage Policy** (effective 2026-12-08), which binds Claude on Bedrock too:
  - advising "an individual on their legal rights, obligations, or liability, or on what
    to do in a specific legal matter" is a "High-risk AI Recommendation", which needs a
    qualified person's review before it reaches the person. A live chat cannot do that;
  - excluded: "explaining what a law says ... without applying it to the individual's
    circumstances". The chat must stay on that side: say what the CDC provides and cite
    it, not conclude what the visitor is entitled to in their case. The prompt, the
    golden set and the notice must hold that line (section 12);
  - consumer-facing chatbots "must disclose to users that they are interacting with AI
    rather than a human", at least at the start of each session or in the interface.

## 11. Open questions for the lawyer

1. **Small-scale status:** does the controller qualify as a natural person running a portfolio demo?
2. **Basis for history:** consent or art. 7 V? What does revocation imply?
3. **Transfer to the US:** is AWS's DPA enough, or are the ANPD standard clauses required
   (and how, with a provider that does not sign custom terms)? Would art. 33 VIII
   (specific consent) be acceptable for the demo?
4. **Health data in free text:** does it make the processing high risk?
5. **Privacy notice:** what text, and who is named as controller?
6. **AI framework:** PL 2338/2023 is not law (status checked 2026-12-06). What should be
   prepared now?
7. **Marketplace models:** the Cohere and Anthropic models on Bedrock are licensed under
   their providers' EULAs through AWS Marketplace, while AWS and Cohere's EULA say the
   providers never receive the data. AWS Service Terms § 50.12 calls these models
   "Third-Party Content" and does not mention the DPA, which § 1.14.1 applies whenever
   AWS Services process Customer Data. Does that keep AWS as the only operator, under
   its DPA, for this processing?
8. **Cohere's Usage Policy** lists "legal advice/decisions" among the domains of its
   "High Risk Activities", defined as "automated determinations about individuals" in
   domains that affect their rights. The chat only embeds the question to search the law
   and makes no determination about anyone. Does the lawyer agree it is outside that
   definition?

9. **Gmail for the sign-in email (ADR-0014):** a personal Gmail account has no processor
   terms, and Google's privacy policy names Google LLC as controller. Is Google then a
   separate controller of the visitor's address (shared use, art. 9 V), and is that
   acceptable for a portfolio demo? Is specific consent under art. 33 VIII, given on the
   sign-up form, a valid basis for the transfer, or must sending move to SES with a
   domain (AWS DPA) first?
10. **Copies in the Sent folder:** is about one day in Sent plus 30 days in Trash an
    acceptable retention for the sent sign-in emails, given the 30-day TTL of the
    sign-up data?
11. **Anthropic as operator (ADR-0017):** with Claude Platform on AWS, Anthropic is a
    processor under its DPA, which offers EU SCCs but not the ANPD clauses, under
    California law. Is that an acceptable art. 33 II guarantee, or is specific consent
    (art. 33 VIII) needed before a question reaches Anthropic?
12. **Retention at the model provider:** Anthropic keeps inputs and outputs up to 30 days,
    up to 2 years if flagged, and health conditions can arrive in free text. Bedrock with
    retention mode `none` keeps nothing. Is 30 days acceptable with masking before the
    call and the UI warning, or is a ZDR agreement a condition for that path?
13. **General information vs advice:** Anthropic's Usage Policy separates "explaining what
    a law says" from advising a person on their rights in a specific matter. Is the
    chat's framing (what the CDC says, with citations, and a notice) enough to stay on the
    information side, also for the OAB's rules on legal practice?
14. **The list of who tried (ADR-0022):** is legitimate interest, with the notice on the
    form and the balancing test in section 3, a valid basis for keeping the address 7
    days so the author can see who tried the portfolio, or is consent needed? And after
    "Apagar meus dados", may a keyed hash of the address with the questions used stay
    until the 24-hour window ends, so that deleting does not reset the quota (art. 16 and the
    opposition right of art. 18 § 2)?
15. **Consent for the Google transfer:** is a separate, unticked checkbox on the sign-up
    form (art. 33 VIII, "específico e em destaque") valid when the email cannot be sent
    without it, or does tying access to it make the consent not free?
16. **PL 2338/2023:** the latest status found (2026-12-16) is from December 2025: in a
    special committee of the Câmara. Not law. What should change if it passes?

## 12. Actions

- [x] UI line asking people not to type personal or health data (preview, 2026-12-06)
- [x] Contact channel on the page (preview, 2026-12-06): the author's email, kept in the
      SSM parameter `/portfolio/legal-chat/contact-email` (set by `infra/bootstrap` from
      its git-ignored `terraform.tfvars`) and rendered server-side
- [x] Bedrock "Data retention" and "Abuse detection" pages read (2026-12-10): retention
      is a per-Region mode; the default for most models is not stated; mode `none` stores
      nothing; only the Claude Fable 5 family and most OpenAI models require retention
- [x] Bedrock retention mode `none` in us-east-2 (2026-12-10); Cohere Embed v4 still
      answers under it
- [ ] Ask AWS which Region's retention mode applies to a call routed by a US profile to
      us-east-1 or us-west-2. The data-retention page says only that the setting "governs
      every request in the Region where you set it and does not propagate to other
      Regions"; the organization's SCP denies Bedrock calls, including this setting, in
      every Region but us-east-2, so it cannot be set there
- [ ] Manage the retention mode in Terraform when the AWS provider supports it, or check
      it in CI, so it cannot drift silently
- [x] Cohere EULA (Bedrock third-party models page, Cohere section, updated 2025-07-23),
      Cohere Usage Policy (2024-11-21) and AWS Service Terms § 50.12 read (2026-12-10):
      no Cohere access to inputs or outputs, no training, outputs are ours, AI disclosure
      required, governing law Ontario, liability cap US$ 500 for a customer paying little
- [x] Cloudflare DPA and Turnstile data (2026-12-16): processor for the service,
      controller for improving detection; DPA without ANPD clauses; Turnstile not used
      at first (ADR-0022)
- [ ] Lawyer review of this document (before phase 1b)
- [ ] Privacy notice, consent record, "delete all my data", history export (phase 1b)
- [ ] Incident runbook and register (before phase 1b)
- [ ] Read Res. 18/2024 and Res. 19/2024 in full (the DOU connection failed on 2026-12-06)
- [x] Google's processor terms, consumer privacy policy and Gmail help pages read
      (2026-12-12): no processor terms for personal accounts; SMTP sends are copied to
      Sent; Trash empties after 30 days
- [x] Before the access flow: the sending code deletes its copy from Sent over IMAP
      (2026-12-16, `mailer.py`: moved to Trash and expunged there; tested with a fake
      IMAP server)
- [ ] Before the access flow: the author sends one sign-in email to themself and checks
      that neither Sent nor Trash keeps it (the account's IMAP setting for expunged
      messages may still matter)
- [x] Before the access flow: the sign-up form names Google (Gmail, in the US) as the
      sender in the text of the unticked transfer checkbox (2026-12-16, `web/index.html`)
- [ ] Lawyer's answer to questions 9 and 10
- [x] Brazil section of Google's privacy policy read verbatim (2026-12-16): Google LLC
      is the controller; servers worldwide; no LGPD legal basis cited
- [x] Before the access flow: the short notice next to the form (section 10: purpose,
      what is kept and for how long, AWS and Google, "Apagar meus dados" and the
      contact), the transfer checkbox, "Apagar meus dados", `make who-tried`
      (2026-12-16); the notice's text is for the lawyer to review (question 5)
- [ ] Before the access flow: the author creates the hash key in SSM
      (`infra/legal-chat/access.tf`)
- [ ] Before the access flow: the author decides whether to open it before the lawyer
      answers questions 9, 14 and 15 (no lawyer is available yet)

- [x] Anthropic's Commercial Terms, DPA, retention article, data-residency and Claude
      Platform on AWS pages, and subprocessor list read (2026-12-14): Anthropic is the
      processor; 30-day retention; no training; no ANPD clauses; 48-hour breach notice
- [x] Before Claude Platform on AWS: mask the question with `pii.py` before the model call
      (2026-12-14, `answer.py`; tested)
- [x] Before Claude Platform on AWS: `inference_geo: "us"` on every request, with a test
      (2026-12-14, `generation/claude.py`, `tests/test_claude.py`)
- [ ] Before Claude Platform on AWS: the budget kill switch also denies
      `aws-external-anthropic:CreateInference` (written 2026-12-14 in
      `infra/bootstrap/budget.tf`; the author applies it), and a monthly spend limit is
      set in the Claude Console (author)
- [x] Before any Claude answer (either path): the system prompt explains what the law
      says without applying it to the visitor's case (`prompts/answer-v2.md`, now
      `answer-v5.md`); the AI disclosure in the page and in each written answer (2026-12-14)
- [x] Cases that ask "do I have the right to...?" check the answer stays general
      (2026-12-15, `evals/golden/answers-adversarial-v1.jsonl`, 8 rows); an answer in the
      second person now falls back to sources only (`answer.py`)
- [x] Before Claude Platform on AWS: the page names Anthropic as the model's operator, in
      the US, with up to 30 days of retention, when the model is on (2026-12-14,
      `web/index.html`, `data-mode`)
- [ ] Before Claude Platform on AWS: lawyer's answer to questions 11, 12 and 13
      (until the privacy notice of phase 1b exists); lawyer's answer to questions 11 and 12
- [x] DeepSeek V3.2 on Bedrock (2026-12-14): model card (in-Region in us-east-2, no
      cross-Region profile), data-retention and abuse-detection pages (not among the
      models that require retention), data-protection page (no provider access) read
- [x] The page names AWS, in the US, with no retention, when the Bedrock model is on
      (2026-12-14, `web/index.html`, `privacyBedrock`)
- [ ] Read verbatim the DeepSeek section of the Bedrock third-party model terms and the
      model's license (read only in a summary: "sold by AWS")
- [ ] Ask Anthropic whether a ZDR agreement is available to this organization (only if
      the lawyer makes it a condition)
- [ ] After 2026-12-29 (7 days after the chat opened): check that the access table holds
      only the panel's own sign-in items, so that no visitor's address is left

## Sources

All read on 2026-12-06; the list with URLs is in [lgpd-reference.md](lgpd-reference.md):

- LGPD, compiled text (Planalto)
- Resolutions CD/ANPD nº 15/2024 and nº 2/2022 (full text via normasbrasil; to confirm against the DOU)
- ANPD page on international transfer (Res. 19/2024 and the adequacy decision Res. 32/2026)
- AWS Brazil data privacy page; AWS Service Terms § 1.14.1
- Amazon Bedrock pages on data protection and cross-Region inference
- Amazon Bedrock pages on geographic cross-Region inference, data retention and abuse
  detection, and the Bedrock FAQ (read 2026-12-10)
- Cohere's terms for Bedrock (https://aws.amazon.com/legal/bedrock/third-party-models/),
  Cohere's Usage Policy (https://docs.cohere.com/docs/usage-policy) and AWS Service Terms
  § 1.14.1 and § 50 (read 2026-12-10)
- PL 2338/2023 (Câmara)
- Google, read 2026-12-12: Cloud Data Processing Addendum
  (https://cloud.google.com/terms/data-processing-addendum, last modified 2025-10-23);
  Privacy Policy (https://policies.google.com/privacy, effective 2026-12-10, partly read
  in a summary); Gmail IMAP settings (https://support.google.com/mail/answer/78892);
  "Delete messages in Gmail" (https://support.google.com/mail/answer/7401); "Gmail
  sending limits" (https://support.google.com/mail/answer/22839); "Sign in with app
  passwords" (https://support.google.com/accounts/answer/185833)
- Anthropic, read 2026-12-14: Commercial Terms (effective 2025-06-17), Data Processing
  Addendum (effective 2025-02-24), the privacy center article on API data retention
  (2026-07-01), the API data-retention and data-residency pages, the Claude Platform on
  AWS page, the subprocessor list and the Usage Policy (effective 2026-12-08); URLs in
  `reference.md`
- Read 2026-12-16: Google Privacy Policy in Portuguese (https://policies.google.com/privacy?hl=pt-BR,
  effective 2026-12-10), sections "Requisitos do Brasil" and "Transferências de dados";
  Gmail help pages on IMAP settings (https://support.google.com/mail/answer/78892) and
  deleting messages (https://support.google.com/mail/answer/7401); Gmail API
  `ImapSettings` reference (expunge behavior); Cloudflare Turnstile Privacy Addendum
  (https://www.cloudflare.com/turnstile-privacy-policy/), Turnstile overview and plans
  (https://developers.cloudflare.com/turnstile/), Cloudflare Customer DPA version 6.4
  (https://www.cloudflare.com/cloudflare-customer-dpa/, read in part verbatim); PL
  2338/2023 status (Senado and Câmara pages; latest news found from 2025-12)
