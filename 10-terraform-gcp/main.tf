terraform {
  required_version = ">= 1.5"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 4.0"
    }
  }

  # Phase 1: local state. Migrate to GCS before team collaboration.
  # To migrate, create a GCS bucket for remote state and uncomment the
  # backend block below:
  # backend "gcs" {
  #   bucket = "example-project-terraform-state"
  #   prefix = "terraform/state"
  # }
}

provider "google" {
  project = var.gcp_project
  region  = var.gcp_region
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token
}

# Enable required GCP APIs
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "pubsub.googleapis.com",
    "secretmanager.googleapis.com",
    "artifactregistry.googleapis.com",
    "iam.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iamcredentials.googleapis.com",
  ])

  service            = each.key
  disable_on_destroy = false
}

# Artifact Registry — Docker image repository
resource "google_artifact_registry_repository" "app" {
  location      = var.gcp_region
  repository_id = "app"
  format        = "DOCKER"

  depends_on = [google_project_service.apis]
}
