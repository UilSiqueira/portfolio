output "url" {
  description = "The site's address (CloudFront's default domain)."
  value       = "https://${aws_cloudfront_distribution.site.domain_name}/"
}

output "bucket" {
  description = "The bucket behind it."
  value       = aws_s3_bucket.site.id
}
