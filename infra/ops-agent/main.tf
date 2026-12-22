# The ops agent's public page: one Lambda behind a public Function URL (ADR-0025).
# The Lambda serves the page and its API (projects/ops-agent/src/ops_agent/web/app.py):
# each visitor gets a fictional store copy in the table, talks to the agent
# (gpt-oss-120b on Bedrock, ADR-0024), and the backend decides every action (ADR-0005).
#
# Open, with no sign-in. Abuse is bounded by, in order:
# - the per-IP message limit (var.messages_per_ip a day, keyed by an HMAC of the IP);
# - the daily spend cap (var.daily_cap_usd, checked before each turn); past either, the
#   ready-made cases play recordings of real runs;
# - the reserved concurrency below (the URL then answers 429 above 10 x that many requests
#   per second), the Budget alerts and, once the role is listed there, the kill switch.
# Cost when idle: US$ 0. A worst day is the cap plus a few cents of DynamoDB.
#
# Emergency stop, with no redeploy:
#   aws lambda put-function-concurrency --function-name portfolio-ops-agent \
#     --reserved-concurrent-executions 0 --profile portfolio

locals {
  name = "portfolio-ops-agent"
  # The model ids of the app (agent/bedrock.py, MODEL_IDS) and of Bedrock.
  model_ids = { "gpt-oss-120b" = "openai.gpt-oss-120b-1:0" }
  model_arn = "arn:aws:bedrock:${var.region}::foundation-model/${lookup(local.model_ids, var.model, "none")}"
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

# The boundary is managed by infra/bootstrap (ops-agent.tf): the deploy pipeline may change
# this role only while it carries it (ADR-0004).
resource "aws_iam_role" "agent" {
  name                 = local.name
  description          = "Ops agent Lambda: its logs, its table, the agent's model, the signing key."
  assume_role_policy   = data.aws_iam_policy_document.assume.json
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/${local.name}-boundary"
}

# The page's contact (LGPD channel, docs/governance/data-protection-ops-agent.md).
data "aws_ssm_parameter" "contact" {
  name = var.contact_parameter
}

# One table: per session, the fictional store and the audit (6 h); the per-IP counters
# (2 days); the day's spend (3 days); the panel's daily counters (90 days). Every item has
# a TTL, so nothing outlives its period.
resource "aws_dynamodb_table" "agent" {
  name         = local.name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "PK"
  range_key    = "SK"

  attribute {
    name = "PK"
    type = "S"
  }

  attribute {
    name = "SK"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  # No backups: a restored copy would keep items past their periods.
  point_in_time_recovery {
    enabled = false
  }
}

# Created here, before the function, so the retention applies from the first log line.
resource "aws_cloudwatch_log_group" "agent" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "agent" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.agent.arn}:*"]
  }

  # Item by item and by session; no scans, no deletes (the TTL removes items).
  statement {
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:Query",
      "dynamodb:BatchGetItem",
      "dynamodb:BatchWriteItem",
      "dynamodb:TransactWriteItems",
      "dynamodb:ConditionCheckItem",
    ]
    resources = [aws_dynamodb_table.agent.arn]
  }

  statement {
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.signing_key_parameter}"]
  }

  # A SecureString under the account's key for SSM: decrypted only through SSM.
  statement {
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:${var.region}:${var.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # The agent's model, in this Region; none when the page shows recordings only.
  dynamic "statement" {
    for_each = var.model == "" ? [] : [local.model_arn]
    content {
      actions   = ["bedrock:InvokeModel"]
      resources = [statement.value]
    }
  }
}

resource "aws_iam_role_policy" "agent" {
  name   = "ops-agent"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

resource "aws_lambda_function" "agent" {
  function_name    = local.name
  description      = var.model == "" ? "Ops agent page: recordings only." : "Ops agent page: ${var.model} on Bedrock, every action decided by the backend."
  role             = aws_iam_role.agent.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "ops_agent.web.app.handler"
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)
  memory_size      = var.memory_mb
  # One customer message: up to 10 model calls (agent/loop.py), each a few seconds; the
  # p95 of a whole case was 5 s in the bake-off (ADR-0024).
  timeout = var.model == "" ? 10 : 90
  # A ceiling for a cost attack on the public URL: concurrency and requests per second.
  reserved_concurrent_executions = var.reserved_concurrency

  environment {
    variables = {
      OPS_AGENT_TABLE                 = aws_dynamodb_table.agent.name
      OPS_AGENT_MODEL                 = var.model
      OPS_AGENT_PROMPT                = "/var/task/ops_agent_data/prompts/system-v2.md"
      OPS_AGENT_SIGNING_KEY_PARAMETER = var.signing_key_parameter
      OPS_AGENT_MESSAGES_PER_IP       = tostring(var.messages_per_ip)
      OPS_AGENT_DAILY_CAP_USD         = tostring(var.daily_cap_usd)
      OPS_AGENT_CONTACT               = data.aws_ssm_parameter.contact.value
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.agent.name
  }

  depends_on = [aws_iam_role_policy.agent]
}

# Public endpoint. With authorization NONE, AWS adds the two resource-policy statements
# it requires (lambda:InvokeFunctionUrl and lambda:InvokeFunction via the URL).
resource "aws_lambda_function_url" "agent" {
  function_name      = aws_lambda_function.agent.function_name
  authorization_type = "NONE"
}
