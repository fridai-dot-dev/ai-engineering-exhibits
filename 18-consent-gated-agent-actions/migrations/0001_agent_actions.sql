CREATE TABLE agent_actions (
    id TEXT PRIMARY KEY NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    session_nonce_hash TEXT NOT NULL,
    session_slot INTEGER NOT NULL CHECK(session_slot IN (1, 2)),
    action_type TEXT NOT NULL CHECK(action_type IN ('message', 'meeting_request')),
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('recorded')),
    notification_status TEXT NOT NULL CHECK(notification_status IN ('pending', 'sent', 'failed')),
    notification_message_id TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    UNIQUE(session_nonce_hash, session_slot)
);

CREATE INDEX agent_actions_expiry
ON agent_actions(expires_at);
