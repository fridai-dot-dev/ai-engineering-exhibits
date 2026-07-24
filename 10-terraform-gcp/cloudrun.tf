# Runtime service accounts — separate from the CI SA.
# These SAs run inside Cloud Run containers and need Secret Manager + Pub/Sub access.

resource "google_service_account" "api" {
  account_id   = "app-api"
  display_name = "API Runtime"
}

resource "google_service_account" "worker" {
  account_id   = "app-worker"
  display_name = "Worker Runtime"
}

# API SA — read secrets, publish to Pub/Sub
resource "google_project_iam_member" "api_secret_accessor" {
  project = var.gcp_project
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "api_pubsub_publisher" {
  project = var.gcp_project
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.api.email}"
}

# Worker SA — read secrets, consume from Pub/Sub
resource "google_project_iam_member" "worker_secret_accessor" {
  project = var.gcp_project
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_project_iam_member" "worker_pubsub_subscriber" {
  project = var.gcp_project
  role    = "roles/pubsub.subscriber"
  member  = "serviceAccount:${google_service_account.worker.email}"
}
