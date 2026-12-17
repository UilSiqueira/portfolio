# ADR-0016: the landing page and the replays are static files on S3 behind CloudFront's default domain

- **Status:** accepted (2026-12-14); revisit when the portfolio gets its own domain, or if
  traffic or abuse shows up on the bill
- **Date:** 2026-12-14
- **Deciders:** portfolio author
- **Basis:**
  - Tradeoff Analysis Framework (`.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`).
  - ADR-0001 (cost), ADR-0015 (public demos are replays).
  - AWS pages read 2026-12-14:
    - CloudFront pay-as-you-go pricing (https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/):
      "Included in Always Free Tier": "1 TB of data transfer out to the internet per month",
      "10,000,000 HTTP or HTTPS Requests per month", "2,000,000 CloudFront Function
      invocations per month".
    - CloudFront flat-rate plans (https://aws.amazon.com/cloudfront/pricing/ and the
      Developer Guide page "flat-rate-pricing-plan"): a $0/month Free plan with 1M
      requests and 100 GB, "no overage charges"; per the guide, a plan needs an AWS WAF
      web ACL on the distribution, and custom response header rules start at the Business
      plan. The guide names the console, the CLI and an API, not Terraform.
    - AWS WAF pricing (https://aws.amazon.com/waf/pricing/): "$5.00 per month" per web ACL
      and "$1.00 per month" per rule, until a change on 2027-02-01 to about $7.30 a month
      per protected resource.

## Context

After ADR-0015 the public site is static: a landing page (`site/`) and the two replay
pages with their recordings. The chat stays on its Lambda function URL. The site needs
HTTPS, clean addresses (`/demos/kafka/`, `/ai`), security headers, a deploy from CI with
no keys, and a cost near zero. There is no domain yet. The repository is private until
the end, so hosting that needs a public repository is out for now.

## Options

1. **S3 (private) + CloudFront pay-as-you-go, default `*.cloudfront.net` domain**, managed
   by Terraform like the other stacks.
2. **S3 static website hosting** (a public bucket).
3. **CloudFront's flat-rate Free plan** on the same distribution.
4. **GitHub Pages.**
5. **AWS Amplify Hosting.**
6. **Serve the pages from the chat's Lambda.**

## Criteria

| Criterion | Weight | Measured by |
|---|---|---|
| Cost | high | US$ a month at portfolio traffic, and the worst case |
| Security | high | HTTPS, private origin, headers (CSP, HSTS) |
| Fits the pipeline | high | Terraform, OIDC deploy, no new provider |
| Works now | medium | no domain, private repository |

## Analysis

| | S3 + CloudFront | S3 website | Flat-rate Free | GitHub Pages | Amplify | Chat Lambda |
|---|---|---|---|---|---|---|
| Cost | US$ 0 in the always-free tier; billed above it | cents, but no HTTPS | US$ 0, capped | US$ 0 | free tier, then build minutes and traffic | Lambda per page view |
| Security | private bucket (OAC), CSP and HSTS headers | public bucket, HTTP only | WAF included; no custom headers, so no CSP | HTTPS; no custom headers | HTTPS, headers | shares the chat's 3 concurrent runs |
| Pipeline | Terraform, same deploy role | Terraform | console or CLI, not Terraform | outside AWS | another service | already there |
| Works now | yes | yes | yes | needs a public repo or a paid plan | yes | yes |

- **Option 1** costs nothing at this traffic and keeps the bucket private, with every
  header we want. Its risk is the open end: past the free tier, requests and data are
  billed, so a flood costs money. The Budget alerts (`infra/bootstrap/budget.tf`) are the
  guard.
- **Option 3** closes that open end, which is its real advantage. It loses the CSP and
  needs a WAF web ACL, and it is set outside Terraform. Kept as the answer if the bill
  ever shows abuse.
- **Option 6** would let a burst of page views take the chat's few concurrent runs.

## Decision

Option 1 (`infra/site`).

- A private bucket readable only by the distribution (origin access control, SigV4), SSE-S3,
  public access blocked, HTTPS required by policy.
- CloudFront with the default domain, price class 100 (North America and Europe edges),
  HTTP/2 and HTTP/3, compression, the managed CachingOptimized policy honoring a 5-minute
  `max-age` on every file (the files have no hash in their names).
- A CloudFront Function for clean addresses: folder indexes, `/demos/kafka` → `/demos/kafka/`,
  and `/ai` and `/systems` serve the landing page. It is tested in `site/tests`.
- A response headers policy: CSP allowing only the site's own scripts, styles and JSON,
  HSTS, `nosniff`, `DENY` framing, a strict referrer policy, a restrictive
  Permissions-Policy.
- The deploy writes `config.json` with the chat's address and the public contact, both
  marked sensitive so the plan in the CI logs does not show them.
- The CI deploy role gets the S3 and CloudFront permissions in `infra/bootstrap/site.tf`,
  applied by a person.

## Consequences

- Not done, on purpose, each noted in the code where Trivy flags it:
  - **AWS WAF** (US$ 5 a month and up, most of the budget);
  - **TLS 1.2 minimum**: the default certificate cannot set it; it comes with a domain;
  - **access logs** (a second bucket).
- The address is a random `*.cloudfront.net` name until there is a domain. A domain later
  needs an ACM certificate in us-east-1, which the organization's policies allow
  (PLAN.md, section 1).
- Publishing the landing makes the chat's address public (`config.json`). Its controls
  were built for this: reserved concurrency of 3, the Cohere quota, the daily model-call
  ceiling (0 until Claude is on), the Budget alerts and the Bedrock kill switch.
- A deploy shows within about 5 minutes; no cache invalidation is needed.
- Abuse of the site itself (a request flood past the free tier) is seen on the bill: the
  Budget alerts and cost anomaly detection (`infra/bootstrap/budget.tf`). An alarm on
  CloudFront's request count is not possible: its metrics live only in us-east-1, where
  the organization denies `cloudwatch:PutMetricAlarm` and SNS (policy simulator,
  2026-12-14). The answer is a one-step stop, `infra/site/emergency-stop.sh`, which
  disables the distribution; `enabled = false` keeps it off across deploys. WAF comes back
  into question with a custom domain, the access-flow endpoints or a client's production.
- The contact address is not in the HTML: `config.json` carries it and the page shows it
  only after a click on "Mostrar e-mail" / "Show email", which keeps most harvesters away.
