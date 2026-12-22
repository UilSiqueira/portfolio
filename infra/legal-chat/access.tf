# The access flow (ADR-0022; projects/legal-chat/src/legal_chat/access.py): sign-in by
# email, 10 questions per address. One on-demand table, every item with a TTL: the
# address 7 days, a pending sign-in 15 minutes, a session 24 hours, the caps a day or
# two. A few reads and writes per visitor: ~US$ 0.
#
# Since 2026-12-22 the chat itself is open (var.email_sign_in false, ADR-0022 update): the
# table stays for the author's panel's sign-in (admin.tf), and the chat's old records
# expire with their TTL within 7 days. The chat's sign-in again needs email_sign_in = true.
#
# Before switching var.access_flow on (done 2026-12-16):
# - infra/bootstrap applied with the AccessRecords, AccessSecrets and AccessSecretsKey
#   statements of the boundary (a person applies it);
# - the hash key (IPs of the sign-up caps, deleted addresses) created in SSM, by the
#   author, without echoing it:
#     aws ssm put-parameter --profile portfolio --region us-east-2 --type SecureString \
#       --name /portfolio/access/hash-key --value "$(openssl rand -base64 32)"
# - the Gmail app password in SSM (/portfolio/access/gmail-app-password, ADR-0014) and
#   the account's IMAP setting tested (PLAN, section 1).

resource "aws_dynamodb_table" "access" {
  count        = var.access_flow ? 1 : 0
  name         = "${local.name}-access"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  # No backups: a restored copy would keep addresses past their 7 days.
  point_in_time_recovery {
    enabled = false
  }
}

data "aws_iam_policy_document" "access" {
  count = local.email_sign_in ? 1 : 0

  # Item by item, by key; no scans or queries (the author lists with `make who-tried`).
  statement {
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.access[0].arn]
  }

  statement {
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.gmail_password_parameter}",
      "arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.hash_key_parameter}",
    ]
  }

  # The SecureStrings are encrypted with the account's key for SSM; decrypted only
  # through SSM.
  statement {
    actions   = ["kms:Decrypt"]
    resources = ["arn:aws:kms:${var.region}:${var.account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "access" {
  count  = local.email_sign_in ? 1 : 0
  name   = "access-flow"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.access[0].json
}

# The open chat (var.email_sign_in false; ADR-0022, updated 2026-12-22): 10 questions per
# visitor and day, counted in the quota table under an HMAC of the day and the IP
# (quota.VisitorQuota). The counter's write is in quota.tf; here, the key of the HMAC.
locals {
  email_sign_in = var.access_flow && var.email_sign_in
  visitor_quota = !local.email_sign_in && var.quota_table
}

data "aws_iam_policy_document" "visitor_quota" {
  count = local.visitor_quota ? 1 : 0

  statement {
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${var.account_id}:parameter${var.hash_key_parameter}"]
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
}

resource "aws_iam_role_policy" "visitor_quota" {
  count  = local.visitor_quota ? 1 : 0
  name   = "visitor-quota"
  role   = aws_iam_role.chat.id
  policy = data.aws_iam_policy_document.visitor_quota[0].json
}
