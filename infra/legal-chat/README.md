# Stack: legal-chat

The legal chat's preview Lambda and its public Function URL. See `main.tf` for what runs
today and what Bedrock adds later.

**Deploy:** every push to `main` runs the CI job `deploy-legal-chat` after the checks
pass. The job builds the zip, then runs `infra/gha-apply.sh legal-chat` (plan, and apply
when there are changes) as `portfolio-gha-deploy` through OIDC. It needs the repository
secret `AWS_ACCOUNT_ID`. What that role may do is set in `infra/bootstrap/legal-chat.tf`
(ADR-0004).

The LGPD contact comes from the SSM parameter that bootstrap manages. The `url` output is
sensitive, so it stays out of the CI logs; read it locally with
`infra/tf.sh legal-chat output -raw url`.

By hand, for the first run or a fix:

```sh
make -C projects/legal-chat package          # build/lambda.zip (deterministic)
cp infra/legal-chat/terraform.tfvars.example infra/legal-chat/terraform.tfvars   # fill in
cp infra/bootstrap/backend.hcl infra/legal-chat/backend.hcl                      # same bucket
infra/tf.sh legal-chat init -backend-config=backend.hcl
infra/tf.sh legal-chat plan -out=legal-chat.tfplan
infra/tf.sh legal-chat apply legal-chat.tfplan
```

**The answer model** is off while `answer_model` is empty: the chat shows sources only.

**gpt-oss-120b on Bedrock (ADR-0021; DeepSeek V3.2 from 2026-12-14, ADR-0018).** The
defaults in `variables.tf`: `answer_model` and `grounding_model` are
`openai.gpt-oss-120b-1:0`, `careful_model` is `deepseek.v3.2` (it checks the answers that
say what the law does not say), and `daily_model_calls` is 100 (at most about US$ 0.15 a
day, if every call were a DeepSeek check). To change a model:

1. `infra/tf.sh bootstrap plan`, then `apply`, if the model is new: the role's boundary
   allows the models in `legal_chat_answer_models` (default
   `["deepseek.v3.2", "openai.gpt-oss-120b-1:0"]`) in us-east-2;
2. a commit changing the defaults in `variables.tf`; CI applies it. The way back to
   DeepSeek is `answer_model = "deepseek.v3.2"` and `careful_model = ""`.

**Claude (ADR-0017)**, through Claude Platform on AWS, once that sign-up works:

1. the author subscribes to Claude Platform on AWS, runs
   `aws iam enable-outbound-web-identity-federation --profile portfolio` once, creates a
   workspace in us-east-2 and sets a monthly spend limit in the Claude Console;
2. `legal_chat_claude_workspace_id` in the bootstrap's `terraform.tfvars`, then
   `infra/tf.sh bootstrap apply` (the workspace parameter, the role's boundary and the kill
   switch that also denies Claude);
3. `make -C projects/legal-chat smoke-claude WORKSPACE=wrkspc_... MODEL=claude-haiku-5-5`;
4. a commit setting `answer_model` to the Claude id and `daily_model_calls` from its
   price; CI applies it. The function's timeout goes from 10 s to 40 s.

Back to sources only: `answer_model = ""`, or `daily_model_calls = 0`.

Logs: `aws logs tail /aws/lambda/portfolio-legal-chat --follow --profile portfolio`. One
JSON line per answer, with the question already masked (`guardrails/pii.py`).
