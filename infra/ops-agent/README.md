# Stack: ops-agent

The ops agent's public page (ADR-0025): one Lambda that serves the page and its API
behind a public Function URL, and one DynamoDB table. See `main.tf` for what runs and how
abuse is bounded.

**Deploy:** every push to `main` runs the CI job `deploy-ops-agent` after the checks
pass. The job builds the zip, then runs `infra/gha-apply.sh ops-agent` (plan, and apply
when there are changes) as `portfolio-gha-deploy` through OIDC. What that role may do,
and the most the Lambda may ever do, is set in `infra/bootstrap/ops-agent.tf` (ADR-0004).

The `url` output is sensitive, so it stays out of the CI logs; read it locally with
`infra/tf.sh ops-agent output -raw url`.

**Before the first deploy**, by the author:

1. `infra/tf.sh bootstrap plan`, then `apply`: the deploy role's rights on
   `portfolio-ops-agent*` and the Lambda role's boundary;
2. the signing key in SSM, without echoing it. It signs the session token and the
   history the page holds, and keys the per-IP counters:

   ```sh
   aws ssm put-parameter --profile portfolio --region us-east-2 --type SecureString \
     --name /portfolio/ops-agent/signing-key --value "$(openssl rand -base64 32)"
   ```

   A new key ends every open conversation and restarts the day's per-IP counts; nothing
   else.

By hand, for a fix:

```sh
make -C projects/ops-agent package          # build/lambda.zip (deterministic)
cp infra/ops-agent/terraform.tfvars.example infra/ops-agent/terraform.tfvars   # fill in
cp infra/bootstrap/backend.hcl infra/ops-agent/backend.hcl                     # same bucket
infra/tf.sh ops-agent init -backend-config=backend.hcl
infra/tf.sh ops-agent plan -out=ops-agent.tfplan
infra/tf.sh ops-agent apply ops-agent.tfplan
```

**Limits** (`variables.tf`): `messages_per_ip` (10 a day), `daily_cap_usd` (US$ 0.10 a
day for everyone), `reserved_concurrency` (3). Recordings only, with no model calls:
`model = ""`. A commit changing a default is applied by CI.

**Budget kill switch:** the role is in `kill_switch_roles` (`infra/bootstrap/budget.tf`),
added after the first deploy, since the role must exist first. Past 100% of the monthly
budget, AWS Budgets denies Bedrock to it; each message then gets the loop's fixed
"a person will take over" answer (a provider error), and the recordings still play.

Logs: `aws logs tail /aws/lambda/portfolio-ops-agent --follow --profile portfolio`. One
JSON line per turn: persona, stop reason, tool names, backend decisions, tokens, cost and
seconds; never the message text or the IP.
