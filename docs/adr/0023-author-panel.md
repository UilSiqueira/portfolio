# ADR-0023: the author's panel is a page with its own Lambda and a code sent to one address

- **Status:** accepted (2026-12-16)
- **Date:** 2026-12-16
- **Deciders:** portfolio author
- **Basis:**
  - ADR-0022 (the access flow, and `make who-tried` as the first way to read it).
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Data-protection review, `docs/governance/data-protection-legal-chat.md`.

## Context

The author wants to follow who used the chat and how the site is visited from a page with
a login, not from a terminal. The list holds visitors' addresses (ADR-0022), so where it
is shown, and who can sign in there, decides who else could read it.

## Options

1. **The terminal only** (`make who-tried`, the DynamoDB console): behind the author's
   AWS sign-in; no new surface. Declined by the author: not practical.
2. **A route in the chat's Lambda:** one URL, but the public chat's role would need to
   list the table, and a bug in the chat would reach the list.
3. **A Lambda of its own, its own URL and role**, with a sign-in by code sent to the
   author's address only.
4. **Cognito** with a user pool for one user: a managed sign-in, more parts to explain
   and to deploy than the code flow the chat already has.

## Decision

Option 3.

- `portfolio-legal-chat-admin`: the same package, handler `legal_chat.admin.handler`, a
  function URL with no AWS auth; the app's sign-in guards it.
- **Sign-in:** a 6-digit code (10 minutes, 5 tries) sent only to the address in SSM
  (`/portfolio/access/admin-email`); any other address gets the same reply and no email,
  so the form does not tell whose panel it is. At most 10 codes a day. Session: a
  `__Host-admin` cookie, `HttpOnly`, `Secure`, `SameSite=Strict`, 12 hours; the table
  keeps only hashes of the code and the cookie.
- **Shows:** the chat's records (address, sign-up, sign-ins, questions in all and per
  day, deletion date) and the site's CloudFront requests a day for 14 days. Popular pages
  and referrers stay in the CloudFront console ("Reports and analytics"), which has no
  API for them.
- **Permissions:** only the panel's role has `dynamodb:Scan` on the access table and the
  CloudWatch read actions; the chat's role keeps item-by-item access. The shared
  boundary allows both (AdminListAccess, ReadSiteMetrics).
- Its URL is not published: it is read with `aws lambda get-function-url-config`.

## Consequences

- One more place shows the addresses: a page behind the author's email. If the author's
  mailbox is compromised, the panel is too; the same holds for the AWS console today.
- The panel's URL is unlisted, not secret: anyone who finds it sees only the sign-in form,
  and codes go only to the author.
- Cost: a few requests a day, US$ 0.00; GetMetricData is billed per metric read, a few
  cents a month at most when the page is opened often.

## Update 2026-12-22: numbers, not people

With both pages open (ADR-0022's last update, ADR-0025) nobody signs in, so the panel
cannot say who visited. It shows counters per UTC day instead, for the last 14 days:

- **Site:** CloudFront's requests, as before.
- **Chat:** visitors (a visitor's first question of the day), questions, written answers,
  sources only, refusals, answers past a limit; in its counter table, `stats#<day>`, kept
  90 days (`stats.py`), next to the daily cap's model calls.
- **Agent:** visitors, conversations, messages, recordings watched, the backend's
  decisions, the cases and personas chosen, the referring site, the model's spend; in its
  own table (`STATS#<day>`, `SPEND#<day>`, `ops_agent/web/limits.py`).

No question, IP, hash or person is in them. The panel's role reads both by key only
(`AdminReadCounters` in the boundary). The list of the chat's sign-ups stays, folded, until
its records expire.

