# infra/bootstrap

Account foundation, applied by a person (never by a pipeline):

- **State bucket** for every stack:
  - S3 with versioning, SSE-S3, TLS only and deletion denied;
  - native locking (`use_lockfile`).
- **GitHub OIDC provider** and two roles:
  - `portfolio-gha-plan`: read-only, trusted by pull requests and by `main`;
  - `portfolio-gha-deploy`: trusted by `main` only.

  Both are bound to the repository's immutable ID, so no access key exists.
- **What the pipeline may do to each stack** (`legal-chat.tf`, [ADR-0004](../../docs/adr/0004-pipeline-iam-permissions-boundary.md)):
  - the deploy role manages only `portfolio-legal-chat*`: the Lambda, its log group, its
    URL and its IAM role;
  - it may write that role only while the role carries the permissions boundary
    `portfolio-legal-chat-boundary`, defined here. The Lambda never gets more than the
    boundary, today its own logs;
  - the LGPD contact shown on the page is the SSM parameter
    `/portfolio/legal-chat/contact-email`, set from `legal_chat_contact_email` in the local
    `terraform.tfvars`.
- **Monthly budget** of US$ 20 for the whole account:
  - alerts at 50% and 100% of actual cost, and at 100% of the forecast;
  - credits excluded, so the alerts measure real usage.

## Account constraints found on 2026-12-05

Checked read-only with `aws iam simulate-principal-policy`, which includes the
organization's rules.

- **The project Region is the only one for regional resources.** In us-east-2 everything
  needed is allowed. In us-east-1, S3, Lambda, DynamoDB and SSM are denied, but ACM and
  CloudFront are allowed: a custom domain on CloudFront looks possible.
- **IAM and Budgets are allowed** (global services).
- **Cost allocation tags cannot be activated** ("Linked account doesn't have access"), so
  the budget cannot filter by the `project=portfolio` tag.

## Running Terraform

`infra/tf.sh <stack> <args>` runs the pinned Terraform image with the temporary credentials
of the `portfolio` profile. Sign in first with `aws login --profile portfolio`.

## First run (once)

The state bucket does not exist yet, so the first apply uses local state and then moves
it into the bucket.

```sh
cd infra/bootstrap
cp terraform.tfvars.example terraform.tfvars   # account_id, alert_email (git-ignored)
cp backend.hcl.example backend.hcl             # bucket name (git-ignored)
printf 'terraform {\n  backend "local" {}\n}\n' > backend_override.tf   # git-ignored
cd ../..
infra/tf.sh bootstrap init
infra/tf.sh bootstrap plan -out=bootstrap.tfplan
infra/tf.sh bootstrap apply bootstrap.tfplan

rm infra/bootstrap/backend_override.tf
infra/tf.sh bootstrap init -migrate-state -backend-config=backend.hcl
rm infra/bootstrap/terraform.tfstate*   # after checking the state is in the bucket
```

After that:

```sh
infra/tf.sh bootstrap init -backend-config=backend.hcl
infra/tf.sh bootstrap plan
```

AWS emails each budget subscriber once, to confirm the address.
