# DNS records for the product domain (example.com below — replace with the real domain).
# var.cloudflare_zone_id — find at Cloudflare dashboard → the zone → Overview → right sidebar.

# API subdomain → Cloud Run custom domain mapping.
# After Cloud Run domain mapping is created via gcloud, the CNAME target appears in
# `gcloud run domain-mappings describe --domain api.example.com --region europe-west1`.
resource "cloudflare_record" "api" {
  zone_id = var.cloudflare_zone_id
  name    = "api"
  type    = "CNAME"
  content = "ghs.googlehosted.com"
  proxied = false # Cloud Run TLS termination, not Cloudflare proxy
}

# Email ingestion — Cloudflare Email Routing adds MX records to the zone root automatically.
# Email addresses are <token>@example.com (not a subdomain — see DECISIONS.md D13).
# The originally planned subdomain-based inbound address was dropped: Cloudflare Email Routing
# configures MX at the zone root only, and a CNAME on a subdomain would conflict with MX records.
# MX records (route1/2/3.mx.cloudflare.net) are managed by Cloudflare Email Routing dashboard,
# not Terraform — adding them here would conflict with Cloudflare's automatic management.

# Docs subdomain → Vercel (or future docs host)
resource "cloudflare_record" "docs" {
  zone_id = var.cloudflare_zone_id
  name    = "docs"
  type    = "CNAME"
  content = "cname.vercel-dns.com"
  proxied = false
}
