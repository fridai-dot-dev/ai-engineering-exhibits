CREATE TABLE private_context_packets (
    token_hash TEXT PRIMARY KEY NOT NULL
        CHECK(length(token_hash) = 64),

    context_id TEXT NOT NULL,
    content_hash TEXT NOT NULL
        CHECK(length(content_hash) = 64),

    packet_json TEXT NOT NULL,

    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER
);

CREATE INDEX private_context_packets_expiry
ON private_context_packets(expires_at, revoked_at);

CREATE INDEX private_context_packets_context
ON private_context_packets(context_id, updated_at);
