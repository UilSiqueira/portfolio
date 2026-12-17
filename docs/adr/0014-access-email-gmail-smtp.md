# ADR-0014: the demo access emails go out through a dedicated Gmail account, not SES

- **Status:** accepted (2026-12-12); revisit when the portfolio gets its own domain
- **Date:** 2026-12-12
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Google support, read 2026-12-12:
    - "Gmail sending limits" (https://support.google.com/mail/answer/22839): the limit
      error appears above "500 emails sent in a day", and sending works again "within 1
      to 24 hours". The page says nothing specific about SMTP.
    - "Sign in with app passwords" (https://support.google.com/accounts/answer/185833):
      "App passwords can only be used with accounts that have 2-Step Verification turned
      on"; Google calls them "not recommended"; an app password "gives a less secure app
      or device permission to access your Google Account" and is revoked when the account
      password changes. The page does not say they are being withdrawn.
  - The author's own store project sends its transactional email through
    `smtp.gmail.com:587` with an app password kept as an SSM SecureString, and it works in
    production (pattern reused, not code).

## Context

The demo access flow (PLAN.md, section 1, "Demo access") emails a sign-in link and a
6-digit code. The plan named Amazon SES, which sends only from a verified identity. SES
from an `@gmail.com` address fails DMARC at the receiving end, because Amazon's servers are
not allowed to send as gmail.com. So SES needs our own domain, about US$ 10–15 a year
plus DNS, and leaving the SES sandbox. The author does not want to pay for a domain yet.
The flow is also what unlocks the per-email question quota of the legal chat (threat
model T9) and the live mode of the Kafka and Redis demos.

## Options

1. **Amazon SES with our own domain** (the original plan).
2. **A dedicated Gmail account over SMTP** (`smtp.gmail.com`, port 587 with STARTTLS,
   app password).
3. **Amazon Cognito's default email** (a user pool sending its own codes, no domain).
4. **A third-party email API with a free tier** (one more provider and one more secret).

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Cost now | high | US$ per month, domain included |
| Reaches the inbox | high | passes SPF, DKIM and DMARC for the sender's domain |
| Volume | medium | sign-ins a day before the sender is blocked |
| Fits the flow as designed | medium | our own link and code, link scanners handled (PLAN, section 1) |
| Providers receiving personal data | medium | new parties that see the visitor's email address |

## Analysis

| | SES + domain | Gmail SMTP | Cognito default | Email API |
|---|---|---|---|---|
| Cost now | ~US$ 1 a month (domain, DNS) | US$ 0 | US$ 0 | US$ 0 within the free tier |
| Inbox | yes, with DKIM on our domain | yes: Google sends as gmail.com and signs it | yes, from Amazon's domain | yes, with a domain; without one, usually not |
| Volume | high, once out of the sandbox | ~500 a day | low daily cap (not verified here) | free-tier cap |
| Fits the flow | yes | yes | no: Cognito owns the codes and the message flow | yes |
| New provider | none (AWS) | Google | none (AWS) | the API vendor |

- **Gmail SMTP** keeps the flow exactly as designed at zero cost. 500 a day is far above
  what a portfolio receives. Its costs are a new provider (Google sees each visitor's
  address) and a secret that opens the whole mailbox.
- **SES** is the production answer and stays the target once there is a domain.
- **Cognito** would replace our link-and-code design (and the scanner-safe POST) with its
  own flow; the flow is small enough to own, and owning it is part of what the
  portfolio shows.
- **An email API** adds a vendor and a key for no gain over Gmail at this volume, and
  still wants a domain for good delivery.

## Decision

Option 2: a Gmail account used only for the portfolio sends the access emails over
`smtp.gmail.com:587` with STARTTLS and an app password.

- The account holds nothing else, so the app password opens nothing else. 2-Step
  Verification on; recovery to the author's personal address.
- The app password is an SSM SecureString (standard parameter, default KMS key), typed
  by the author without echo; only the chat Lambda's role may read it (the
  boundary's AccessSecrets statement). It is never in
  the repo, the CI configuration or logs.
- The same address is the public contact: the LGPD channel on the chat page and the
  Budget alerts (`infra/bootstrap` variables `legal_chat_contact_email` and
  `alert_email`), so the author's personal address leaves the page.
- Sending goes through one small interface, so SES replaces it with a configuration
  change when the domain exists.
- A daily cap on sign-in emails, below Gmail's limit, is enforced before sending
  (abuse: PLAN section 1, "cap sign-ups per IP, global cap").

## Consequences

- Cost stays US$ 0. The domain is no longer needed for email; it may still be needed for
  HTTPS on the on-demand machine (a separate decision: CloudFront's default domain is an
  option).
- Google receives the visitor's email address, and **not as our operator**: no processor
  terms exist for a personal account, and Google's privacy policy names Google LLC as
  controller. The data-protection review (updated 2026-12-12) lists this as the widest
  gap and asks the lawyer whether specific consent at sign-up is enough for a demo, or
  whether sending must move to SES with a domain first.
- Gmail copies every message sent over SMTP to the Sent folder. A scheduled job in the
  Google account removes sent sign-in emails older than one day (Trash then empties
  after 30 days); the flow does not start before it exists.
- Only hashes of the link token and code are stored; the values exist only in the email.
- If Google withdraws app passwords for personal accounts, the fallback is OAuth 2.0 for
  SMTP (more setup, no new provider) or SES with a domain.
- Messages come from an `@gmail.com` address. That is less polished than our own domain
  and is what a later domain fixes.
