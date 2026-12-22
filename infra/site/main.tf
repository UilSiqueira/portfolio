# The public site: the landing page and the two explained replays (ADR-0015, ADR-0016),
# static files in a private S3 bucket behind CloudFront's default domain. No server, no
# domain: within CloudFront's always-free tier (1 TB and 10 million requests a month).
#
#   /                 landing page (site/)
#   /ai, /systems     the same page, focused on one track
#   /demos/kafka/     the Kafka replay (projects/payments-kafka/src/payments/web/kafka/)
#   /demos/redis/     the Redis replay (projects/redis-cluster/src/rcluster/web/redis/)
#   /config.json      the chat's and the agent's addresses and the contact, written here
#
# The chat and the agent stay on their Lambda function URLs (infra/legal-chat,
# infra/ops-agent); the landing links to them.
#
# Abuse: past the free tier, requests and data are billed. The Budget alerts and cost
# anomaly detection (infra/bootstrap/budget.tf) catch a spike; a CloudWatch alarm on the
# request count is not possible here (CloudFront's metrics live in us-east-1, where the
# organization denies alarms and SNS). Emergency stop, in one step: emergency-stop.sh.

locals {
  name   = "portfolio-site"
  bucket = "portfolio-site-${var.account_id}-${var.region}"
  root   = "${path.module}/../.."

  # Each served path and the file behind it. Tests, package.json and the like stay out.
  sources = {
    "" = {
      dir   = "${local.root}/site"
      files = ["index.html", "404.html", "site.css", "site.js", "content.js", "theme.js"]
    }
    "demos/kafka/" = {
      dir   = "${local.root}/projects/payments-kafka/src/payments/web/kafka"
      files = ["index.html", "demo.css", "demo.js", "model.js", "sample-run.json", "theme.js"]
    }
    "demos/redis/" = {
      dir   = "${local.root}/projects/redis-cluster/src/rcluster/web/redis"
      files = ["index.html", "demo.css", "demo.js", "model.js", "sample-run.json", "theme.js"]
    }
  }
  files = merge([
    for prefix, source in local.sources : {
      for file in source.files : "${prefix}${file}" => "${source.dir}/${file}"
    }
  ]...)
  types = {
    html = "text/html; charset=utf-8"
    css  = "text/css; charset=utf-8"
    js   = "text/javascript; charset=utf-8"
    json = "application/json"
  }
}

# --- Bucket: private, readable only by this distribution --------------------------------

#trivy:ignore:AVD-AWS-0089 Access logs would need a second bucket; the content is public and rebuilt from git on every deploy.
resource "aws_s3_bucket" "site" {
  bucket        = local.bucket
  force_destroy = true # only copies of files in git live here
}

resource "aws_s3_bucket_ownership_controls" "site" {
  bucket = aws_s3_bucket.site.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

#trivy:ignore:AVD-AWS-0132 SSE-S3 is enough for public pages; a customer-managed KMS key costs US$ 1/month (ADR-0001).
resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

data "aws_iam_policy_document" "site" {
  statement {
    sid       = "CloudFrontReads"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }

  statement {
    sid       = "HttpsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.site.arn, "${aws_s3_bucket.site.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket     = aws_s3_bucket.site.id
  policy     = data.aws_iam_policy_document.site.json
  depends_on = [aws_s3_bucket_public_access_block.site]
}

# --- Files -----------------------------------------------------------------------------

resource "aws_s3_object" "file" {
  for_each = local.files

  bucket        = aws_s3_bucket.site.id
  key           = each.key
  source        = each.value
  source_hash   = filemd5(each.value)
  content_type  = local.types[regex("[^.]+$", each.key)]
  cache_control = "public, max-age=${var.cache_seconds}"
}

# The chat's and the agent's addresses and the public contact, for the landing page's links. All are
# sensitive values here, so none shows in the plan in the CI logs (which become public
# with the repository); on the page they are public by design.
data "terraform_remote_state" "chat" {
  backend = "s3"

  config = {
    bucket = "portfolio-tfstate-${var.account_id}-${var.region}"
    key    = "projects/legal-chat/terraform.tfstate"
    region = var.region
  }
}

data "terraform_remote_state" "agent" {
  backend = "s3"

  config = {
    bucket = "portfolio-tfstate-${var.account_id}-${var.region}"
    key    = "projects/ops-agent/terraform.tfstate"
    region = var.region
  }
}

data "aws_ssm_parameter" "contact" {
  name = var.contact_parameter
}

resource "aws_s3_object" "config" {
  bucket = aws_s3_bucket.site.id
  key    = "config.json"
  content = sensitive(jsonencode({
    chat_url  = data.terraform_remote_state.chat.outputs.url
    agent_url = data.terraform_remote_state.agent.outputs.url
    contact   = data.aws_ssm_parameter.contact.value
  }))
  content_type  = local.types.json
  cache_control = "public, max-age=${var.cache_seconds}"
}

# --- CloudFront --------------------------------------------------------------------------

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = local.name
  description                       = "CloudFront reads the site bucket, signed (SigV4)."
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# Clean addresses: "/demos/kafka/" serves its index.html, "/demos/kafka" redirects there,
# and "/ai" and "/systems" serve the landing page, which reads the path.
resource "aws_cloudfront_function" "paths" {
  name    = "${local.name}-paths"
  runtime = "cloudfront-js-2.0"
  comment = "Directory indexes, trailing slashes and the track paths."
  publish = true
  code    = file("${path.module}/paths.js")
}

resource "aws_cloudfront_response_headers_policy" "site" {
  name    = "${local.name}-security"
  comment = "Security headers for the static site."

  security_headers_config {
    content_security_policy {
      # The pages load only their own scripts, styles and JSON; the chat is a plain link.
      content_security_policy = join("; ", [
        "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data:",
        "connect-src 'self'", "font-src 'self'", "object-src 'none'", "base-uri 'none'",
        "form-action 'none'", "frame-ancestors 'none'", "upgrade-insecure-requests",
      ])
      override = true
    }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = false
      preload                    = false
      override                   = true
    }
    content_type_options {
      override = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
  }

  custom_headers_config {
    items {
      header   = "Permissions-Policy"
      value    = "camera=(), microphone=(), geolocation=(), payment=()"
      override = true
    }
  }
}

#trivy:ignore:AVD-AWS-0010 Access logs would need a logging bucket; CloudFront's free usage reports are enough here.
#trivy:ignore:AVD-AWS-0011 AWS WAF costs at least US$ 5 a month, most of the budget (ADR-0016); static files and CloudFront's built-in DDoS protection.
#trivy:ignore:AVD-AWS-0013 The default *.cloudfront.net certificate cannot set a minimum TLS version; TLS 1.2 comes with a domain (ADR-0016).
resource "aws_cloudfront_distribution" "site" {
  enabled             = var.enabled
  comment             = "Portfolio: landing page and explained replays." # emergency-stop.sh finds it by this
  default_root_object = "index.html"
  http_version        = "http2and3"
  is_ipv6_enabled     = true
  price_class         = "PriceClass_100" # North America and Europe edges: the cheapest class

  origin {
    origin_id                = "site"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" # managed CachingOptimized: honors max-age
    response_headers_policy_id = aws_cloudfront_response_headers_policy.site.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.paths.arn
    }
  }

  # A missing file is a 403 from a private bucket: show the 404 page instead.
  custom_error_response {
    error_code            = 403
    response_code         = 404
    response_page_path    = "/404.html"
    error_caching_min_ttl = 60
  }

  custom_error_response {
    error_code            = 404
    response_code         = 404
    response_page_path    = "/404.html"
    error_caching_min_ttl = 60
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }
}
