# The daily ceiling on model calls (threat model T9, section 5): one item per UTC day with a
# conditional counter, taken before each call; the app never calls the model without it
# (projects/legal-chat/src/legal_chat/quota.py). On demand and a few writes a day: ~US$ 0.
# Behind var.quota_table until infra/bootstrap allows the table to the deploy role and the
# update to the Lambda's boundary.

resource "aws_dynamodb_table" "quota" {
  count        = var.quota_table ? 1 : 0
  name         = "${local.name}-quota"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  # Each day's item removes itself two days later.
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  # A counter that restarts every day: nothing to restore.
  point_in_time_recovery {
    enabled = false
  }
}

data "aws_iam_policy_document" "quota" {
  count = var.quota_table ? 1 : 0

  statement {
    actions   = ["dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.quota[0].arn]
  }
}

resource "aws_iam_role_policy" "quota" {
  count  = var.quota_table ? 1 : 0
  name   = "count-model-calls"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.quota[0].json
}
