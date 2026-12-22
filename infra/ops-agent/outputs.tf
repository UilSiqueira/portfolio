output "url" {
  description = "Public URL of the agent's page: read it with `output -raw url`."
  value       = aws_lambda_function_url.agent.function_url
  # Kept out of the CI logs, which are public with the repository.
  sensitive = true
}

output "function_name" {
  description = "Lambda name, for logs and the emergency stop."
  value       = aws_lambda_function.agent.function_name
}

output "table_name" {
  description = "The agent's table, read by the author's panel for the daily counters."
  value       = aws_dynamodb_table.agent.name
}
