# ADR-0004: Pipeline IAM: the deploy role manages the Lambda role, within a permissions boundary

- **Status:** accepted
- **Date:** 2026-12-06
- **Deciders:** portfolio author
- **Basis:** Tradeoff Analysis Framework, `.ai-kit/knowledge/ai-system-design-guide/00-interview-prep/02-answer-frameworks.md`

## Context

The legal-chat preview (`infra/legal-chat`) was applied from a laptop. It now deploys from
GitHub Actions on every push to `main`, as `portfolio-gha-deploy`:

- the role is assumed through OIDC and is trusted only by `main`;
- it has no access keys.

The stack contains an IAM role, the Lambda's own. A pipeline that can write IAM policies
can escalate:

1. give the Lambda's role `*:*`;
2. update the function code;
3. invoke the function.

Anyone who can push to `main`, or who compromises a workflow dependency, would then hold
the account.

## Step 1: Options

1. **A. Broad IAM for the pipeline:** `iam:*` on `portfolio-legal-chat*`. Simple, but the
   escalation above is open.
2. **B. Lambda role in bootstrap:** a person creates the role. The pipeline gets only
   `iam:PassRole` on it and manages the function, the log group and the URL. This needs a
   state move (`removed` and `import`) and splits the stack: every new Lambda permission
   becomes a bootstrap change.
3. **C. Permissions boundary:** the pipeline keeps managing the role, but only while the
   role carries `portfolio-legal-chat-boundary`, a policy that bootstrap owns:
   - `iam:CreateRole`, `iam:PutRolePolicy`, `iam:DeleteRolePolicy` and
     `iam:PutRolePermissionsBoundary` are allowed only with the condition
     `iam:PermissionsBoundary` set to that policy;
   - `iam:DeleteRolePermissionsBoundary` and `iam:AttachRolePolicy` are denied explicitly;
   - `iam:PassRole` is allowed only to `lambda.amazonaws.com`.

## Step 2: Criteria

| Criterion | Weight | How it is measured |
|---|---|---|
| Escalation resistance | 40% | can a compromised pipeline get more than the Lambda needs? |
| Stack cohesion | 25% | does the role stay with the function it serves? |
| Operational effort | 20% | person-run steps per new Lambda permission |
| Portfolio value | 15% | does it show a standard AWS pattern? |

## Step 3: Analysis

| Criterion | A. Broad IAM | B. Role in bootstrap | C. Boundary |
|---|---|---|---|
| Escalation | ❌ open | ✅ closed | ✅ closed: the effective permissions are the intersection with the boundary |
| Cohesion | ✅ | ❌ split | ✅ |
| Effort per new permission | none | bootstrap apply | bootstrap apply, to widen the boundary |
| Portfolio value | low | medium | high: the AWS-documented delegation pattern |

Evidence: the deploy role was checked with `aws iam simulate-principal-policy` on
2026-12-06, with `aws:RequestedRegion=us-east-2` in the context. The simulator includes the
organization's policies.

- **Allowed:** what the AWS provider v6.73.0 calls for this stack. The calls were read from
  the provider's source.
- **Denied:**
  - a policy write without the boundary, or with `AdministratorAccess` as the boundary;
  - removing the boundary;
  - passing the role to EC2;
  - editing the boundary policy;
  - any other function;
  - the bootstrap state.

## Step 4: Decision

**Option C.**

- The ceiling is set by a person in bootstrap: today, the Lambda's own logs.
- Bedrock will be added to the boundary when the account has access.
- The rest stays in the stack.

**Review triggers:**

- a second stack needs IAM: reuse the pattern with its own boundary, or generalize it by
  path;
- the boundary keeps changing with each feature: reconsider B.

## Consequences

- **Positive:**
  - a push to `main` deploys;
  - no person-run step for code or configuration changes;
  - the pipeline cannot lift the Lambda above the boundary.
- **Negative:**
  - a new Lambda permission needs two changes: the boundary (bootstrap, by hand) and the
    role policy (the stack).
  - `logs:DescribeLogGroups` must be granted on `*`: it has no resource-level permissions.
    It lists metadata, not log events.
- **Related:**
  - the LGPD contact moved from a tfvars file to an SSM parameter managed by bootstrap. The
    address stays out of the repo and out of the CI configuration;
  - the `url` output is sensitive, so the preview's address stays out of the Actions logs.
    Those logs become public with the repository.
