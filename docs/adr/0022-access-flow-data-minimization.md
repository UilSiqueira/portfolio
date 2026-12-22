# ADR-0022: the access flow keeps the email 7 days, in DynamoDB, and nowhere else

- **Status:** accepted (2026-12-16); the chat's sign-in replaced on 2026-12-22 (see the last update)
- **Date:** 2026-12-16
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - Data-protection review, `docs/governance/data-protection-legal-chat.md` (update of
    2026-12-16), and the facts in [lgpd-reference.md](../governance/lgpd-reference.md).
  - Cloudflare Turnstile Privacy Addendum and Customer DPA version 6.4, read 2026-12-16:
    Cloudflare is "a data processor of Signals that we process to provide the Turnstile
    service" and "a data controller of Signals that we process to improve Turnstile's
    bot detection capabilities"; the DPA's transfer section names EU SCCs, the UK
    Addendum, the Swiss FADP, the EU-US DPF and the Global CBPR, not the ANPD clauses.
  - Gmail help, read 2026-12-16: "Sent messages are automatically copied to the
    Gmail/Sent folder if your email client uses SMTP" (answer 78892).

## Context

The legal chat is public with one global cap (100 model calls a day). One visitor can use
it all and close the chat for the day. The author chose a per-person quota through the
email access flow already designed (PLAN, section 1; ADR-0014: a magic link and a
6-digit code sent from a Gmail account). The author also wants to know who tried the
chat, to tell a recruiter from a curious visitor, for about a week. Four choices change
what personal data the system holds: where the address is kept and for how long,
whether Turnstile guards the form, what happens to the copy Gmail keeps of each sent
email, and how the author reads the list.

## Options

1. **The address in DynamoDB** (us-east-2, the same account as the quota counter), with a
   TTL, read by the author with a command.
2. **A keyed hash of the address in DynamoDB** (HMAC, key in SSM): counts questions, but
   the author cannot see who tried. Proposed first and declined by the author.
3. **The address only in Gmail's Sent folder**, deleted by hand after a week: no code,
   but it shows only who asked for a code, depends on the author remembering, and keeps
   visitors' addresses at Google, which has no processor terms for a personal account.
4. **No email at all, a keyed hash of the IP:** declined; offices share an IP, and an IP
   changes easily.

For the form: **Turnstile** (Cloudflare, a free account the author would create) **or
caps only** (per IP hash, per address, a global daily cap of emails).

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| The author knows who tried | high | address, sign-up time, questions used |
| Personal data held | high | what is kept, where, for how long |
| Tells people apart | high | can one person take everyone's quota? |
| Deleted without a person remembering | medium | TTL vs a manual step |
| New providers | medium | parties receiving visitors' data without ANPD clauses |

## Analysis

| | Address in DynamoDB | Keyed hash | Gmail Sent only |
|---|---|---|---|
| Who tried, and how much | yes: address, time, questions | no | who asked for a code only |
| Where | AWS, under its DPA, like everything else | AWS | Google, no processor terms |
| Deleted | TTL, 7 days | TTL | by hand |
| Effort | a table and a command | a table and a key | none |

- The address in DynamoDB answers the author's question with the provider that already
  holds everything else, and deletes itself. It is plain personal data: the table is
  private to the account, and the notice on the form says the author sees it.
- Turnstile adds a provider that is also a controller for its own purposes, under a DPA
  without the ANPD clauses. Gmail's 500-a-day limit and our caps already bound the damage
  a bot can do: a few hundred emails, no model calls without a signed-in session.
- Deleting the sent copy over IMAP right after sending keeps the addresses out of Google
  beyond delivery, so DynamoDB is the only list.

## Decision

- **The address is stored in DynamoDB, 7 days** (TTL), with the sign-up time, the
  consent time and notice version, the questions used and the last question's time. It
  is never logged (`pii.mask`).
- **The author reads it with `make who-tried`** (a read-only scan of the table, printed
  in the terminal) or in the DynamoDB console.
- **Quota:** 10 questions per address, for those 7 days. Session: a random cookie, 24 h,
  only its hash on the server.
- **No Turnstile at first.** Caps instead: sign-ups per IP hash per day (keyed hash,
  24-hour TTL), one resend a minute and a few a day per address, and a global cap of
  emails a day well under Gmail's 500. Turnstile is added if the caps are hit by abuse;
  the review's section 5 then applies.
- **The sending code deletes its own copy from Sent** over IMAP. What Gmail does with a
  deleted message depends on the account's IMAP setting for expunged messages; the author
  sets it and tests it before the flow opens.
- **Notice and consent:** the form says the author sees the address and when it was used,
  for 7 days; a separate, unticked checkbox covers the transfer of the address to Google
  outside Brazil (art. 33 VIII). "Apagar meus dados" deletes the record at once.
- **No later contact** from these addresses: that would need a separate opt-in.

## Consequences

- A leak of the table exposes up to a week of visitors' addresses and their use counts,
  no questions. The table is reachable only by the chat Lambda's role, item by item (no
  scan, so it cannot list the addresses), and by the author.
- After 7 days a visitor can sign up again and get 10 more questions. (Changed the same
  day: 10 questions every 24 hours; see the update below.)
- Abuse of the sign-up form is bounded by caps, not prevented; a burst can use the day's
  email cap and block sign-ups until the next day.
- **Open:** the lawyer's answers to questions 9, 14 and 15 of the review. The author
  decides whether the flow opens before them (no lawyer is available yet).

## Implementation (2026-12-16)

- `projects/legal-chat/src/legal_chat/access.py`: the table's items and the caps (5
  sign-ups per IP hash a day, 5 emails per address a day, one a minute, 150 emails a day
  in all), the quota taken before the first model call of a question and given back if
  the daily cap refuses. One mailbox, one quota: `+tags` are dropped and Gmail's dots
  ignored.
- `mailer.py`: the email holds only our text, the code and the link, never what the
  visitor typed; the sent copy is moved to Trash and expunged there.
- "Apagar meus dados" deletes the record and leaves, until the record would have
  expired, `used#<HMAC of the mailbox>` with the questions used and nothing else. A new
  sign-up with the same mailbox finds it and starts with that count, so deleting does not
  give 10 new questions; IP caps alone are easy to get around (another network, a
  phone). Without the key (SSM) the hash cannot be matched to an address by guessing; it
  is still pseudonymized personal data for the author, who holds the key (LGPD art. 12
  § 3), kept for abuse prevention under legitimate interest, until the window ends
  (at most 24 hours; see the update below). Question for the lawyer, added to question
  14.
- Off until `access_flow = true` in `infra/legal-chat`, after the author's steps in PLAN.

## Update 2026-12-16: 10 questions every 24 hours, with a history

The author changed the quota: a visitor gets **10 questions in a window of 24 hours** from
the sign-in that opens it; the session ends with the window, and a new code opens a new
window with 10 more. The author follows that history:

- The record keeps the first sign-up, the first and last sign-in, the number of sign-ins,
  the questions in all and per day (a map `days`), and the current window's start and
  questions. `make who-tried` prints them.
- **Retention: 7 days after the last sign-in or question** (each one moves the TTL), not
  7 days after sign-up, so a visitor who comes back stays in the history. A visitor who
  keeps using the chat stays as long as they use it; 7 days without use, the record goes.
- "Apagar meus dados" deletes the record and its history; the `used#` marker keeps the
  window's start and questions until the window ends (at most 24 hours).
- The notice and the email say "10 perguntas a cada 24 horas" and "até 7 dias depois do
  último uso".

## Update 2026-12-22: the chat opens; 10 questions per visitor and day, without sign-in

The author dropped the email sign-in from the chat, as on the agent's page (ADR-0025).
The sign-in was the main reason a visitor left before the first answer: a code to wait
for, and in the first test the email went to spam. The author also no longer needs to
know who tried; the panel shows numbers, not people.

- **The quota:** 10 questions a day from the model per visitor, before the global daily
  cap (`quota.VisitorQuota`). The visitor is an HMAC of the day and the IP under the
  existing key (`/portfolio/access/hash-key`); the IP is not stored, and the id changes
  each day. One item per visitor and day in the counter table, TTL 2 days. A question the
  daily cap refuses is given back. Fails closed.
- **What option 4 said still holds:** an office behind one IP shares 10 questions, and a
  new network gets 10 more. The author accepts both: the daily cap bounds the cost, and
  past either limit the chat still answers with the sources.
- **Personal data:** the chat no longer receives addresses, and no email goes out for it,
  so Google stops receiving visitors' addresses. The records already kept expire with
  their TTL (7 days after the last use); a request to delete one sooner goes to the
  contact in the footer, since the page's "Apagar meus dados" left with the sign-in.
- **The table stays** for the author's panel (ADR-0023), which still signs in by a code
  sent to the author's address only (`infra/legal-chat`, `access_flow`); the chat's
  sign-in is `email_sign_in`, now false.
- The page says, next to the question box, that a code computed from the IP is kept for
  up to 2 days to count the answers.
- Data-protection review: `docs/governance/data-protection-legal-chat.md`, update of
  2026-12-22.
