resource "google_pubsub_topic" "ingestion_jobs" {
  name       = "app-ingestion-jobs"
  depends_on = [google_project_service.apis]

  message_retention_duration = "604800s" # 7 days
}

resource "google_pubsub_topic" "ingestion_dlq" {
  name       = "app-ingestion-dlq"
  depends_on = [google_project_service.apis]

  message_retention_duration = "604800s"
}

resource "google_pubsub_subscription" "worker" {
  name  = "app-worker-sub"
  topic = google_pubsub_topic.ingestion_jobs.name

  ack_deadline_seconds       = 300
  message_retention_duration = "604800s"

  push_config {
    push_endpoint = "${data.google_cloud_run_service.worker.status[0].url}/pubsub/push"
    oidc_token {
      service_account_email = google_service_account.worker.email
    }
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.ingestion_dlq.id
    max_delivery_attempts = 5
  }

  depends_on = [
    google_pubsub_topic.ingestion_dlq,
    google_cloud_run_service_iam_member.worker_invoker,
  ]
}

# Allow Pub/Sub to write to the DLQ
resource "google_pubsub_topic_iam_member" "dlq_publisher" {
  topic  = google_pubsub_topic.ingestion_dlq.name
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

data "google_project" "current" {}

# NOTE: the worker Cloud Run *service* must already be deployed (by CI, or the
# bootstrap `gcloud run services replace`) before this is read — the push
# subscription below interpolates its URL. Terraform does not manage the
# service itself, so a from-zero `terraform apply` requires the deploy first.
data "google_cloud_run_service" "worker" {
  name     = "app-worker"
  location = "europe-west1"
}

# Grant the worker SA run.invoker so the OIDC push token (minted as this SA)
# is permitted to invoke the worker service.
resource "google_cloud_run_service_iam_member" "worker_invoker" {
  location = "europe-west1"
  service  = "app-worker"
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.worker.email}"
}

# Let the Pub/Sub service agent mint OIDC tokens as the worker SA
resource "google_service_account_iam_member" "pubsub_token_creator" {
  service_account_id = google_service_account.worker.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}
