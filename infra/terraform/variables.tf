variable "project_id" {
  type        = string
  description = "GCP project id."
}

variable "region" {
  type        = string
  default     = "asia-southeast1" # Singapore — nearest region to Vietnam
  description = "Region for every regional resource. Keep the data close to the users, both for latency and because data residency is easier to argue about when it has not moved."
}

variable "environment" {
  type        = string
  description = "local, staging or production. Drives HA, backups and deletion protection."

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "image_tag" {
  type        = string
  description = "Container image tag to deploy. The git SHA, never 'latest' — 'latest' makes a rollback ambiguous and a rollout unreproducible."

  validation {
    condition     = var.image_tag != "latest"
    error_message = "Refusing to deploy 'latest'. Use an immutable tag, normally the git SHA."
  }
}

variable "db_tier" {
  type        = string
  default     = "db-custom-2-7680"
  description = "Cloud SQL machine type."
}

variable "redis_memory_gb" {
  type        = number
  default     = 1
  description = "Memorystore size. Holds rate-limit buckets, budget counters and pub/sub fan-out — all small and all short-lived."
}

variable "model_provider" {
  type        = string
  default     = "gemini"
  description = "Which provider serves traffic. An operational choice, changeable without a code deploy."

  validation {
    condition     = contains(["gemini", "openai"], var.model_provider)
    error_message = "model_provider must be gemini or openai."
  }
}

variable "oidc_issuer" {
  type        = string
  description = "OIDC issuer URL."
}

variable "oidc_audience" {
  type        = string
  description = "Expected audience claim. A signature-valid token minted for another application is still not a token for this one."
}

variable "oidc_jwks_url" {
  type        = string
  description = "JWKS endpoint for signature verification."
}
