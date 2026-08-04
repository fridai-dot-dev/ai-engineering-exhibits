import {
  createHash,
  randomBytes as nodeRandomBytes,
} from 'node:crypto';

const DEFAULT_LIFETIME_SECONDS = 5_184_000;
const TOKEN_BYTES = 32;
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{43}$/u;
const HASH_PATTERN = /^[a-f0-9]{64}$/u;

function lifecycleError(message) {
  throw new Error(message);
}

function currentSeconds(now) {
  const milliseconds = now instanceof Date
    ? now.getTime()
    : now;

  if (!Number.isFinite(milliseconds)) {
    lifecycleError('invalid lifecycle clock');
  }

  return Math.floor(milliseconds / 1_000);
}

export function hashBearerToken(token) {
  if (
    typeof token !== 'string'
    || !TOKEN_PATTERN.test(token)
  ) {
    lifecycleError('invalid bearer token');
  }

  return createHash('sha256')
    .update(token)
    .digest('hex');
}

export function createBearerToken(
  randomBytes = nodeRandomBytes,
) {
  const bytes = randomBytes(TOKEN_BYTES);

  if (
    !(bytes instanceof Uint8Array)
    || bytes.byteLength !== TOKEN_BYTES
  ) {
    lifecycleError(
      'token generator must return exactly 32 bytes',
    );
  }

  const token = Buffer.from(bytes).toString('base64url');

  if (!TOKEN_PATTERN.test(token)) {
    lifecycleError('token generator produced invalid output');
  }

  return token;
}

function changed(result) {
  return result?.meta?.changes === 1;
}

function validPacket(packet) {
  return (
    packet
    && typeof packet === 'object'
    && !Array.isArray(packet)
    && typeof packet.contextId === 'string'
    && /^[a-z0-9][a-z0-9-]{2,95}$/u.test(packet.contextId)
    && typeof packet.contentHash === 'string'
    && HASH_PATTERN.test(packet.contentHash)
  );
}

export async function publishPrivateContext({
  packet,
  db,
  now = Date.now(),
  lifetimeSeconds = DEFAULT_LIFETIME_SECONDS,
  randomBytes = nodeRandomBytes,
} = {}) {
  if (!validPacket(packet)) {
    lifecycleError('validated context packet is required');
  }

  if (
    !db?.prepare
    || !Number.isSafeInteger(lifetimeSeconds)
    || lifetimeSeconds < 60
  ) {
    lifecycleError('invalid publication configuration');
  }

  const createdAt = currentSeconds(now);
  const expiresAt = createdAt + lifetimeSeconds;
  const token = createBearerToken(randomBytes);
  const tokenHash = hashBearerToken(token);

  const result = await db
    .prepare(`
      INSERT INTO private_context_packets (
        token_hash,
        context_id,
        content_hash,
        packet_json,
        created_at,
        updated_at,
        expires_at,
        revoked_at
      )
      VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
    `)
    .bind(
      tokenHash,
      packet.contextId,
      packet.contentHash,
      JSON.stringify(packet),
      createdAt,
      createdAt,
      expiresAt,
    )
    .run();

  if (!changed(result)) {
    lifecycleError('context publication failed');
  }

  return Object.freeze({
    token,
    expiresAt,
  });
}

export async function refreshPrivateContext({
  token,
  packet,
  db,
  now = Date.now(),
  lifetimeSeconds = DEFAULT_LIFETIME_SECONDS,
} = {}) {
  if (!validPacket(packet)) {
    lifecycleError('validated context packet is required');
  }

  if (
    !db?.prepare
    || !Number.isSafeInteger(lifetimeSeconds)
    || lifetimeSeconds < 60
  ) {
    lifecycleError('invalid publication configuration');
  }

  const updatedAt = currentSeconds(now);
  const expiresAt = updatedAt + lifetimeSeconds;
  const tokenHash = hashBearerToken(token);

  const result = await db
    .prepare(`
      UPDATE private_context_packets
      SET context_id = ?,
          content_hash = ?,
          packet_json = ?,
          updated_at = ?,
          expires_at = ?,
          revoked_at = NULL
      WHERE token_hash = ?
    `)
    .bind(
      packet.contextId,
      packet.contentHash,
      JSON.stringify(packet),
      updatedAt,
      expiresAt,
      tokenHash,
    )
    .run();

  if (!changed(result)) {
    lifecycleError('context refresh failed');
  }

  return Object.freeze({
    token,
    expiresAt,
  });
}

export async function revokePrivateContext({
  token,
  db,
  now = Date.now(),
} = {}) {
  if (!db?.prepare) {
    lifecycleError('context database is required');
  }

  const revokedAt = currentSeconds(now);
  const tokenHash = hashBearerToken(token);

  const result = await db
    .prepare(`
      UPDATE private_context_packets
      SET revoked_at = ?
      WHERE token_hash = ?
        AND revoked_at IS NULL
    `)
    .bind(
      revokedAt,
      tokenHash,
    )
    .run();

  if (!changed(result)) {
    lifecycleError('context revocation failed');
  }

  return Object.freeze({
    revoked: true,
    revokedAt,
  });
}
