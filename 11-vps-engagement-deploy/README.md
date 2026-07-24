# Per-Engagement VPS Deploy System

From my feedback-analysis product's ops layer: one shared Caddy edge
(auto-TLS, HSTS/nosniff/frame-deny security-header snippet, including a
documented fix for Go reverse-proxy duplicate-header Add-vs-Set
behavior) + one isolated docker-compose stack per client engagement,
with per-engagement secrets generated at create time (`openssl rand`).
`new-engagement.sh` provisions a full stack; a sibling script tears it
down. Hostnames genericized.
