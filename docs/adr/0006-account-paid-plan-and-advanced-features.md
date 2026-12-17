# ADR-0006: Account: Paid plan and advanced features for Bedrock; a budget kill switch replaces the spend limit

- **Status:** accepted
- **Date:** 2026-12-09
- **Deciders:** portfolio author
- **Revises:** the rule in `PLAN.md` section 1 "do not use Activate advanced features"

## Context

The account was created with "Sign up for AWS (new)":

- It is a project account, a member of an organization that the sign-up created with
  three accounts:
  - a management account, which pays the bills and holds the credits;
  - an Identity Center admin account;
  - the project account, where the portfolio runs.
- It started on the Free plan with US$ 140 of credits.
- The design in `PLAN.md` section 3 reaches the models through Bedrock, with the Lambda's
  IAM role and no API key stored.

From 2026-12-04, every Bedrock call failed with "Operation not allowed". On 2026-12-08 and
2026-12-09 we found three gates, one behind the other:

1. **Free plan.** The Bedrock console said "Upgrade to paid plan to access this service".
2. **Advanced features.** After the upgrade, the console said "Activate advanced features
   to access this service". In us-east-2, Claude Haiku 5.5 and Sonnet 5.5 are offered
   only through cross-Region inference profiles. The new sign-up documentation says
   "Multi-Region or cross-Region features are not supported".
3. **Bedrock quotas set to 0 by AWS**, below the defaults. Service Quotas cannot change
   them: it accepts only values above the default.
   - Titan Embeddings v2 requests per minute: 0, default 6,000.
   - Claude Haiku 5.5 and Sonnet 5.5 cross-Region tokens per minute: 0, defaults 10M
     and 6M.

   Only AWS Support can restore them. Titan was restored on 2026-12-09; the Claude
   quotas are still pending in case 179650908000478.

Separately, Anthropic models need the first-time-use form. It was submitted on
2026-12-09.

## Options

1. **A. Stay on the Free plan and simple mode, call Claude through the Anthropic API.**
   - Keeps the spend limit (a hard stop).
   - Adds a stored API key, a second provider receiving data (`/lgpd-review` again) and
     a second bill.
   - Embeddings: a local model in the Lambda.
2. **B. Paid plan and advanced features, Bedrock as designed.**
3. **C. Fake model only**, decide later.

## Criteria and analysis

| Criterion | A. Anthropic API | B. Bedrock (chosen) | C. Fake only |
|---|---|---|---|
| Matches the design: IAM role, no stored key, one provider | no | yes | n/a |
| Signal for recruiters and clients (AWS roles, data stays with one provider) | medium | high | low |
| LGPD work | new provider: review again | the existing review still applies | none |
| Hard spend stop | yes (spend limit + prepaid credits) | no: replaced by a budget action (below) | n/a |
| Credits | kept; can earn up to US$ 60 more | kept (FAQ: "credits you have already earned will automatically apply to future AWS bills"); no more can be earned | kept |
| Reversible | yes | **no** | yes |

The upgrade to the Paid plan was needed in any case: the Free plan ends 6 months after
sign-up, and the account is closed if it is not upgraded within 90 days.

## Decision

**B.** Done by the author on 2026-12-08:

- upgraded to the Paid plan;
- activated advanced features.

The credits were checked in the management account after activation: US$ 140, intact.

To replace the spend limit that activation removes (`infra/bootstrap/budget.tf`, applied
2026-12-09):

- **Kill switch.** When actual spend passes 100% of the US$ 20 monthly budget (credits
  excluded), AWS Budgets attaches `portfolio-bedrock-kill-switch` to the app roles. The
  policy denies `bedrock:InvokeModel*`, `bedrock:Converse*` and `bedrock:ApplyGuardrail`.
  - The budgets role may attach only that policy, only to the listed roles.
  - The pages stay up and answer with their fallback.
  - The action is not reversed automatically: after checking what happened, reverse it in
    the Budgets console.
- **Email alerts** at 50%, 80% and 100% of actual spend and at 100% of forecast.
- **Cost anomaly detection:** a daily email when a service is at least US$ 5 above its
  usual pattern.
- **Inside the apps**, model spend is bounded by design: daily quota, step budget, low
  reserved concurrency.

## Consequences

- Positive:
  - Bedrock works as designed: Titan already works; Claude does once the quotas are
    restored;
  - all services and Regions are available;
  - no API key to store or rotate.
- Negative:
  - no hard spend stop at the account level; the kill switch covers only Bedrock, the
    cost that grows with traffic;
  - activation cannot be reversed;
  - no more credits can be earned;
  - the root user of the management account now exists and must be protected with MFA.
- Follow-ups:
  - get the Claude quotas restored (support case);
  - add the ops agent's role to `kill_switch_roles` when its stack exists;
  - Titan vs BGE-M3 eval for the legal chat, now possible;
  - re-check the us-east-1 organization rules (they may have changed with activation)
    before relying on them for CloudFront and ACM.
