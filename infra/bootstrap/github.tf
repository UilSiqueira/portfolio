# GitHub Actions identities through OIDC: no access keys anywhere.
#
#   portfolio-gha-plan    read-only; trusted by pull requests and by main
#   portfolio-gha-deploy  read/write; trusted only by workflows running on main
#
# The repository uses GitHub's immutable OIDC subject ("repo:<owner>@<id>/<repo>@<id>:..."),
# so a deleted and recreated repository, or a renamed owner, cannot assume these roles.
# Service permissions are added here, next to the stack that needs them, when it exists:
# the pipelines can never grant themselves more.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
  # No thumbprint: for GitHub, IAM validates against its own trusted root CAs.
}

locals {
  oidc_subject = "repo:${var.github_owner}@${var.github_owner_id}/${var.github_repo}@${var.github_repo_id}"
  oidc_host    = "token.actions.githubusercontent.com"
  # The state keys of the stacks the pipelines manage (bootstrap stays manual).
  pipeline_state_prefixes = ["projects/"]
}

data "aws_iam_policy_document" "trust" {
  for_each = {
    plan   = ["${local.oidc_subject}:pull_request", "${local.oidc_subject}:ref:refs/heads/main"]
    deploy = ["${local.oidc_subject}:ref:refs/heads/main"]
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = each.value
    }
  }
}

resource "aws_iam_role" "plan" {
  name                 = "portfolio-gha-plan"
  description          = "GitHub Actions (portfolio): read-only terraform plan."
  assume_role_policy   = data.aws_iam_policy_document.trust["plan"].json
  max_session_duration = 3600
}

resource "aws_iam_role" "deploy" {
  name                 = "portfolio-gha-deploy"
  description          = "GitHub Actions (portfolio): apply and deploy from main."
  assume_role_policy   = data.aws_iam_policy_document.trust["deploy"].json
  max_session_duration = 3600
}

# State access: plan reads (it runs with -lock=false); deploy also writes and releases locks.
data "aws_iam_policy_document" "plan_state" {
  statement {
    sid       = "ListPipelineState"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = [for p in local.pipeline_state_prefixes : "${p}*"]
    }
  }

  statement {
    sid       = "ReadPipelineState"
    actions   = ["s3:GetObject"]
    resources = [for p in local.pipeline_state_prefixes : "${aws_s3_bucket.state.arn}/${p}*"]
  }
}

data "aws_iam_policy_document" "deploy_state" {
  source_policy_documents = [data.aws_iam_policy_document.plan_state.json]

  statement {
    sid       = "WritePipelineState"
    actions   = ["s3:PutObject"]
    resources = [for p in local.pipeline_state_prefixes : "${aws_s3_bucket.state.arn}/${p}*"]
  }

  statement {
    sid       = "ReleasePipelineLock"
    actions   = ["s3:DeleteObject"]
    resources = [for p in local.pipeline_state_prefixes : "${aws_s3_bucket.state.arn}/${p}*.tflock"]
  }
}

resource "aws_iam_role_policy" "plan_state" {
  name   = "terraform-state"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan_state.json
}

resource "aws_iam_role_policy" "deploy_state" {
  name   = "terraform-state"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy_state.json
}
