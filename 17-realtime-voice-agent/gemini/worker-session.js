import { buildGeminiLiveSetup } from './gemini-live-wire.js';
import { buildGeminiLiveSession } from './session-config.js';

const MAX_TURNSTILE_TOKEN_LENGTH = 2_048;

const TURNSTILE_URL =
  'https://challenges.cloudflare.com/turnstile/v0/siteverify';

const GEMINI_AUTH_TOKEN_URL =
  'https://generativelanguage.googleapis.com/v1beta/auth_tokens';

const TOKEN_LIFETIME_SECONDS = 10 * 60;
const NEW_SESSION_LIFETIME_SECONDS = 60;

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

function evidenceIds(env) {
  try {
    const parsed = JSON.parse(env.PUBLIC_EVIDENCE_IDS_JSON);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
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

export async function handleGeminiLiveSession(
  request,
  env,
  {
    fetchImpl = fetch,
    now = () => Math.floor(Date.now() / 1_000),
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
    && declaredLength > 0
  ) {
    return emptyResponse(413);
  }

  if ((await request.text()).length > 0) {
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
    const session = buildGeminiLiveSession({
      instructions: env.PUBLIC_AGENT_INSTRUCTIONS,
      evidenceIds: evidenceIds(env),
      model: env.GEMINI_LIVE_MODEL || undefined,
    });

    const tokenRequest = {
      uses: 1,
      expireTime: new Date(
        (now() + TOKEN_LIFETIME_SECONDS) * 1_000,
      ).toISOString(),
      newSessionExpireTime: new Date(
        (now() + NEW_SESSION_LIFETIME_SECONDS) * 1_000,
      ).toISOString(),
      bidiGenerateContentSetup: buildGeminiLiveSetup(
        session.model,
        session.config,
      ),
    };

    const upstream = await fetchImpl(
      GEMINI_AUTH_TOKEN_URL,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-goog-api-key': env.GEMINI_API_KEY,
        },
        body: JSON.stringify(tokenRequest),
      },
    );

    if (!upstream.ok) {
      return unavailableResponse();
    }

    const provisioned = await upstream.json();

    if (
      typeof provisioned?.name !== 'string'
      || provisioned.name.length > 4_096
      || !/^auth_tokens\/[A-Za-z0-9._~/-]+$/u.test(
        provisioned.name,
      )
    ) {
      return unavailableResponse();
    }

    return new Response(JSON.stringify({
      token: provisioned.name,
      model: session.model,
    }), {
      status: 200,
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      },
    });
  } catch {
    return unavailableResponse();
  }
}
