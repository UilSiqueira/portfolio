# What the deploy pipeline may do to the ops-agent stack (infra/ops-agent), and the most
# that stack's Lambda may ever do. Same pattern as legal-chat.tf (ADR-0004):
#
# - The deploy role manages only resources named portfolio-ops-agent*.
# - It may create or change the Lambda's IAM role only when that role carries the boundary
#   below, and it cannot change the boundary itself.
# - New Lambda permissions are added to the boundary here, by a person.
#
# The page is open, with no sign-in (ADR-0025): a per-IP message limit, a daily spend cap
# and recordings when either is reached (projects/ops-agent/src/ops_agent/web/limits.py).

locals {
  ops_agent = {
    name      = "portfolio-ops-agent"
    role_arn  = "arn:aws:iam::${var.account_id}:role/portfolio-ops-agent*"
    function  = "arn:aws:lambda:${var.region}:${var.account_id}:function:portfolio-ops-agent*"
    log_group = "arn:aws:logs:${var.region}:${var.account_id}:log-group:/aws/lambda/portfolio-ops-agent*"
    # One table: the fictional store of each session, the audit, and the limits.
    table = "arn:aws:dynamodb:${var.region}:${var.account_id}:table/portfolio-ops-agent*"
    # The key that signs the session token and the history the page holds, and that keys
    # the per-IP counters. Created by the author (infra/ops-agent/README.md), never in git.
    signing_key = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/portfolio/ops-agent/signing-key"
    # The agent's model, chosen by the bake-off (ADR-0024): on demand in this Region only.
    models = [
      for m in var.ops_agent_models :
      "arn:aws:bedrock:${var.region}::foundation-model/${m}"
    ]
  }
}

# The ceiling for the Lambda's role: its own logs, its table item by item (no scans or
# deletes), the agent's model and the signing key. The budget kill switch (budget.tf) can
# deny Bedrock on top of this once the role is in its list.
data "aws_iam_policy_document" "ops_agent_boundary" {
  statement {
    sid       = "OwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ops_agent.log_group}:*"]
  }

  # Converse needs bedrock:InvokeModel; only the listed models, in this Region.
  statement {
    sid       = "AgentModel"
    actions   = ["bedrock:InvokeModel"]
    resources = local.ops_agent.models
  }

  # The store gateway (seed, reads, the transactional writes of the backend's decisions,
  # the audit query) and the limits (conditional counters, the panel's batch read).
  statement {
    sid = "OwnTable"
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
    resources = [local.ops_agent.table]
  }

  statement {
    sid       = "SigningKey"
    actions   = ["ssm:GetParameter"]
    resources = [local.ops_agent.signing_key]
  }

  # A SecureString under the account's key for SSM: decrypted only through SSM.
  statement {
    sid       = "SigningKeyDecrypt"
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:${var.region}:${var.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "ops_agent_boundary" {
  name        = "${local.ops_agent.name}-boundary"
  description = "Permissions boundary of the ops agent Lambda role (set by bootstrap only)."
  policy      = data.aws_iam_policy_document.ops_agent_boundary.json
}

data "aws_iam_policy_document" "deploy_ops_agent" {
  statement {
    sid = "LambdaFunction"
    actions = [
      "lambda:GetFunction",
      "lambda:GetFunctionConfiguration",
      "lambda:GetFunctionCodeSigningConfig",
      "lambda:GetFunctionConcurrency",
      "lambda:GetFunctionUrlConfig",
      "lambda:GetPolicy",
      "lambda:ListVersionsByFunction",
      "lambda:ListTags",
      "lambda:CreateFunction",
      "lambda:UpdateFunctionCode",
      "lambda:UpdateFunctionConfiguration",
      "lambda:DeleteFunction",
      "lambda:PutFunctionConcurrency",
      "lambda:DeleteFunctionConcurrency",
      "lambda:CreateFunctionUrlConfig",
      "lambda:UpdateFunctionUrlConfig",
      "lambda:DeleteFunctionUrlConfig",
      "lambda:AddPermission",
      "lambda:RemovePermission",
      "lambda:TagResource",
      "lambda:UntagResource",
    ]
    resources = [local.ops_agent.function]
  }

  statement {
    sid = "LogGroup"
    actions = [
      "logs:CreateLogGroup",
      "logs:DeleteLogGroup",
      "logs:PutRetentionPolicy",
      "logs:DeleteRetentionPolicy",
      "logs:ListTagsForResource",
      "logs:TagResource",
      "logs:UntagResource",
    ]
    resources = [local.ops_agent.log_group, "${local.ops_agent.log_group}:*"]
  }

  # DescribeLogGroups has no resource-level permissions; legal-chat.tf grants the same
  # with "*", repeated here so this policy stands on its own.
  statement {
    sid       = "FindLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]
  }

  statement {
    sid = "RoleRead"
    actions = [
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListRoleTags",
      "iam:ListInstanceProfilesForRole",
    ]
    resources = [local.ops_agent.role_arn]
  }

  statement {
    sid = "RoleWriteWithinBoundary"
    actions = [
      "iam:CreateRole",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:PutRolePermissionsBoundary",
    ]
    resources = [local.ops_agent.role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [aws_iam_policy.ops_agent_boundary.arn]
    }
  }

  statement {
    sid = "RoleUpdate"
    actions = [
      "iam:UpdateRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:DeleteRole",
    ]
    resources = [local.ops_agent.role_arn]
  }

  statement {
    sid       = "PassRoleToLambdaOnly"
    actions   = ["iam:PassRole"]
    resources = [local.ops_agent.role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com"]
    }
  }

  # Explicit deny: an Allow added here by mistake still could not lift the ceiling.
  statement {
    sid    = "KeepTheBoundary"
    effect = "Deny"
    actions = [
      "iam:DeleteRolePermissionsBoundary",
      "iam:AttachRolePolicy",
    ]
    resources = [local.ops_agent.role_arn]
  }

  # The stack's table. The describe actions are what the AWS provider reads to refresh it.
  statement {
    sid = "Table"
    actions = [
      "dynamodb:CreateTable",
      "dynamodb:DeleteTable",
      "dynamodb:UpdateTable",
      "dynamodb:DescribeTable",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:UpdateTimeToLive",
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:UpdateContinuousBackups",
      "dynamodb:DescribeKinesisStreamingDestination",
      "dynamodb:GetResourcePolicy",
      "dynamodb:ListTagsOfResource",
      "dynamodb:TagResource",
      "dynamodb:UntagResource",
    ]
    resources = [local.ops_agent.table]
  }

  # The page's contact is the chat's (one author, one channel); deploy_legal_chat already
  # allows reading it. The signing key's value is never read by the pipeline: the stack
  # passes only its name to the Lambda.
}

resource "aws_iam_role_policy" "deploy_ops_agent" {
  name   = "ops-agent"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy_ops_agent.json
}
