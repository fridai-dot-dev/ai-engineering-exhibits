# Workload Identity Federation — GitHub Actions ↔ GCP authentication.
#
# Replaces a stored service account key JSON with a short-lived credential
# exchange: GitHub's OIDC token proves the deploying identity; GCP issues a
# temporary access token scoped to this repo only.
#
# After `terraform apply`, paste two outputs into GitHub Actions secrets:
#   GCP_WORKLOAD_IDENTITY_PROVIDER  ←  output.wif_provider
#   GCP_SERVICE_ACCOUNT_EMAIL       ←  output.ci_sa_email

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github-actions"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-provider"
  display_name                       = "GitHub OIDC"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.actor"      = "assertion.actor"
    "attribute.repository" = "assertion.repository"
  }

  # Tokens from any other repo cannot use this provider
  attribute_condition = "assertion.repository == '${var.github_repo}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

# CI service account — impersonated by GitHub Actions during deployments
resource "google_service_account" "ci" {
  account_id   = "app-ci"
  display_name = "App CI/CD"
  description  = "Impersonated by GitHub Actions via WIF — no long-lived key"
}

# Allow any workflow from this repo to impersonate the CI SA
resource "google_service_account_iam_member" "github_wif" {
  service_account_id = google_service_account.ci.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repo}"
}

# IAM roles for the CI service account
resource "google_project_iam_member" "ci_artifact_registry_writer" {
  project = var.gcp_project
  role    = "roles/artifactregistry.writer"
  member  = "serviceAccount:${google_service_account.ci.email}"
}

resource "google_project_iam_member" "ci_run_admin" {
  project = var.gcp_project
  role    = "roles/run.admin"
  member  = "serviceAccount:${google_service_account.ci.email}"
}

# Needed so CI SA can deploy Cloud Run services that run as their own SA
resource "google_project_iam_member" "ci_sa_user" {
  project = var.gcp_project
  role    = "roles/iam.serviceAccountUser"
  member  = "serviceAccount:${google_service_account.ci.email}"
}
