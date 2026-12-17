variable "region" {
  description = "AWS Region of the project (the bucket's Region; CloudFront is global)."
  type        = string
  default     = "us-east-2"
}

variable "account_id" {
  description = "The only AWS account this stack may touch (kept in terraform.tfvars, not in git)."
  type        = string
}

variable "contact_parameter" {
  description = "SSM parameter (managed by infra/bootstrap) with the public contact shown on the landing page."
  type        = string
  default     = "/portfolio/legal-chat/contact-email"
}

variable "cache_seconds" {
  description = "How long browsers and CloudFront keep a page. The files have no content hash in their names, so a deploy shows within this time."
  type        = number
  default     = 300
}

variable "enabled" {
  description = "Serve the site. false keeps it off across deploys (after emergency-stop.sh)."
  type        = bool
  default     = true
}
