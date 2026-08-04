import {
  buildNotification,
  parseConfirmedAction,
} from '../src/action-contracts.js';

const ACTION_PATH = '/api/actions';
const ACTION_COOKIE_NAME = 'agent_action';
const ACTION_COOKIE_MAX_AGE = 300;
const MAX_BODY_BYTES = 4_096;
const EXPIRY_SECONDS = 2_592_000;
const encoder = new TextEncoder();

function base64urlEncode(value) {
  const bytes = value instanceof Uint8Array ? value : encoder.encode(value);
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);

  return btoa(binary)
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .replaceAll('=', '');
}

function base64urlDecode(value) {
  if (
    typeof value !== 'string'
    || !/^[A-Za-z0-9_-]*$/u.test(value)
    || value.length % 4 === 1
  ) {
    return null;
  }

  try {
    const padded = `${
      value.replaceAll('-', '+').replaceAll('_', '/')
    }${'='.repeat((4 - (value.length % 4)) % 4)}`;

    return Uint8Array.from(
      atob(padded),
      (character) => character.charCodeAt(0),
    );
  } catch {
    return null;
  }
}

function timingSafeEqual(left, right) {
  if (
    !(left instanceof Uint8Array)
    || !(right instanceof Uint8Array)
    || left.length !== right.length
  ) {
    return false;
  }

  let difference = 0;
  for (let index = 0; index < left.length; index += 1) {
    difference |= left[index] ^ right[index];
  }

  return difference === 0;
}

function validNonce(value) {
  return (
    typeof value === 'string'
    && /^[A-Za-z0-9_-]{16,128}$/u.test(value)
  );
}

function validSafetyIdentifier(value) {
  return (
    typeof value === 'string'
    && /^[a-f0-9]{64}$/u.test(value)
  );
}

async function actionHmac(value, secret) {
  if (
    typeof secret !== 'string'
    || secret.length < 32
    || !globalThis.crypto?.subtle
  ) {
    throw new Error('action cookie signing unavailable');
  }

  const key = await crypto.subtle.importKey(
    'raw',
    encoder.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign', 'verify'],
  );

  return new Uint8Array(
    await crypto.subtle.sign(
      'HMAC',
      key,
      encoder.encode(`agent-action-v1:${value}`),
    ),
  );
}

export async function signActionCookie(
  { nonce, safetyIdentifier, expiresAt },
  secret,
) {
  if (
    !validNonce(nonce)
    || !validSafetyIdentifier(safetyIdentifier)
    || !Number.isSafeInteger(expiresAt)
    || expiresAt < 0
  ) {
    throw new Error('invalid action cookie payload');
  }

  const payload = base64urlEncode(JSON.stringify({
    v: 1,
    n: nonce,
    s: safetyIdentifier,
    e: expiresAt,
  }));

  const signature = await actionHmac(payload, secret);

  return `${payload}.${base64urlEncode(signature)}`;
}

export async function verifyActionCookie(
  value,
  { safetyIdentifier, secret, now },
) {
  if (
    typeof value !== 'string'
    || !validSafetyIdentifier(safetyIdentifier)
    || !Number.isSafeInteger(now)
  ) {
    return null;
  }

  const [payload, signature, ...rest] = value.split('.');
  if (!payload || !signature || rest.length) return null;

  const payloadBytes = base64urlDecode(payload);
  const signatureBytes = base64urlDecode(signature);

  if (
    !payloadBytes
    || !signatureBytes
    || signatureBytes.length !== 32
    || base64urlEncode(payloadBytes) !== payload
    || base64urlEncode(signatureBytes) !== signature
  ) {
    return null;
  }

  const decoded = new TextDecoder().decode(payloadBytes);

  let parsed;
  try {
    parsed = JSON.parse(decoded);
  } catch {
    return null;
  }

  const canonical = JSON.stringify({
    v: parsed?.v,
    n: parsed?.n,
    s: parsed?.s,
    e: parsed?.e,
  });

  if (
    !parsed
    || typeof parsed !== 'object'
    || Array.isArray(parsed)
    || parsed.v !== 1
    || !validNonce(parsed.n)
    || !validSafetyIdentifier(parsed.s)
    || !Number.isSafeInteger(parsed.e)
    || canonical !== decoded
  ) {
    return null;
  }

  const expected = await actionHmac(payload, secret);

  if (
    !timingSafeEqual(signatureBytes, expected)
    || parsed.s !== safetyIdentifier
    || parsed.e <= now
  ) {
    return null;
  }

  return {
    nonce: parsed.n,
    expiresAt: parsed.e,
  };
}

export function actionCookieHeader(value, request) {
  const secure = new URL(request.url).protocol === 'https:'
    ? '; Secure'
    : '';

  return [
    `${ACTION_COOKIE_NAME}=${value}`,
    'HttpOnly',
    'SameSite=Strict',
    `Path=${ACTION_PATH}`,
    `Max-Age=${ACTION_COOKIE_MAX_AGE}${secure}`,
  ].join('; ');
}

function actionCookieValue(request) {
  for (const part of (request.headers.get('Cookie') ?? '').split(';')) {
    const [name, ...rest] = part.trim().split('=');
    if (name === ACTION_COOKIE_NAME) return rest.join('=');
  }

  return null;
}

function response(status, body = null) {
  const headers = body === null
    ? { 'Cache-Control': 'no-store' }
    : {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      };

  return new Response(body, { status, headers });
}

function unavailableResponse() {
  return response(503, '{"error":"unavailable"}');
}

function jsonResponse(status, body) {
  return response(status, JSON.stringify(body));
}

function currentSeconds(now) {
  const value = typeof now === 'function'
    ? now()
    : Math.floor(Date.now() / 1_000);

  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error('action clock unavailable');
  }

  return value;
}

function isPublicClientIp(value) {
  if (!value || !/^[\da-f:.]+$/iu.test(value)) return false;

  return ![
    '127.0.0.1',
    '::1',
    '0:0:0:0:0:0:0:1',
  ].includes(value.toLowerCase());
}

async function sha256(value) {
  const digest = await crypto.subtle.digest(
    'SHA-256',
    encoder.encode(value),
  );

  return [...new Uint8Array(digest)]
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

async function defaultSafetyIdentifier(salt, ip) {
  if (typeof salt !== 'string' || salt.length < 16) {
    throw new Error('safety identifier unavailable');
  }

  return sha256(`${salt}:${ip}`);
}

function changed(result) {
  return result?.meta?.changes === 1;
}

function fixedEmail(value) {
  if (
    typeof value !== 'string'
    || value.length > 254
    || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/u.test(value)
  ) {
    throw new Error('notification address unavailable');
  }

  return value;
}

function receiptForRow(row) {
  return {
    receipt: row.id,
    status: 'recorded',
    notification: row.notification_status,
  };
}

async function existingAction(db, idempotencyKey) {
  return db
    .prepare(`
      SELECT id, action_type, notification_status
      FROM agent_actions
      WHERE idempotency_key = ?
      LIMIT 1
    `)
    .bind(idempotencyKey)
    .first();
}

async function insertAction(db, values) {
  return db
    .prepare(`
      INSERT OR IGNORE INTO agent_actions (
        id,
        idempotency_key,
        session_nonce_hash,
        session_slot,
        action_type,
        payload_json,
        status,
        notification_status,
        created_at,
        expires_at
      )
      VALUES (?, ?, ?, ?, ?, ?, 'recorded', 'pending', ?, ?)
    `)
    .bind(...values)
    .run();
}

async function updateNotification(
  db,
  id,
  notificationStatus,
  messageId,
) {
  const result = await db
    .prepare(`
      UPDATE agent_actions
      SET notification_status = ?,
          notification_message_id = ?
      WHERE id = ?
    `)
    .bind(notificationStatus, messageId, id)
    .run();

  if (!changed(result)) {
    throw new Error('action notification status unavailable');
  }
}

async function removeExpiredActions(db, now) {
  try {
    await db
      .prepare('DELETE FROM agent_actions WHERE expires_at <= ?')
      .bind(now)
      .run();
  } catch {
    // Cleanup is opportunistic; a newly recorded action must not be lost.
  }
}

function nextReceipt(randomUUID) {
  const value = randomUUID();

  if (
    typeof value !== 'string'
    || !/^[A-Za-z0-9-]{1,96}$/u.test(value)
  ) {
    throw new Error('action receipt unavailable');
  }

  return `act_${value}`;
}

export async function handleAgentAction(request, env, deps = {}) {
  if (request.method !== 'POST') return response(405);

  const url = new URL(request.url);

  if (
    url.pathname !== ACTION_PATH
    || request.headers.get('Origin') !== url.origin
  ) {
    return response(403);
  }

  const contentType = request.headers
    .get('Content-Type')
    ?.split(';', 1)[0]
    .trim()
    .toLowerCase();

  if (contentType !== 'application/json') return response(415);

  const declaredLength = Number(
    request.headers.get('Content-Length'),
  );

  if (
    Number.isFinite(declaredLength)
    && declaredLength > MAX_BODY_BYTES
  ) {
    return response(413);
  }

  const ip = request.headers
    .get('CF-Connecting-IP')
    ?.trim() ?? '';

  if (!isPublicClientIp(ip)) return response(401);

  let now;
  let authorization;

  try {
    now = currentSeconds(deps.now);

    const identify = deps.safetyIdentifier
      ?? defaultSafetyIdentifier;

    const identifier = await identify(
      env.ACTION_SAFETY_SALT,
      ip,
    );

    authorization = await verifyActionCookie(
      actionCookieValue(request),
      {
        safetyIdentifier: identifier,
        secret: env.ACTION_COOKIE_SECRET,
        now,
      },
    );
  } catch {
    return unavailableResponse();
  }

  if (!authorization) return response(401);

  let rawBody;

  try {
    rawBody = await request.text();
  } catch {
    return response(400);
  }

  if (encoder.encode(rawBody).byteLength > MAX_BODY_BYTES) {
    return response(413);
  }

  let action;

  try {
    action = parseConfirmedAction(JSON.parse(rawBody));
  } catch {
    return response(400);
  }

  let nonceHash;
  let idempotencyKey;

  try {
    nonceHash = await sha256(authorization.nonce);
    idempotencyKey = await sha256(
      `${authorization.nonce}:${action.toolCallId}`,
    );

    const existing = await existingAction(
      env.ACTION_DB,
      idempotencyKey,
    );

    if (existing) {
      return jsonResponse(200, receiptForRow(existing));
    }
  } catch {
    return unavailableResponse();
  }

  const randomUUID = deps.randomUUID
    ?? (() => crypto.randomUUID());

  let insertedRow;

  for (const slot of [1, 2]) {
    try {
      const receipt = nextReceipt(randomUUID);

      const inserted = await insertAction(env.ACTION_DB, [
        receipt,
        idempotencyKey,
        nonceHash,
        slot,
        action.type,
        JSON.stringify(action.payload),
        now,
        now + EXPIRY_SECONDS,
      ]);

      if (changed(inserted)) {
        insertedRow = {
          id: receipt,
          action_type: action.type,
          notification_status: 'pending',
        };
        break;
      }
    } catch {
      return unavailableResponse();
    }
  }

  if (!insertedRow) {
    try {
      const existing = await existingAction(
        env.ACTION_DB,
        idempotencyKey,
      );

      if (existing) {
        return jsonResponse(200, receiptForRow(existing));
      }
    } catch {
      return unavailableResponse();
    }

    return response(429);
  }

  let notificationStatus = 'sent';
  let messageId = null;

  try {
    const notification = buildNotification({
      action,
      receipt: insertedRow.id,
      createdAt: new Date(now * 1_000).toISOString(),
    });

    const delivered = await env.ACTION_NOTIFY.send({
      to: fixedEmail(env.ACTION_RECIPIENT),
      from: fixedEmail(env.ACTION_SENDER),
      subject: notification.subject,
      text: notification.text,
    });

    messageId = typeof delivered?.messageId === 'string'
      ? delivered.messageId
      : null;
  } catch {
    notificationStatus = 'failed';
  }

  try {
    await updateNotification(
      env.ACTION_DB,
      insertedRow.id,
      notificationStatus,
      messageId,
    );
  } catch {
    return unavailableResponse();
  }

  insertedRow.notification_status = notificationStatus;

  await removeExpiredActions(env.ACTION_DB, now);

  return jsonResponse(201, receiptForRow(insertedRow));
}
