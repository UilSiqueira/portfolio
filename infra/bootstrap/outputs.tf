output "state_bucket" {
  description = "Bucket for every stack's Terraform state."
  value       = aws_s3_bucket.state.bucket
}

output "plan_role_arn" {
  description = "Role for read-only terraform plan in GitHub Actions."
  value       = aws_iam_role.plan.arn
}

output "deploy_role_arn" {
  description = "Role for apply and deploy from main in GitHub Actions."
  value       = aws_iam_role.deploy.arn
}

output "legal_chat_boundary_arn" {
  description = "Permissions boundary the legal chat Lambda role must carry."
  value       = aws_iam_policy.legal_chat_boundary.arn
}
