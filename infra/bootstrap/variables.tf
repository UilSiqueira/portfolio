variable "region" {
  description = "The account's project Region (assigned at sign-up; it cannot change)."
  type        = string
  default     = "us-east-2"
}

variable "account_id" {
  description = "AWS account ID. Kept in the local terraform.tfvars, not in the repo."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be 12 digits."
  }
}

variable "github_owner" {
  description = "GitHub owner of the repository."
  type        = string
  default     = "UilSiqueira"
}

variable "github_owner_id" {
  description = "Numeric GitHub ID of the owner (immutable OIDC subjects: owner@id/repo@id)."
  type        = string
  default     = "81124844"
}

variable "github_repo" {
  description = "Repository whose workflows may assume the roles."
  type        = string
  default     = "portfolio"
}

variable "github_repo_id" {
  description = "Numeric GitHub ID of the repository: a recreated repo gets a new one."
  type        = string
  default     = "1500889553"
}

variable "alert_email" {
  description = "Where budget alerts go. Kept in the local terraform.tfvars, not in the repo."
  type        = string
  sensitive   = true
}

variable "budget_limit_usd" {
  description = "Monthly budget: alerts at 50%, 80% and 100% of actual cost and 100% forecast; kill switch (Bedrock and Claude) at 100%."
  type        = number
  default     = 20
}

variable "legal_chat_contact_email" {
  description = "LGPD contact shown on the legal chat page (SSM parameter). Kept in the local terraform.tfvars, not in the repo."
  type        = string
  sensitive   = true
}

variable "legal_chat_answer_models" {
  description = "Bedrock models the legal chat may answer or check answers with, in this Region, on demand (ADR-0018, ADR-0019). The stack picks them (answer_model, grounding_model); this is the ceiling."
  type        = list(string)
  default     = ["deepseek.v3.2", "openai.gpt-oss-120b-1:0"]

  validation {
    condition     = alltrue([for m in var.legal_chat_answer_models : can(regex("^[a-z0-9-]+\\.[a-z0-9.:-]+$", m)) && !startswith(m, "us.")])
    error_message = "Bedrock model ids served in this Region (deepseek.v3.2); no cross-Region profile."
  }
}

variable "ops_agent_models" {
  description = "Bedrock models the ops agent may call, in this Region, on demand (ADR-0024). The stack picks one; this is the ceiling."
  type        = list(string)
  default     = ["openai.gpt-oss-120b-1:0"]

  validation {
    condition     = alltrue([for m in var.ops_agent_models : can(regex("^[a-z0-9-]+\\.[a-z0-9.:-]+$", m)) && !startswith(m, "us.")])
    error_message = "Bedrock model ids served in this Region (openai.gpt-oss-120b-1:0); no cross-Region profile."
  }
}

variable "legal_chat_claude_workspace_id" {
  description = "Claude Platform on AWS workspace id (wrkspc_...) for the legal chat, from the Claude Console (ADR-0017). Empty: no parameter yet."
  type        = string
  default     = ""

  validation {
    condition     = var.legal_chat_claude_workspace_id == "" || can(regex("^wrkspc_[A-Za-z0-9]+$", var.legal_chat_claude_workspace_id))
    error_message = "A workspace id like wrkspc_01AbCd..., or empty."
  }
}
