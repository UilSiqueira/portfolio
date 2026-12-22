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
  description = "Lambda zip built by `make package` in projects/legal-chat."
  type        = string
  default     = "../../projects/legal-chat/build/lambda.zip"
}

variable "memory_mb" {
  description = "Lambda memory; CPU scales with it. Ranking ~180 vectors needs little."
  type        = number
  default     = 512
}

variable "reserved_concurrency" {
  description = "Most concurrent runs; the function URL then takes at most 10x this many requests per second. 0 stops the chat."
  type        = number
  default     = 3
}

variable "log_retention_days" {
  description = "CloudWatch retention for the masked traces."
  type        = number
  default     = 14
}

variable "contact_parameter" {
  description = "SSM parameter (managed by infra/bootstrap) with the LGPD contact shown on the page."
  type        = string
  default     = "/portfolio/legal-chat/contact-email"
}

variable "quota_table" {
  description = "Create the counter table of the daily ceiling on model calls (needs the bootstrap that allows it; applied 2026-12-12)."
  type        = bool
  default     = true
}

variable "daily_model_calls" {
  description = "Most model calls per UTC day across all visitors; 0 means none. Set with the model's price when a model is switched on (answer_model)."
  type        = number
  default     = 200 # at most about US$ 0.30 a day: a check routed to DeepSeek is the dearest call (ADR-0021); about 50 questions a day for everyone, 10 per person (ADR-0022)

  validation {
    condition     = var.daily_model_calls >= 0 && floor(var.daily_model_calls) == var.daily_model_calls
    error_message = "A whole number, zero or more."
  }
}

variable "answer_model" {
  description = "Answer model, chosen by the answer eval (docs/evals/legal-chat-answers.md): a Bedrock model id served in this Region, such as openai.gpt-oss-120b-1:0 (ADR-0021) or deepseek.v3.2 (ADR-0018), or a bare Claude id through Claude Platform on AWS, such as claude-haiku-5-5 (ADR-0017). Empty: sources only. Needs the bootstrap that allows the model in the role's boundary."
  type        = string
  default     = "openai.gpt-oss-120b-1:0"

  validation {
    condition = var.answer_model == "" || can(regex("^claude-[a-z0-9-]+$", var.answer_model)) || (
      can(regex("^[a-z0-9-]+\\.[a-z0-9.:-]+$", var.answer_model)) && !startswith(var.answer_model, "us.")
    )
    error_message = "Empty, a bare Claude id (claude-haiku-5-5), or a Bedrock model id in this Region (deepseek.v3.2); no cross-Region profile."
  }
}

variable "grounding_check" {
  description = "Check every written answer's claims against the law texts with a second model call (ADR-0019); an unsupported claim shows the sources only. Bedrock answer models only. Each check takes one of daily_model_calls."
  type        = bool
  default     = true
}

variable "grounding_model" {
  description = "The model that checks (ADR-0019): a Bedrock model id in this Region, allowed by the bootstrap. Answers that say what the law does not say go to the answer model instead. Empty: the answer model checks every answer."
  type        = string
  default     = "openai.gpt-oss-120b-1:0"

  validation {
    condition     = var.grounding_model == "" || (can(regex("^[a-z0-9-]+\\.[a-z0-9.:-]+$", var.grounding_model)) && !startswith(var.grounding_model, "us."))
    error_message = "Empty, or a Bedrock model id in this Region (openai.gpt-oss-120b-1:0); no cross-Region profile."
  }
}

variable "careful_model" {
  description = "The model that checks the answers saying what the law does not say (grounding.ABSENCE, ADR-0019 update), a Bedrock model id in this Region allowed by the bootstrap. Empty: the answer model, when grounding_model is another model; no routing when it would be the checker itself."
  type        = string
  default     = "deepseek.v3.2"

  validation {
    condition     = var.careful_model == "" || (can(regex("^[a-z0-9-]+\\.[a-z0-9.:-]+$", var.careful_model)) && !startswith(var.careful_model, "us."))
    error_message = "Empty, or a Bedrock model id in this Region (deepseek.v3.2); no cross-Region profile."
  }
}

variable "claude_workspace_parameter" {
  description = "SSM parameter (managed by infra/bootstrap) with the Claude Platform on AWS workspace id."
  type        = string
  default     = "/portfolio/legal-chat/claude-workspace-id"
}

variable "streaming" {
  description = "Stream the answer to the page, each checked part as it is released (ADR-0020): the function URL in RESPONSE_STREAM mode and the function's own runtime client. False: buffered, as before."
  type        = bool
  default     = true
}

variable "access_flow" {
  description = "The access table and the author's panel (admin.tf), which signs in by a code sent to the author's address (ADR-0023). Needs the bootstrap that allows it, the hash key and the Gmail app password in SSM (access.tf)."
  type        = bool
  default     = true # switched on 2026-12-16, after the author's steps (access.tf)
}

variable "email_sign_in" {
  description = "The chat's sign-in by email, 10 questions per address (ADR-0022); needs access_flow. False (since 2026-12-22): the chat is open, with visitor_questions per visitor and day, within daily_model_calls."
  type        = bool
  default     = false
}

variable "visitor_questions" {
  description = "With email_sign_in false: questions per visitor (an HMAC of the day and the IP, never the IP) per UTC day that reach the model, before daily_model_calls. 0: sources only for everyone."
  type        = number
  default     = 10

  validation {
    condition     = var.visitor_questions >= 0 && floor(var.visitor_questions) == var.visitor_questions
    error_message = "A whole number, zero or more."
  }
}

variable "gmail_password_parameter" {
  description = "SSM SecureString with the Gmail app password of the sending account (ADR-0014), read by the Lambda at run time."
  type        = string
  default     = "/portfolio/access/gmail-app-password"
}

variable "hash_key_parameter" {
  description = "SSM SecureString with the key of the keyed hashes of the access flow (ADR-0022): IPs of the sign-up caps and addresses deleted by their owners. Created by the author."
  type        = string
  default     = "/portfolio/access/hash-key"
}

variable "admin_email_parameter" {
  description = "SSM parameter with the author's address, the only one the panel sends a sign-in code to (ADR-0023). Created by the author."
  type        = string
  default     = "/portfolio/access/admin-email"
}

variable "agent_table" {
  description = "The ops agent's table (infra/ops-agent), whose daily counters the author's panel reads (ADR-0023 update)."
  type        = string
  default     = "portfolio-ops-agent"
}
