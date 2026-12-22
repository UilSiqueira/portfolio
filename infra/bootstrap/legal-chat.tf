# What the deploy pipeline may do to the legal-chat stack (infra/legal-chat), and the most
# that stack's Lambda may ever do. Decision: docs/adr/0004-pipeline-iam-permissions-boundary.md
#
# - The deploy role manages only resources named portfolio-legal-chat*.
# - It may create or change the Lambda's IAM role only when that role carries the boundary
#   below, and it cannot change the boundary itself. Whatever inline policy the pipeline
#   writes, the Lambda's effective permissions stay within the boundary, so a compromised
#   workflow cannot turn the function into an admin.
# - New Lambda permissions are added to the boundary here, by a person.

locals {
  legal_chat = {
    name      = "portfolio-legal-chat"
    role_arn  = "arn:aws:iam::${var.account_id}:role/portfolio-legal-chat*"
    function  = "arn:aws:lambda:${var.region}:${var.account_id}:function:portfolio-legal-chat*"
    log_group = "arn:aws:logs:${var.region}:${var.account_id}:log-group:/aws/lambda/portfolio-legal-chat*"
    parameter = "/portfolio/legal-chat/contact-email"
    # Claude Platform on AWS (ADR-0017): the workspace the Lambda calls. Its id is an
    # identifier, not a secret; it lives in SSM so it stays out of the repo.
    workspace_parameter = "/portfolio/legal-chat/claude-workspace-id"
    workspaces          = "arn:aws:aws-external-anthropic:${var.region}:${var.account_id}:workspace/*"
    # The daily ceiling on model calls (projects/legal-chat/src/legal_chat/quota.py).
    quota_table = "arn:aws:dynamodb:${var.region}:${var.account_id}:table/portfolio-legal-chat*"
    # The access flow (ADR-0022): its table and the two secrets the Lambda reads.
    access_table = "arn:aws:dynamodb:${var.region}:${var.account_id}:table/portfolio-legal-chat-access"
    access_parameters = [
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter/portfolio/access/gmail-app-password",
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter/portfolio/access/hash-key",
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter/portfolio/access/admin-email",
    ]
    # Question embeddings (ADR-0007): Cohere Embed v4 through the US cross-Region profile,
    # which needs the profile and the model in each Region it routes to.
    embed_profile = "arn:aws:bedrock:${var.region}:${var.account_id}:inference-profile/us.cohere.embed-v4:0"
    embed_models = [
      for r in ["us-east-1", "us-east-2", "us-west-2"] :
      "arn:aws:bedrock:${r}::foundation-model/cohere.embed-v4:0"
    ]
    # Answer and grounding-check models on Bedrock (ADR-0018, ADR-0019): on demand in this
    # Region only.
    answer_models = [
      for m in var.legal_chat_answer_models :
      "arn:aws:bedrock:${var.region}::foundation-model/${m}"
    ]
  }
}

# The ceiling for the Lambda's role: its own logs, the question-embedding model, the daily
# model-call counter, the answer and check models on Bedrock and Claude through Claude Platform on AWS. The budget kill switch
# (budget.tf) can still deny Bedrock and Claude on top of this.
data "aws_iam_policy_document" "legal_chat_boundary" {
  statement {
    sid       = "OwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.legal_chat.log_group}:*"]
  }

  statement {
    sid       = "EmbedQuestions"
    actions   = ["bedrock:InvokeModel"]
    resources = concat([local.legal_chat.embed_profile], local.legal_chat.embed_models)
  }

  # Converse needs bedrock:InvokeModel and ConverseStream (ADR-0020) needs
  # bedrock:InvokeModelWithResponseStream; only the listed models, in this Region.
  statement {
    sid       = "AnswerWithBedrock"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = local.legal_chat.answer_models
  }

  # One conditional update per model call; no reads, no scans, no deletes.
  statement {
    sid       = "CountModelCalls"
    actions   = ["dynamodb:UpdateItem"]
    resources = [local.legal_chat.quota_table]
  }

  # The access flow (ADR-0022): the sign-in records, item by item; no scans, so the Lambda
  # cannot list the addresses (the author does, with `make who-tried`).
  statement {
    sid       = "AccessRecords"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [local.legal_chat.access_table]
  }

  # The Gmail app password (ADR-0014), the key of the access flow's hashes and the
  # author's address for the panel (ADR-0023), read at run time.
  statement {
    sid       = "AccessSecrets"
    actions   = ["ssm:GetParameter"]
    resources = local.legal_chat.access_parameters
  }

  # Both are SecureStrings under the account's key for SSM: decrypted only through SSM.
  statement {
    sid       = "AccessSecretsKey"
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:${var.region}:${var.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # The author's panel (ADR-0023): the list of the access records. Only the panel's role
  # (portfolio-legal-chat-admin) has it in its own policy; the chat's role does not.
  statement {
    sid       = "AdminListAccess"
    actions   = ["dynamodb:Scan"]
    resources = [local.legal_chat.access_table]
  }

  # The panel's daily numbers (ADR-0023, updated 2026-12-22): the chat's counters and the
  # ops agent's, by key. Only the panel's role has it in its own policy.
  statement {
    sid     = "AdminReadCounters"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem"]
    resources = [
      local.legal_chat.quota_table,
      "arn:aws:dynamodb:${var.region}:${var.account_id}:table/portfolio-ops-agent",
    ]
  }

  # The panel's site visits: CloudFront's request counts. Neither action has resource-level
  # permissions (Service Authorization Reference); both read metrics only.
  statement {
    sid       = "ReadSiteMetrics"
    actions   = ["cloudwatch:ListMetrics", "cloudwatch:GetMetricData"]
    resources = ["*"]
  }

  # Claude Platform on AWS (ADR-0017): real-time inference in this account's workspaces in
  # this Region; no batches, files or workspace management. The stack narrows it to one
  # workspace.
  statement {
    sid       = "AnswerWithClaude"
    actions   = ["aws-external-anthropic:CreateInference"]
    resources = [local.legal_chat.workspaces]
  }

  # The Claude Platform on AWS gateway calls STS as the caller to get the token it forwards
  # to Anthropic. Both actions are required; the token only for Anthropic's audiences and
  # only through the gateway, as in Anthropic's example policy and AWS's managed policies.
  statement {
    sid       = "ClaudeIdentityTag"
    actions   = ["sts:TagGetWebIdentityToken"]
    resources = ["*"]
  }

  statement {
    sid       = "ClaudeIdentityToken"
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

resource "aws_iam_policy" "legal_chat_boundary" {
  name        = "${local.legal_chat.name}-boundary"
  description = "Permissions boundary of the legal chat Lambda role (set by bootstrap only)."
  policy      = data.aws_iam_policy_document.legal_chat_boundary.json
}

# LGPD contact channel shown on the page (docs/governance/data-protection-legal-chat.md).
# The value comes from the git-ignored terraform.tfvars, so the address never enters the
# repo or the CI configuration; the stack reads it at plan time.
resource "aws_ssm_parameter" "legal_chat_contact" {
  name        = local.legal_chat.parameter
  description = "LGPD contact email shown on the legal chat page (public by design)."
  type        = "String"
  value       = var.legal_chat_contact_email
}

# The Claude Platform on AWS workspace (ADR-0017), once the author has created it in the
# Claude Console. Read by infra/legal-chat when its answer_model is a Claude id.
resource "aws_ssm_parameter" "legal_chat_claude_workspace" {
  count       = var.legal_chat_claude_workspace_id == "" ? 0 : 1
  name        = local.legal_chat.workspace_parameter
  description = "Claude Platform on AWS workspace the legal chat calls (an id, not a secret)."
  type        = "String"
  value       = var.legal_chat_claude_workspace_id
}

data "aws_iam_policy_document" "deploy_legal_chat" {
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
    resources = [local.legal_chat.function]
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
    resources = [local.legal_chat.log_group, "${local.legal_chat.log_group}:*"]
  }

  # DescribeLogGroups has no resource-level permissions (Service Authorization Reference):
  # it works only with "*". It lists log group metadata, never log events.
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
    resources = [local.legal_chat.role_arn]
  }

  statement {
    sid = "RoleWriteWithinBoundary"
    actions = [
      "iam:CreateRole",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:PutRolePermissionsBoundary",
    ]
    resources = [local.legal_chat.role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [aws_iam_policy.legal_chat_boundary.arn]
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
    resources = [local.legal_chat.role_arn]
  }

  statement {
    sid       = "PassRoleToLambdaOnly"
    actions   = ["iam:PassRole"]
    resources = [local.legal_chat.role_arn]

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
    resources = [local.legal_chat.role_arn]
  }

  # The counter table of the daily ceiling (infra/legal-chat, quota.tf). The describe
  # actions are what the AWS provider reads to refresh the table.
  statement {
    sid = "QuotaTable"
    actions = [
      "dynamodb:CreateTable",
      "dynamodb:DeleteTable",
      "dynamodb:UpdateTable",
      "dynamodb:DescribeTable",
      "dynamodb:DescribeTimeToLive",
      "dynamodb:UpdateTimeToLive",
      "dynamodb:DescribeContinuousBackups",
      "dynamodb:DescribeKinesisStreamingDestination",
      "dynamodb:GetResourcePolicy",
      "dynamodb:ListTagsOfResource",
      "dynamodb:TagResource",
      "dynamodb:UntagResource",
    ]
    resources = [local.legal_chat.quota_table]
  }

  statement {
    sid     = "ReadParameters"
    actions = ["ssm:GetParameter"]
    resources = [
      aws_ssm_parameter.legal_chat_contact.arn,
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter${local.legal_chat.workspace_parameter}",
    ]
  }
}

resource "aws_iam_role_policy" "deploy_legal_chat" {
  name   = "legal-chat"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy_legal_chat.json
}
