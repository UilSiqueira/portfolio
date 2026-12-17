# What the deploy pipeline may do to the site stack (infra/site): the landing page and the
# explained replays, static files in a private bucket behind CloudFront (ADR-0016).
#
# - S3: only the bucket named portfolio-site-*, and its objects.
# - CloudFront: distributions, origin access controls and response headers policies have
#   generated ids, so those are allowed account-wide; this account has no other CloudFront
#   resources. The function is limited to portfolio-site*.
# - No IAM: the stack creates no role.

locals {
  site = {
    bucket   = "arn:aws:s3:::portfolio-site-${var.account_id}-${var.region}"
    cf       = "arn:aws:cloudfront::${var.account_id}"
    function = "arn:aws:cloudfront::${var.account_id}:function/portfolio-site*"
  }
}

data "aws_iam_policy_document" "deploy_site" {
  statement {
    sid = "SiteBucket"
    actions = [
      "s3:CreateBucket",
      "s3:DeleteBucket",
      "s3:GetBucket*",
      "s3:GetAccelerateConfiguration",
      "s3:GetEncryptionConfiguration",
      "s3:GetLifecycleConfiguration",
      "s3:GetReplicationConfiguration",
      "s3:ListBucket",
      "s3:PutBucketOwnershipControls",
      "s3:PutBucketPolicy",
      "s3:DeleteBucketPolicy",
      "s3:PutBucketPublicAccessBlock",
      "s3:PutBucketTagging",
      "s3:PutEncryptionConfiguration",
    ]
    resources = [local.site.bucket]
  }

  statement {
    sid = "SiteObjects"
    actions = [
      "s3:GetObject",
      "s3:GetObjectTagging",
      "s3:PutObject",
      "s3:PutObjectTagging",
      "s3:DeleteObject",
      "s3:DeleteObjectTagging",
    ]
    resources = ["${local.site.bucket}/*"]
  }

  statement {
    sid = "Distribution"
    actions = [
      "cloudfront:CreateDistribution",
      "cloudfront:GetDistribution",
      "cloudfront:GetDistributionConfig",
      "cloudfront:UpdateDistribution",
      "cloudfront:DeleteDistribution",
      "cloudfront:TagResource",
      "cloudfront:UntagResource",
      "cloudfront:ListTagsForResource",
    ]
    resources = ["${local.site.cf}:distribution/*"]
  }

  statement {
    sid = "OriginAccessControl"
    actions = [
      "cloudfront:CreateOriginAccessControl",
      "cloudfront:GetOriginAccessControl",
      "cloudfront:GetOriginAccessControlConfig",
      "cloudfront:UpdateOriginAccessControl",
      "cloudfront:DeleteOriginAccessControl",
    ]
    resources = ["${local.site.cf}:origin-access-control/*"]
  }

  statement {
    sid = "SecurityHeaders"
    actions = [
      "cloudfront:CreateResponseHeadersPolicy",
      "cloudfront:GetResponseHeadersPolicy",
      "cloudfront:GetResponseHeadersPolicyConfig",
      "cloudfront:UpdateResponseHeadersPolicy",
      "cloudfront:DeleteResponseHeadersPolicy",
    ]
    resources = ["${local.site.cf}:response-headers-policy/*"]
  }

  statement {
    sid = "PathsFunction"
    actions = [
      "cloudfront:CreateFunction",
      "cloudfront:DescribeFunction",
      "cloudfront:GetFunction",
      "cloudfront:UpdateFunction",
      "cloudfront:PublishFunction",
      "cloudfront:DeleteFunction",
      # the provider's default tags go on the function at creation
      "cloudfront:TagResource",
      "cloudfront:UntagResource",
      "cloudfront:ListTagsForResource",
    ]
    resources = [local.site.function]
  }

  # The distribution uses the managed CachingOptimized policy; reading it is enough.
  statement {
    sid       = "ManagedCachePolicy"
    actions   = ["cloudfront:GetCachePolicy"]
    resources = ["${local.site.cf}:cache-policy/*"]
  }
}

resource "aws_iam_role_policy" "deploy_site" {
  name   = "site"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy_site.json
}
