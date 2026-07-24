# Secret Manager placeholders — resources only, no values.
# Populate with: make secrets-sync (reads from .env.local)
# Secret values are never stored in Terraform state.

locals {
  secret_slugs = [
    "supabase-url",
    "supabase-anon-key",
    "supabase-service-key",
    "supabase-db-url",
    "gemini-api-key",
    "telegram-bot-token",
    "telegram-webhook-secret",
    "apify-token",
    "cloudflare-token",
    "sentry-dsn-api",
    "sentry-dsn-worker",
    "sentry-dsn-web",
  ]

  envs = ["prod", "staging"]

  all_secrets = toset([
    for pair in setproduct(local.envs, local.secret_slugs) : "app-${pair[0]}-${pair[1]}"
  ])
}

resource "google_secret_manager_secret" "app" {
  for_each = local.all_secrets

  secret_id  = each.key
  depends_on = [google_project_service.apis]

  replication {
    auto {}
  }
}
