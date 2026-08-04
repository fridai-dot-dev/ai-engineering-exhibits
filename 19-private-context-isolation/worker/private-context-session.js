import {
  projectPublicContext,
  validateContextPacket,
} from '../src/context-packet.js';

const SESSION_PATH = '/api/private-context-session';
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{43}$/u;
const HASH_PATTERN = /^[a-f0-9]{64}$/u;
const COOKIE_NAME = 'private_context';
const COOKIE_MAX_AGE = 21_600;
const MAX_BODY_BYTES = 256;

const LOOKUP_SQL = `
  SELECT packet_json, expires_at, revoked_at
  FROM private_context_packets
  WHERE token_hash = ?
  LIMIT 1
`;

const encoder = new TextEncoder();

function base64urlEncode(value) {
  const bytes = value instanceof Uint8Array
    ? value
    : encoder.encode(value);

  let binary = '';

  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }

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

    const binary = atob(padded);

    return Uint8Array.from(
      binary,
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

function currentSeconds(now) {
  const value = typeof now === 'function'
    ? now()
    : Math.floor(Date.now() / 1_000);

  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error('private context clock unavailable');
  }

  return value;
}

function secureHeaders(extra = {}) {
  return new Headers({
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
    ...extra,
  });
}

function response(status, body = null, extraHeaders = {}) {
  return new Response(body, {
    status,
    headers: secureHeaders(extraHeaders),
  });
}

function jsonResponse(status, value, extraHeaders = {}) {
  return response(
    status,
    JSON.stringify(value),
    {
      'Content-Type': 'application/json; charset=utf-8',
      ...extraHeaders,
    },
  );
}

function cookieValue(request) {
  const cookie = request.headers.get('Cookie') ?? '';

  for (const part of cookie.split(';')) {
    const [name, ...rest] = part.trim().split('=');

    if (name === COOKIE_NAME) {
      return rest.join('=');
    }
  }

  return null;
}

function clearCookie(request) {
  const secure = new URL(request.url).protocol === 'https:'
    ? '; Secure'
    : '';

  return [
    `${COOKIE_NAME}=`,
    'HttpOnly',
    'SameSite=Strict',
    'Path=/',
    'Max-Age=0',
  ].join('; ') + secure;
}

function sessionCookie(value, request, maxAge) {
  const secure = new URL(request.url).protocol === 'https:'
    ? '; Secure'
    : '';

  return [
    `${COOKIE_NAME}=${value}`,
    'HttpOnly',
    'SameSite=Strict',
    'Path=/',
    `Max-Age=${maxAge}`,
  ].join('; ') + secure;
}

async function cookieHmac(value, secret) {
  if (
    typeof secret !== 'string'
    || secret.length < 32
    || !globalThis.crypto?.subtle
  ) {
    throw new Error('private context cookie signing unavailable');
  }

  const key = await crypto.subtle.importKey(
    'raw',
    encoder.encode(secret),
    {
      name: 'HMAC',
      hash: 'SHA-256',
    },
    false,
    ['sign', 'verify'],
  );

  return new Uint8Array(
    await crypto.subtle.sign(
      'HMAC',
      key,
      encoder.encode(`private-context-v1:${value}`),
    ),
  );
}

export async function signContextCookie(
  {
    tokenHash,
    expiresAt,
  },
  secret,
) {
  if (
    !HASH_PATTERN.test(tokenHash)
    || !Number.isSafeInteger(expiresAt)
    || expiresAt < 0
  ) {
    throw new Error('invalid private context cookie payload');
  }

  const payload = base64urlEncode(JSON.stringify({
    v: 1,
    h: tokenHash,
    e: expiresAt,
  }));

  const signature = await cookieHmac(payload, secret);

  return `${payload}.${base64urlEncode(signature)}`;
}

export async function verifyContextCookie(
  value,
  secret,
  now,
) {
  if (
    typeof value !== 'string'
    || !Number.isSafeInteger(now)
  ) {
    return null;
  }

  const [payload, signature, ...rest] = value.split('.');

  if (!payload || !signature || rest.length) {
    return null;
  }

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
    h: parsed?.h,
    e: parsed?.e,
  });

  if (
    !parsed
    || typeof parsed !== 'object'
    || Array.isArray(parsed)
    || parsed.v !== 1
    || !HASH_PATTERN.test(parsed.h)
    || !Number.isSafeInteger(parsed.e)
    || canonical !== decoded
  ) {
    return null;
  }

  const expected = await cookieHmac(payload, secret);

  if (
    !timingSafeEqual(signatureBytes, expected)
    || parsed.e <= now
  ) {
    return null;
  }

  return {
    tokenHash: parsed.h,
    expiresAt: parsed.e,
  };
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

async function contextForHash(
  tokenHash,
  env,
  now,
) {
  let row;

  try {
    row = await env.CONTEXT_DB
      .prepare(LOOKUP_SQL)
      .bind(tokenHash)
      .first();
  } catch {
    throw new Error('private context database unavailable');
  }

  if (
    !row
    || row.revoked_at !== null
    || !Number.isSafeInteger(row.expires_at)
    || row.expires_at <= now
  ) {
    return null;
  }

  let rawPacket;

  try {
    rawPacket = JSON.parse(row.packet_json);
  } catch {
    return null;
  }

  try {
    const packet = await validateContextPacket(rawPacket);

    return {
      packet,
      tokenHash,
      expiresAt: row.expires_at,
    };
  } catch {
    return null;
  }
}

export async function loadPrivateContextForRequest(
  request,
  env,
  deps = {},
) {
  const now = currentSeconds(deps.now);

  const payload = await verifyContextCookie(
    cookieValue(request),
    env.CONTEXT_COOKIE_SECRET,
    now,
  );

  if (!payload) {
    return null;
  }

  const context = await contextForHash(
    payload.tokenHash,
    env,
    now,
  );

  if (!context) {
    return null;
  }

  return {
    packet: context.packet,
    tokenHash: context.tokenHash,
  };
}

async function exchangeBearer(
  request,
  env,
  deps,
) {
  const contentType = request.headers
    .get('Content-Type')
    ?.split(';', 1)[0]
    .trim()
    .toLowerCase();

  if (contentType !== 'application/json') {
    return response(400);
  }

  const declaredLength = Number(
    request.headers.get('Content-Length'),
  );

  if (
    Number.isFinite(declaredLength)
    && declaredLength > MAX_BODY_BYTES
  ) {
    return response(400);
  }

  let body;

  try {
    body = await request.text();
  } catch {
    return response(400);
  }

  if (encoder.encode(body).byteLength > MAX_BODY_BYTES) {
    return response(400);
  }

  let input;

  try {
    input = JSON.parse(body);
  } catch {
    return response(400);
  }

  if (
    !input
    || typeof input !== 'object'
    || Array.isArray(input)
    || Object.keys(input).length !== 1
    || typeof input.token !== 'string'
    || !TOKEN_PATTERN.test(input.token)
  ) {
    return response(400);
  }

  const now = currentSeconds(deps.now);

  let context;

  try {
    context = await contextForHash(
      await sha256(input.token),
      env,
      now,
    );
  } catch {
    return response(503);
  }

  if (!context) {
    return response(404);
  }

  const expiresAt = Math.min(
    context.expiresAt,
    now + COOKIE_MAX_AGE,
  );

  let signedCookie;

  try {
    signedCookie = await signContextCookie(
      {
        tokenHash: context.tokenHash,
        expiresAt,
      },
      env.CONTEXT_COOKIE_SECRET,
    );
  } catch {
    return response(503);
  }

  return jsonResponse(
    200,
    projectPublicContext(context.packet),
    {
      'Set-Cookie': sessionCookie(
        signedCookie,
        request,
        expiresAt - now,
      ),
    },
  );
}

export async function handlePrivateContextSession(
  request,
  env,
  deps = {},
) {
  const url = new URL(request.url);

  if (url.pathname !== SESSION_PATH) {
    return response(404);
  }

  const origin = request.headers.get('Origin');

  const browserRestore = (
    request.method === 'GET'
    && origin === null
    && request.headers.get('Sec-Fetch-Site') === 'same-origin'
  );

  if (origin !== url.origin && !browserRestore) {
    return response(403);
  }

  if (!['POST', 'GET', 'DELETE'].includes(request.method)) {
    return response(405);
  }

  if (request.method === 'POST') {
    return exchangeBearer(request, env, deps);
  }

  const declaredLength = request.headers.get(
    'Content-Length',
  );

  if (
    request.body
    || (
      declaredLength !== null
      && declaredLength !== '0'
    )
  ) {
    return response(400);
  }

  if (request.method === 'DELETE') {
    return response(
      204,
      null,
      {
        'Set-Cookie': clearCookie(request),
      },
    );
  }

  const existingCookie = cookieValue(request);

  try {
    const context = await loadPrivateContextForRequest(
      request,
      env,
      deps,
    );

    if (!context) {
      return response(
        404,
        null,
        existingCookie
          ? {
              'Set-Cookie': clearCookie(request),
            }
          : {},
      );
    }

    return jsonResponse(
      200,
      projectPublicContext(context.packet),
    );
  } catch {
    return response(503);
  }
}
