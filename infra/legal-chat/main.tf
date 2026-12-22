# Preview of the legal chat: one Lambda behind a public Function URL.
# Questions are embedded with Cohere Embed v4 on Bedrock and searched by meaning, with the
# full input gate; BM25 and the rule gate answer if Bedrock fails (ADR-0007). Answers are
# "sources only" until a model is switched on with var.answer_model, within
# var.daily_model_calls: gpt-oss-120b on Bedrock (ADR-0021; DeepSeek V3.2 before,
# ADR-0018), or Claude through Claude Platform on AWS (ADR-0017) once that sign-up works.
#
# Cost when idle: US$ 0. Abuse is bounded by the reserved concurrency below (the URL then
# takes at most 10 x that many requests per second, and answers 429 above it), by the
# Cohere quota (20 requests per minute) and by the Budget alerts and kill switch; each
# visitor gets 10 questions a day from the model (access.tf, var.visitor_questions;
# ADR-0022, updated 2026-12-22). Worst case, worked out in
# docs/security/threat-model-legal-chat.md: about US$ 5.5 a day.
# Emergency stop, with no redeploy:
#   aws lambda put-function-concurrency --function-name portfolio-legal-chat \
#     --reserved-concurrent-executions 0 --profile portfolio

locals {
  name = "portfolio-legal-chat"
  # Must match EMBEDDINGS in projects/legal-chat/scripts/package_lambda.py.
  embeddings = "cohere-v4-1024"
  # The US cross-Region profile and the model in each Region it routes to. The ceiling is
  # the role's permissions boundary (infra/bootstrap/legal-chat.tf), which allows the same.
  embed_profile = "arn:aws:bedrock:${var.region}:${var.account_id}:inference-profile/us.cohere.embed-v4:0"
  embed_models = [
    for r in ["us-east-1", "us-east-2", "us-west-2"] :
    "arn:aws:bedrock:${r}::foundation-model/cohere.embed-v4:0"
  ]
  # The answer path follows the model id, as in the app (app.py, provider()).
  claude  = startswith(var.answer_model, "claude-")
  bedrock = var.answer_model != "" && !local.claude
  # A model in this Region, called on demand (no cross-Region profile).
  answer_model_arn = "arn:aws:bedrock:${var.region}::foundation-model/${var.answer_model}"
  # The grounding check (ADR-0019): on with a Bedrock answer model; its own checker model,
  # when set, is called as well.
  grounding     = var.grounding_check && local.bedrock
  checker_model = local.grounding && var.grounding_model != "" ? var.grounding_model : ""
  checker_arn   = "arn:aws:bedrock:${var.region}::foundation-model/${local.checker_model}"
  # Who checks the "the law does not say" answers, as app.careful_model_id decides.
  careful_choice = var.careful_model != "" ? var.careful_model : (local.checker_model != "" && local.checker_model != var.answer_model ? var.answer_model : "")
  careful_model  = local.grounding && local.careful_choice != (local.checker_model != "" ? local.checker_model : var.answer_model) ? local.careful_choice : ""
  careful_arn    = "arn:aws:bedrock:${var.region}::foundation-model/${local.careful_model}"
  # The function's timeout: a search alone takes a few seconds. With a model, the embedding
  # (at most ~6 s) plus the model call: Claude 15 s with one retry (generation/claude.py);
  # Bedrock 2 s to connect and 20 s to read, with one retry (generation/bedrock.py); then
  # the grounding check (ADR-0019), started only in the first 30 s, 2 s + 25 s, no retry.
  timeout = local.bedrock ? 60 : (local.claude ? 40 : 10)
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

# The boundary is managed by infra/bootstrap: the deploy pipeline may change this role only
# while it carries it, so the Lambda can never get more than the boundary allows (ADR-0004).
resource "aws_iam_role" "chat" {
  name                 = local.name
  description          = "Legal chat Lambda: writes its own logs, embeds questions on Bedrock."
  assume_role_policy   = data.aws_iam_policy_document.assume.json
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/${local.name}-boundary"
}

# LGPD contact shown on the page: an SSM parameter set by infra/bootstrap from a git-ignored
# tfvars file, so the address is in neither the repo nor the CI configuration.
data "aws_ssm_parameter" "contact" {
  name = var.contact_parameter
}

# Created here, before the function, so the retention applies from the first log line.
resource "aws_cloudwatch_log_group" "chat" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "logs" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.chat.arn}:*"]
  }
}

resource "aws_iam_role_policy" "logs" {
  name   = "logs"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.logs.json
}

data "aws_iam_policy_document" "embed" {
  statement {
    actions   = ["bedrock:InvokeModel"]
    resources = concat([local.embed_profile], local.embed_models)
  }
}

resource "aws_iam_role_policy" "embed" {
  name   = "embed-questions"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.embed.json
}

# The answer model on Bedrock (ADR-0018, ADR-0021), the grounding checker and the model
# for "the law does not say" answers (ADR-0019):
# InvokeModel (which Converse uses) and InvokeModelWithResponseStream (which ConverseStream
# uses, ADR-0020) on those models in this Region. The role's boundary
# (infra/bootstrap/legal-chat.tf) lists the models it allows.
data "aws_iam_policy_document" "bedrock_answers" {
  count = local.bedrock ? 1 : 0

  statement {
    actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = distinct(compact([
      local.answer_model_arn,
      local.checker_model != "" ? local.checker_arn : "",
      local.careful_model != "" ? local.careful_arn : "",
    ]))
  }
}

resource "aws_iam_role_policy" "bedrock_answers" {
  count  = local.bedrock ? 1 : 0
  name   = "answer-with-bedrock"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.bedrock_answers[0].json
}

# Claude Platform on AWS (ADR-0017): the workspace id from SSM (set by infra/bootstrap),
# inference in that workspace only, and the two STS actions its gateway needs. The role's
# boundary (infra/bootstrap/legal-chat.tf) allows the same.
data "aws_ssm_parameter" "claude_workspace" {
  count = local.claude ? 1 : 0
  name  = var.claude_workspace_parameter
}

data "aws_iam_policy_document" "claude" {
  count = local.claude ? 1 : 0

  statement {
    actions   = ["aws-external-anthropic:CreateInference"]
    resources = ["arn:aws:aws-external-anthropic:${var.region}:${var.account_id}:workspace/${data.aws_ssm_parameter.claude_workspace[0].value}"]
  }

  statement {
    actions   = ["sts:TagGetWebIdentityToken"]
    resources = ["*"]
  }

  statement {
    actions   = ["sts:GetWebIdentityToken"]
    resources = ["*"]

    condition {
      test     = "ForAnyValue:StringEquals"
      variable = "sts:IdentityTokenAudience"
      values   = ["https://api.anthropic.com", "https://platform.claude.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:CalledViaLast"
      values   = ["aws-external-anthropic.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "claude" {
  count  = local.claude ? 1 : 0
  name   = "answer-with-claude"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.claude[0].json
}

resource "aws_lambda_function" "chat" {
  function_name    = local.name
  description      = local.claude ? "Legal chat: Cohere search (BM25 fallback), full gate, Claude answers (Claude Platform on AWS)." : (local.bedrock ? "Legal chat: Cohere search (BM25 fallback), full gate, answers by ${var.answer_model} on Bedrock." : "Legal chat preview: Cohere search (BM25 fallback), full gate, sources only.")
  role             = aws_iam_role.chat.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "legal_chat.app.handler"
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)
  memory_size      = var.memory_mb
  timeout          = local.timeout
  # A ceiling for a cost attack on the public URL: concurrency and requests per second.
  reserved_concurrent_executions = var.reserved_concurrency

  environment {
    variables = merge({
      LEGAL_CHAT_DATA_DIR    = "/var/task/legal_chat_data"
      LEGAL_CHAT_PROMPTS_DIR = "/var/task/legal_chat_data/prompts"
      LEGAL_CHAT_CONTACT     = data.aws_ssm_parameter.contact.value
      LEGAL_CHAT_EMBEDDINGS  = local.embeddings
      # Without the table the app never calls the model (quota.py).
      LEGAL_CHAT_QUOTA_TABLE       = var.quota_table ? aws_dynamodb_table.quota[0].name : ""
      LEGAL_CHAT_DAILY_MODEL_CALLS = tostring(var.daily_model_calls)
      # Empty: sources only. For Claude, the SDK reads the workspace from the next variable
      # and the Region from AWS_REGION, which Lambda sets.
      LEGAL_CHAT_MODEL           = var.answer_model
      LEGAL_CHAT_GROUNDING       = local.grounding ? "on" : "off"
      LEGAL_CHAT_GROUNDING_MODEL = local.checker_model
      LEGAL_CHAT_CAREFUL_MODEL   = local.careful_model
      ANTHROPIC_AWS_WORKSPACE_ID = local.claude ? data.aws_ssm_parameter.claude_workspace[0].value : ""
      # The access flow (access.tf): empty, off. The secrets stay in SSM; only their names here.
      LEGAL_CHAT_ACCESS_TABLE             = local.email_sign_in ? aws_dynamodb_table.access[0].name : ""
      LEGAL_CHAT_GMAIL_PASSWORD_PARAMETER = var.gmail_password_parameter
      LEGAL_CHAT_HASH_KEY_PARAMETER       = var.hash_key_parameter
      # Open (no sign-in): questions per visitor and day, before the daily cap.
      LEGAL_CHAT_VISITOR_QUESTIONS = tostring(var.visitor_questions)
      },
      # Our runtime client in place of the managed one, which cannot stream from Python
      # (ADR-0020). Unset: the managed client and legal_chat.app.handler, buffered.
      var.streaming ? { AWS_LAMBDA_EXEC_WRAPPER = "/var/task/stream-runtime" } : {},
    )
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.chat.name
  }

  depends_on = [
    aws_iam_role_policy.logs, aws_iam_role_policy.embed, aws_iam_role_policy.quota,
    aws_iam_role_policy.claude, aws_iam_role_policy.bedrock_answers, aws_iam_role_policy.access,
    aws_iam_role_policy.visitor_quota,
  ]
}

# Public endpoint. With authorization NONE, AWS adds the two resource-policy statements
# it requires (lambda:InvokeFunctionUrl and lambda:InvokeFunction via the URL).
# RESPONSE_STREAM (ADR-0020): each checked part of the answer reaches the page as it is
# released; the function's own runtime client writes the stream (stream_runtime.py).
resource "aws_lambda_function_url" "chat" {
  function_name      = aws_lambda_function.chat.function_name
  authorization_type = "NONE"
  invoke_mode        = var.streaming ? "RESPONSE_STREAM" : "BUFFERED"
}
