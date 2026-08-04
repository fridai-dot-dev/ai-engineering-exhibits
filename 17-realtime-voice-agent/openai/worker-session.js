import { buildOpenAIRealtimeSession } from './session-config.js';

const MAX_TURNSTILE_TOKEN_LENGTH = 2_048;
const MIN_SDP_LENGTH = 64;
const MAX_SDP_LENGTH = 65_536;

const TURNSTILE_URL =
  'https://challenges.cloudflare.com/turnstile/v0/siteverify';

const OPENAI_REALTIME_URL =
  'https://api.openai.com/v1/realtime/calls';

function emptyResponse(status) {
  return new Response(null, { status });
}

function unavailableResponse() {
  return new Response('{"error":"unavailable"}', {
    status: 502,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}

function isPublicClientIp(value) {
  if (!value || !/^[\da-f:.]+$/iu.test(value)) return false;

  return ![
    '127.0.0.1',
    '::1',
    '0:0:0:0:0:0:0:1',
  ].includes(value.toLowerCase());
}

function isSdpOffer(value) {
  return (
    value.length >= MIN_SDP_LENGTH
    && value.length <= MAX_SDP_LENGTH
    && value.includes('v=0')
  );
}

function evidenceIds(env) {
  try {
    const parsed = JSON.parse(env.PUBLIC_EVIDENCE_IDS_JSON);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

async function safetyIdentifier(salt, ip) {
  const input = new TextEncoder().encode(`${salt}:${ip}`);
  const digest = await crypto.subtle.digest('SHA-256', input);

  return [...new Uint8Array(digest)]
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

async function verifyTurnstile({
  fetchImpl,
  secret,
  token,
  ip,
  hostname,
}) {
  let response;

  try {
    response = await fetchImpl(TURNSTILE_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: new URLSearchParams({
        secret,
        response: token,
        remoteip: ip,
      }),
    });
  } catch {
    return false;
  }

  if (!response.ok) return false;

  try {
    const result = await response.json();

    return (
      result.success === true
      && result.action === 'voice-session'
      && result.hostname === hostname
    );
  } catch {
    return false;
  }
}

export async function handleOpenAIRealtimeSession(
  request,
  env,
  {
    fetchImpl = fetch,
  } = {},
) {
  if (env.VOICE_AGENT_ENABLED !== 'true') {
    return emptyResponse(503);
  }

  if (request.method !== 'POST') {
    return emptyResponse(405);
  }

  const url = new URL(request.url);

  if (request.headers.get('Origin') !== url.origin) {
    return emptyResponse(403);
  }

  const contentType = request.headers
    .get('Content-Type')
    ?.split(';', 1)[0]
    .trim()
    .toLowerCase();

  if (contentType !== 'application/sdp') {
    return emptyResponse(415);
  }

  const turnstileToken =
    request.headers.get('X-Turnstile-Token')?.trim() ?? '';

  if (
    !turnstileToken
    || turnstileToken.length > MAX_TURNSTILE_TOKEN_LENGTH
  ) {
    return emptyResponse(403);
  }

  const ip =
    request.headers.get('CF-Connecting-IP')?.trim() ?? '';

  if (!isPublicClientIp(ip)) {
    return emptyResponse(403);
  }

  const declaredLength =
    Number(request.headers.get('Content-Length'));

  if (
    Number.isFinite(declaredLength)
    && declaredLength > MAX_SDP_LENGTH
  ) {
    return emptyResponse(413);
  }

  const sdp = await request.text();

  if (!isSdpOffer(sdp)) {
    return emptyResponse(413);
  }

  let rateLimit;

  try {
    rateLimit =
      await env.VOICE_SESSION_RATE_LIMITER.limit({ key: ip });
  } catch {
    return emptyResponse(503);
  }

  if (!rateLimit.success) {
    return emptyResponse(429);
  }

  const turnstileValid = await verifyTurnstile({
    fetchImpl,
    secret: env.TURNSTILE_SECRET_KEY,
    token: turnstileToken,
    ip,
    hostname: url.hostname,
  });

  if (!turnstileValid) {
    return emptyResponse(403);
  }

  try {
    const identifier = await safetyIdentifier(
      env.SAFETY_IDENTIFIER_SALT,
      ip,
    );

    const session = buildOpenAIRealtimeSession({
      instructions: env.PUBLIC_AGENT_INSTRUCTIONS,
      evidenceIds: evidenceIds(env),
    });

    const form = new FormData();

    form.set(
      'sdp',
      new Blob([sdp], { type: 'application/sdp' }),
      'offer.sdp',
    );

    form.set(
      'session',
      new Blob(
        [JSON.stringify(session)],
        { type: 'application/json' },
      ),
      'session.json',
    );

    const upstream = await fetchImpl(OPENAI_REALTIME_URL, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${env.OPENAI_API_KEY}`,
        'OpenAI-Safety-Identifier': identifier,
      },
      body: form,
    });

    if (!upstream.ok) {
      return unavailableResponse();
    }

    return new Response(await upstream.text(), {
      status: 200,
      headers: {
        'Content-Type': 'application/sdp; charset=utf-8',
        'Cache-Control': 'no-store',
      },
    });
  } catch {
    return unavailableResponse();
  }
}
