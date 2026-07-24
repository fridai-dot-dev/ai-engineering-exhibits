#!/usr/bin/env bash
# Spin up an isolated client engagement:
#   ./deploy/new-engagement.sh <slug>
# Creates deploy/engagements/<slug>/ (env + credentials), boots the compose
# stack, registers the Caddy site, and creates the admin login.
set -euo pipefail

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$DEPLOY_DIR/docker-compose.engagement.yml"
EDGE_COMPOSE="$DEPLOY_DIR/edge/docker-compose.yml"

PILOT=false
PROSPECT_EMAIL=""
POSITIONAL=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --pilot) PILOT=true; shift ;;
    --prospect-email) PROSPECT_EMAIL="$2"; shift 2 ;;
    *) POSITIONAL+=("$1"); shift ;;
  esac
done
set -- "${POSITIONAL[@]}"

SLUG="${1:-}"
BRAND_TITLE="${2:-$SLUG}"

if [[ ! "$SLUG" =~ ^[a-z][a-z0-9-]{1,30}$ ]]; then
  echo "Usage: $0 <slug> [display-name]  (slug: lowercase letters, digits, hyphens, starts with a letter; display-name defaults to the slug)" >&2
  exit 1
fi

if [[ ! -f "$DEPLOY_DIR/deploy.env" ]]; then
  echo "Missing $DEPLOY_DIR/deploy.env — copy deploy.env.template and fill it in." >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$DEPLOY_DIR/deploy.env"
: "${BASE_DOMAIN:?BASE_DOMAIN must be set in deploy.env}"
: "${GOOGLE_API_KEY:?GOOGLE_API_KEY must be set in deploy.env}"

ENG_DIR="$DEPLOY_DIR/engagements/$SLUG"
ENV_FILE="$ENG_DIR/.env"
DOMAIN="$SLUG.$BASE_DOMAIN"

if [[ -e "$ENV_FILE" ]]; then
  echo "Engagement '$SLUG' already exists ($ENV_FILE). Remove it first with remove-engagement.sh." >&2
  exit 1
fi

echo "==> Writing $ENV_FILE"
mkdir -p "$ENG_DIR"
cat > "$ENV_FILE" <<EOF
COMPOSE_PROJECT_NAME=app-$SLUG
ENGAGEMENT_SLUG=$SLUG
DOMAIN_NAME=$DOMAIN
DJANGO_SECRET_KEY=$(openssl rand -hex 40)
POSTGRES_PASSWORD=$(openssl rand -hex 20)
GOOGLE_API_KEY=$GOOGLE_API_KEY
GUNICORN_WORKERS=2
BRAND_TITLE="$BRAND_TITLE"
EOF

if [[ "$PILOT" == "true" ]]; then
  if [[ -z "$PROSPECT_EMAIL" ]]; then
    echo "--pilot requires --prospect-email <email> (the prospect's login + MFA address)." >&2
    exit 1
  fi
  if [[ -z "${EMAIL_HOST_USER:-}" ]]; then
    echo "WARNING: EMAIL_HOST_USER is not set in deploy.env — MFA and pilot notifications cannot send. Fix before inviting the prospect." >&2
  fi
  cat >> "$ENV_FILE" <<EOF
PILOT_MODE=true
PILOT_NOTIFY_EMAIL=${PILOT_NOTIFY_EMAIL:-}
PILOT_CTA_URL=${PILOT_CTA_URL:-}
EMAIL_HOST=${EMAIL_HOST:-smtp.gmail.com}
EMAIL_PORT=${EMAIL_PORT:-587}
EMAIL_HOST_USER=${EMAIL_HOST_USER:-}
EMAIL_HOST_PASSWORD=${EMAIL_HOST_PASSWORD:-}
EMAIL_USE_TLS=${EMAIL_USE_TLS:-true}
DEFAULT_FROM_EMAIL=${DEFAULT_FROM_EMAIL:-}
EOF
fi
chmod 600 "$ENV_FILE"
mkdir -p "$ENG_DIR/branding"

docker network inspect app-edge >/dev/null 2>&1 || docker network create app-edge

# Build the shared images once per host; every engagement reuses the tags.
if ! docker image inspect app-backend:latest >/dev/null 2>&1; then
  echo "==> Building app-backend:latest (first engagement on this host)"
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" build backend
fi
if ! docker image inspect app-frontend:latest >/dev/null 2>&1; then
  echo "==> Building app-frontend:latest (first engagement on this host)"
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" build frontend
fi

echo "==> Starting stack app-$SLUG (first boot takes 1-3 minutes)"
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d --wait

echo "==> Registering Caddy site for $DOMAIN"
SITE_FILE="$DEPLOY_DIR/edge/sites/$SLUG.caddy"
{
  echo "$DOMAIN {"
  if [[ "$DOMAIN" == *.localhost ]]; then
    echo "    tls internal"
  fi
  echo "    import security_headers"
  echo "    reverse_proxy $SLUG-frontend:3000 {"
  echo "        # Go's reverse proxy copies upstream response headers via Add(),"
  echo "        # not Set(), so it appends to (rather than replaces) the values"
  echo "        # already queued by the security_headers snippet above. Strip"
  echo "        # Django's copies here so only the edge's value survives."
  echo "        header_down -Referrer-Policy"
  echo "        header_down -X-Content-Type-Options"
  echo "        header_down -X-Frame-Options"
  echo "    }"
  echo "}"
} > "$SITE_FILE"

if docker compose -f "$EDGE_COMPOSE" ps --status running -q caddy 2>/dev/null | grep -q .; then
  docker compose -f "$EDGE_COMPOSE" exec -T caddy caddy reload --config /etc/caddy/Caddyfile
else
  echo "NOTE: edge stack is not running. Start it with:"
  echo "      docker compose -f $EDGE_COMPOSE up -d"
fi

echo "==> Creating admin login"
ADMIN_PASSWORD=$(openssl rand -base64 15)
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T \
  -e DJANGO_SUPERUSER_PASSWORD="$ADMIN_PASSWORD" \
  backend venv/bin/python manage.py createsuperuser \
  --noinput --username admin --email "admin@$DOMAIN"

cat > "$ENG_DIR/credentials.txt" <<EOF
Engagement: $SLUG
URL:        https://$DOMAIN
Login:      admin
Password:   $ADMIN_PASSWORD
Created:    $(date -u +%Y-%m-%dT%H:%M:%SZ)
EOF
chmod 600 "$ENG_DIR/credentials.txt"

if [[ "$PILOT" == "true" ]]; then
  echo "==> Creating prospect login for $PROSPECT_EMAIL"
  PROSPECT_PASSWORD=$(openssl rand -base64 15)
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T \
    -e PROSPECT_EMAIL="$PROSPECT_EMAIL" -e PROSPECT_PASSWORD="$PROSPECT_PASSWORD" \
    backend venv/bin/python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
User = get_user_model()
email = os.environ['PROSPECT_EMAIL']
password = os.environ['PROSPECT_PASSWORD']
user, _ = User.objects.get_or_create(username=email, defaults={'email': email})
user.email = email
user.set_password(password)
user.is_staff = False
user.is_superuser = False
user.save()
print('PROSPECT_USER_OK')
" | grep -q PROSPECT_USER_OK || { echo "Prospect user creation failed" >&2; exit 1; }

  cat >> "$ENG_DIR/credentials.txt" <<EOF

Pilot prospect login:
  Email:    $PROSPECT_EMAIL
  Password: $PROSPECT_PASSWORD
  Wizard:   https://$DOMAIN/pilot/
EOF
  echo "Pilot:    prospect login $PROSPECT_EMAIL (see credentials.txt)"
fi

echo
echo "== Engagement '$SLUG' is live =="
echo "URL:      https://$DOMAIN"
echo "Login:    admin / $ADMIN_PASSWORD"
echo "Saved to: $ENG_DIR/credentials.txt"
echo "Branding: drop a logo (png/svg/jpg/webp) into $ENG_DIR/branding/ — it appears on the next page load, no restart needed."
