variable "region" {
  description = "AWS Region of the project."
  type        = string
  default     = "us-east-2"
}

variable "account_id" {
  description = "The only AWS account this stack may touch (kept in terraform.tfvars, not in git)."
  type        = string
}

variable "package" {
  description = "Lambda zip built by `make package` in projects/ops-agent."
  type        = string
  default     = "../../projects/ops-agent/build/lambda.zip"
}

variable "memory_mb" {
  description = "Lambda memory; CPU scales with it. The function mostly waits on the model."
  type        = number
  default     = 256
}

variable "reserved_concurrency" {
  description = "Most concurrent runs; the function URL then takes at most 10x this many requests per second. 0 stops the page."
  type        = number
  default     = 3
}

variable "log_retention_days" {
  description = "CloudWatch retention of the per-turn lines (no message text, no IP)."
  type        = number
  default     = 14
}

variable "contact_parameter" {
  description = "SSM parameter (managed by infra/bootstrap) with the contact shown on the page."
  type        = string
  default     = "/portfolio/legal-chat/contact-email"
}

variable "signing_key_parameter" {
  description = "SSM SecureString with the key that signs the session and the history and keys the per-IP counters. Created by the author (README.md)."
  type        = string
  default     = "/portfolio/ops-agent/signing-key"
}

variable "model" {
  description = "The agent's model, by the app's name (agent/bedrock.py), chosen by the bake-off (ADR-0024). Empty: recordings only. Needs the bootstrap that allows it (ops_agent_models)."
  type        = string
  default     = "gpt-oss-120b"

  validation {
    condition     = contains(["", "gpt-oss-120b"], var.model)
    error_message = "Empty or gpt-oss-120b; another model needs its id in main.tf and in the bootstrap's ceiling."
  }
}

variable "messages_per_ip" {
  description = "Messages to the agent per visitor (an HMAC of the IP) per UTC day (ADR-0025)."
  type        = number
  default     = 10

  validation {
    condition     = var.messages_per_ip >= 0 && floor(var.messages_per_ip) == var.messages_per_ip
    error_message = "A whole number, zero or more."
  }
}

variable "daily_cap_usd" {
  description = "Most model spend per UTC day across all visitors (ADR-0025). At about US$ 0.0008 a case (ADR-0024), US$ 0.10 is over a hundred cases."
  type        = number
  default     = 0.10

  validation {
    condition     = var.daily_cap_usd >= 0 && var.daily_cap_usd <= 1
    error_message = "Between 0 and 1 US$ a day; more needs a new decision (ADR-0001)."
  }
}
