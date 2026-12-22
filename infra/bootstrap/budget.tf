# Monthly cost alarm for the whole account (section 1 of PLAN.md).
#
# - The account sits in an AWS-managed organization and cannot activate cost allocation
#   tags ("Linked account doesn't have access"), so the budget cannot filter by the
#   project=portfolio tag: it covers the whole account.
# - Credits are excluded. With the default (include_credit = true) the US$ 140 of Free
#   plan credits would cancel the spend and no alert would fire until they ran out.
resource "aws_budgets_budget" "monthly" {
  name         = "portfolio-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_types {
    include_credit = false
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}

# --- Kill switch (ADR-0006) ---------------------------------------------------------------
# Activating advanced features (2026-12-08) removed the account's spend limit for good. This
# replaces its "stop" part for the cost that can grow with traffic, model tokens: when actual
# spend passes 100% of the budget, AWS Budgets attaches a policy that denies Bedrock and
# Claude Platform on AWS (ADR-0017) to the app roles. Claude Platform on AWS is billed
# through AWS Marketplace, monthly in arrears; its own stop is the spend limit set in the
# Claude Console. Nothing else is touched, so the pages stay up and answer with their fallback.
# The action is not reversed at the start of the month: after checking what happened,
# reverse it in the Budgets console (Actions tab) or detach the policy.

resource "aws_iam_policy" "bedrock_kill_switch" {
  name        = "portfolio-bedrock-kill-switch"
  description = "Denies Bedrock and Claude Platform on AWS model calls. Attached by AWS Budgets when the budget is exceeded."
  policy      = data.aws_iam_policy_document.bedrock_kill_switch.json
}

data "aws_iam_policy_document" "bedrock_kill_switch" {
  statement {
    sid    = "DenyModelCalls"
    effect = "Deny"
    actions = [
      "bedrock:InvokeModel*",
      "bedrock:Converse*",
      "bedrock:ApplyGuardrail",
      "aws-external-anthropic:CreateInference",
    ]
    resources = ["*"]
  }
}

# Roles the switch applies to. A role must exist before it is listed here: the legal chat's
# is created by infra/legal-chat, the ops agent's by infra/ops-agent (since 2026-12-22).
locals {
  kill_switch_roles = ["portfolio-legal-chat", "portfolio-ops-agent"]
}

resource "aws_iam_role" "budget_action" {
  name               = "portfolio-budget-action"
  description        = "Assumed by AWS Budgets to attach the Bedrock kill switch."
  assume_role_policy = data.aws_iam_policy_document.budget_action_assume.json
}

data "aws_iam_policy_document" "budget_action_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

# Only the kill switch, only on the listed roles.
resource "aws_iam_role_policy" "budget_action" {
  name   = "attach-kill-switch"
  role   = aws_iam_role.budget_action.id
  policy = data.aws_iam_policy_document.budget_action.json
}

data "aws_iam_policy_document" "budget_action" {
  statement {
    actions   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
    resources = [for r in local.kill_switch_roles : "arn:aws:iam::${var.account_id}:role/${r}"]
    condition {
      test     = "ArnEquals"
      variable = "iam:PolicyARN"
      values   = [aws_iam_policy.bedrock_kill_switch.arn]
    }
  }
}

resource "aws_budgets_budget_action" "bedrock_kill_switch" {
  budget_name        = aws_budgets_budget.monthly.name
  action_type        = "APPLY_IAM_POLICY"
  approval_model     = "AUTOMATIC"
  notification_type  = "ACTUAL"
  execution_role_arn = aws_iam_role.budget_action.arn

  action_threshold {
    action_threshold_type  = "PERCENTAGE"
    action_threshold_value = 100
  }

  definition {
    iam_action_definition {
      policy_arn = aws_iam_policy.bedrock_kill_switch.arn
      roles      = local.kill_switch_roles
    }
  }

  subscriber {
    address           = var.alert_email
    subscription_type = "EMAIL"
  }
}

# --- Cost anomaly detection ----------------------------------------------------------------
# Free. A daily email when a service's spend is at least US$ 5 above its usual pattern: catches
# a runaway long before the monthly budget does.

resource "aws_ce_anomaly_monitor" "services" {
  name              = "portfolio-services"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"
}

resource "aws_ce_anomaly_subscription" "daily" {
  name             = "portfolio-anomalies"
  frequency        = "DAILY"
  monitor_arn_list = [aws_ce_anomaly_monitor.services.arn]

  subscriber {
    type    = "EMAIL"
    address = var.alert_email
  }

  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = ["5"]
    }
  }
}
