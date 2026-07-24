variable "gcp_project" {
  description = "GCP project ID"
  type        = string
  default     = "example-project"
}

variable "gcp_region" {
  description = "GCP region for all resources"
  type        = string
  default     = "europe-west1"
}

variable "github_repo" {
  description = "GitHub repo in owner/name format — used to scope WIF trust"
  type        = string
  default     = "your-org/example-project"
}

variable "cloudflare_api_token" {
  description = "Cloudflare API token (Zone:DNS:Edit + Workers:Edit on the product domain)"
  type        = string
  sensitive   = true
}

variable "cloudflare_zone_id" {
  description = "Cloudflare zone ID for the product domain (from Cloudflare dashboard → Overview)"
  type        = string
}
