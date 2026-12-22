# The author's panel (ADR-0023; projects/legal-chat/src/legal_chat/admin.py): the daily
# numbers of the site, the chat and the ops agent, and the chat's past sign-ups, behind a
# sign-in by code sent to the author's address only. A Lambda and a role of its own, so
# the public chat's role never lists the addresses; the same package as the chat. Its URL
# is read with
#   aws lambda get-function-url-config --profile portfolio --region us-east-2 \
#     --function-name portfolio-legal-chat-admin --query FunctionUrl --output text
#
# Needs: the access flow (access.tf), the bootstrap with AdminListAccess and
# ReadSiteMetrics, and the author's address in SSM (var.admin_email_parameter), created by
# the author:
#   aws ssm put-parameter --profile portfolio --region us-east-2 --type String \
#     --name /portfolio/access/admin-email --value "<your address>"

locals {
  admin_name = "${local.name}-admin"
}

resource "aws_iam_role" "admin" {
  count                = var.access_flow ? 1 : 0
  name                 = local.admin_name
  description          = "Author's panel of the legal chat: reads the access records and the site's metrics."
  assume_role_policy   = data.aws_iam_policy_document.assume.json
  permissions_boundary = "arn:aws:iam::${var.account_id}:policy/${local.name}-boundary"
}

resource "aws_cloudwatch_log_group" "admin" {
  count             = var.access_flow ? 1 : 0
  name              = "/aws/lambda/${local.admin_name}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "admin" {
  count = var.access_flow ? 1 : 0

  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.admin[0].arn}:*"]
  }

  # Its own sign-in items, and the list of the chat's records.
  statement {
    actions = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
    "dynamodb:DeleteItem", "dynamodb:Scan"]
    resources = [aws_dynamodb_table.access[0].arn]
  }

  statement {
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.gmail_password_parameter}",
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.admin_email_parameter}",
    ]
  }

  statement {
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:${var.region}:${var.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # The daily counters (ADR-0023, updated 2026-12-22): the chat's in its counter table
  # (stats.py), the ops agent's in its table (STATS# and SPEND# items). Reads by key only.
  # The role's boundary (infra/bootstrap/legal-chat.tf, AdminReadCounters) allows the same;
  # until it is applied, the panel shows those blocks as not answering.
  statement {
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem"]
    resources = compact([
      var.quota_table ? aws_dynamodb_table.quota[0].arn : "",
      "arn:aws:dynamodb:${var.region}:${var.account_id}:table/${var.agent_table}",
    ])
  }

  # CloudFront's request counts (us-east-1). Neither action has resource-level
  # permissions; both read metrics only.
  statement {
    actions   = ["cloudwatch:ListMetrics", "cloudwatch:GetMetricData"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "admin" {
  count  = var.access_flow ? 1 : 0
  name   = "admin-panel"
  role   = aws_iam_role.admin[0].id
  policy = data.aws_iam_policy_document.admin[0].json
}

resource "aws_lambda_function" "admin" {
  count            = var.access_flow ? 1 : 0
  function_name    = local.admin_name
  description      = "Author's panel of the legal chat (ADR-0023)."
  role             = aws_iam_role.admin[0].arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "legal_chat.admin.handler"
  filename         = var.package
  source_code_hash = filebase64sha256(var.package)
  memory_size      = 256
  timeout          = 20 # the code email: SMTP, then removing the copy over IMAP

  environment {
    variables = {
      LEGAL_CHAT_ACCESS_TABLE             = aws_dynamodb_table.access[0].name
      LEGAL_CHAT_CONTACT                  = data.aws_ssm_parameter.contact.value
      LEGAL_CHAT_GMAIL_PASSWORD_PARAMETER = var.gmail_password_parameter
      LEGAL_CHAT_ADMIN_EMAIL_PARAMETER    = var.admin_email_parameter
      LEGAL_CHAT_QUOTA_TABLE              = var.quota_table ? aws_dynamodb_table.quota[0].name : ""
      OPS_AGENT_TABLE                     = var.agent_table
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.admin[0].name
  }

  depends_on = [aws_iam_role_policy.admin]
}

resource "aws_lambda_function_url" "admin" {
  count              = var.access_flow ? 1 : 0
  function_name      = aws_lambda_function.admin[0].function_name
  authorization_type = "NONE" # the sign-in is the app's: a code sent to the author only
}
