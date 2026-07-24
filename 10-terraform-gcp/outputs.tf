output "wif_provider" {
  description = "WIF provider resource name → paste as GCP_WORKLOAD_IDENTITY_PROVIDER in GitHub Actions secrets"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "ci_sa_email" {
  description = "CI service account email → paste as GCP_SERVICE_ACCOUNT_EMAIL in GitHub Actions secrets"
  value       = google_service_account.ci.email
}

output "artifact_registry_url" {
  description = "Docker image base URL for this project"
  value       = "${var.gcp_region}-docker.pkg.dev/${var.gcp_project}/app"
}

output "api_sa_email" {
  description = "API runtime service account — used in infra/cloudrun/api.yaml"
  value       = google_service_account.api.email
}

output "worker_sa_email" {
  description = "Worker runtime service account — used in infra/cloudrun/worker.yaml"
  value       = google_service_account.worker.email
}
