output "url" {
  description = "Public URL of the preview (not announced): read it with `output -raw url`."
  value       = aws_lambda_function_url.chat.function_url
  # Kept out of the CI logs, which become public with the repository.
  sensitive = true
}

output "function_name" {
  description = "Lambda name, for logs and the emergency stop."
  value       = aws_lambda_function.chat.function_name
}
