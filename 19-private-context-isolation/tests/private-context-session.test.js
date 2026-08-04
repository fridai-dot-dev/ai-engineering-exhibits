import {
  createHash,
  webcrypto,
} from 'node:crypto';
import {
  describe,
  expect,
  it,
  vi,
} from 'vitest';
import {
  compileContextPacket,
} from '../src/context-packet.js';
import {
  handlePrivateContextSession,
  loadPrivateContextForRequest,
  signContextCookie,
  verifyContextCookie,
} from '../worker/private-context-session.js';

globalThis.crypto ??= webcrypto;

const token = 'A'.repeat(43);
const tokenHash = createHash('sha256')
  .update(token)
  .digest('hex');

const secret = 'a-local-test-secret-with-at-least-32-bytes';
const now = 1_800_000_000;

async function packet() {
  return compileContextPacket({
    contextId: 'example-ai-engineer',
    organization: 'Example Organization',
    role: 'AI Engineer',
    greeting: 'Welcome to this private context.',
    suggestedQuestions: [
      'Which project is most relevant?',
      'What are the strongest technical signals?',
      'Where are the trade-offs?',
    ],
    privateNotes: [
      'Confidential assessment.',
      'private-contact@example.test',
    ],
    sourceText: 'Private source material that must remain server-side.',
    evidenceIds: [
      'case-realtime-agent',
      'case-consent-gates',
    ],
    generatedAt: '2026-08-04T10:00:00.000Z',
  });
}

function d1(row, { fail = false } = {}) {
  const calls = [];

  return {
    calls,

    prepare: vi.fn((sql) => ({
      bind: vi.fn((...values) => ({
        first: vi.fn(async () => {
          calls.push({
            sql: sql.replace(/\s+/gu, ' ').trim(),
            values,
          });

          if (fail) {
            throw new Error('database unavailable');
          }

          return row;
        }),
      })),
    })),
  };
}

function environment(db, overrides = {}) {
  return {
    CONTEXT_DB: db,
    CONTEXT_COOKIE_SECRET: secret,
    ...overrides,
  };
}

function request({
  method = 'POST',
  url = 'https://agent.example/api/private-context-session',
  headers = {},
  body,
} = {}) {
  return new Request(url, {
    method,
    headers: {
      Origin: new URL(url).origin,
      ...headers,
    },
    body,
  });
}

function browserRestoreRequest(cookie, headers = {}) {
  return new Request(
    'https://agent.example/api/private-context-session',
    {
      method: 'GET',
      headers: {
        Cookie: `private_context=${cookie}`,
        ...headers,
      },
    },
  );
}

describe('private context bearer exchange', () => {
  it('exchanges a bearer for a signed cookie and public projection', async () => {
    const privatePacket = await packet();

    const db = d1({
      packet_json: JSON.stringify(privatePacket),
      expires_at: now + 100_000,
      revoked_at: null,
    });

    const result = await handlePrivateContextSession(
      request({
        headers: {
          'Content-Type': 'application/json; charset=utf-8',
        },
        body: JSON.stringify({ token }),
      }),
      environment(db),
      {
        now: () => now,
      },
    );

    expect(result.status).toBe(200);

    const projection = await result.json();

    expect(projection).toEqual(privatePacket.display);

    const cookie = result.headers.get('Set-Cookie');

    expect(cookie).toContain('private_context=');
    expect(cookie).toContain('HttpOnly');
    expect(cookie).toContain('SameSite=Strict');
    expect(cookie).toContain('Path=/');
    expect(cookie).toContain('Max-Age=21600');
    expect(cookie).toContain('Secure');

    expect(cookie).not.toContain(token);
    expect(cookie).not.toContain(
      'private-contact@example.test',
    );

    const serialized = JSON.stringify(projection);

    expect(serialized).not.toContain('privateContext');
    expect(serialized).not.toContain(
      privatePacket.contentHash,
    );
    expect(serialized).not.toContain(
      'Confidential assessment',
    );

    expect(result.headers.get('Cache-Control')).toBe(
      'no-store',
    );

    expect(result.headers.get('Referrer-Policy')).toBe(
      'no-referrer',
    );

    expect(db.calls).toHaveLength(1);
    expect(db.calls[0].values).toEqual([tokenHash]);
    expect(db.calls[0].values[0]).not.toBe(token);
  });

  it('revalidates the stored row on restore and server-side load', async () => {
    const privatePacket = await packet();

    const db = d1({
      packet_json: JSON.stringify(privatePacket),
      expires_at: now + 100,
      revoked_at: null,
    });

    const cookie = await signContextCookie({
      tokenHash,
      expiresAt: now + 60,
    }, secret);

    const restoreRequest = request({
      method: 'GET',
      headers: {
        Cookie: `private_context=${cookie}`,
      },
    });

    const restored = await handlePrivateContextSession(
      restoreRequest,
      environment(db),
      {
        now: () => now,
      },
    );

    expect(restored.status).toBe(200);
    expect(await restored.json()).toEqual(
      privatePacket.display,
    );

    const loaded = await loadPrivateContextForRequest(
      restoreRequest,
      environment(db),
      {
        now: () => now,
      },
    );

    expect(loaded).toEqual({
      packet: privatePacket,
      tokenHash,
    });

    expect(loaded.packet.privateContext.notes).toContain(
      'Confidential assessment.',
    );

    expect(db.calls).toHaveLength(2);
  });

  it('accepts only browser-shaped originless restores', async () => {
    const privatePacket = await packet();

    const cookie = await signContextCookie({
      tokenHash,
      expiresAt: now + 60,
    }, secret);

    const validDb = d1({
      packet_json: JSON.stringify(privatePacket),
      expires_at: now + 100,
      revoked_at: null,
    });

    const restored = await handlePrivateContextSession(
      browserRestoreRequest(cookie, {
        'Sec-Fetch-Site': 'same-origin',
      }),
      environment(validDb),
      {
        now: () => now,
      },
    );

    expect(restored.status).toBe(200);

    for (const headers of [
      {},
      {
        'Sec-Fetch-Site': 'same-site',
      },
      {
        Origin: 'https://evil.example',
        'Sec-Fetch-Site': 'same-origin',
      },
    ]) {
      const rejectedDb = d1(null);

      const rejected = await handlePrivateContextSession(
        browserRestoreRequest(cookie, headers),
        environment(rejectedDb),
        {
          now: () => now,
        },
      );

      expect(rejected.status).toBe(403);
      expect(rejectedDb.calls).toHaveLength(0);
    }
  });

  it('rejects invalid origins, bodies and bearer shapes before lookup', async () => {
    const db = d1(null);

    const cases = [
      request({
        headers: {
          Origin: 'https://evil.example',
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ token }),
      }),

      request({
        headers: {
          'Content-Type': 'text/plain',
        },
        body: JSON.stringify({ token }),
      }),

      request({
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          token,
          extra: true,
        }),
      }),

      request({
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          token: 'invalid',
        }),
      }),

      request({
        headers: {
          'Content-Type': 'application/json',
        },
        body: 'x'.repeat(257),
      }),
    ];

    for (const input of cases) {
      const result = await handlePrivateContextSession(
        input,
        environment(db),
        {
          now: () => now,
        },
      );

      expect(result.status).toBeGreaterThanOrEqual(400);
      expect(result.status).toBeLessThan(500);
    }

    expect(db.calls).toHaveLength(0);
  });

  it('uses canonical signed cookies and rejects tampering or expiry', async () => {
    const cookie = await signContextCookie({
      tokenHash,
      expiresAt: now + 10,
    }, secret);

    await expect(verifyContextCookie(
      cookie,
      secret,
      now,
    )).resolves.toEqual({
      tokenHash,
      expiresAt: now + 10,
    });

    await expect(verifyContextCookie(
      `${cookie}x`,
      secret,
      now,
    )).resolves.toBeNull();

    await expect(verifyContextCookie(
      cookie,
      secret,
      now + 10,
    )).resolves.toBeNull();

    await expect(signContextCookie({
      tokenHash: 'invalid',
      expiresAt: now,
    }, secret)).rejects.toThrow();
  });

  it('rechecks expiry, revocation and packet integrity', async () => {
    const privatePacket = await packet();

    const states = [
      null,

      {
        packet_json: JSON.stringify(privatePacket),
        expires_at: now,
        revoked_at: null,
      },

      {
        packet_json: JSON.stringify(privatePacket),
        expires_at: now + 100,
        revoked_at: now - 1,
      },

      {
        packet_json: '{invalid',
        expires_at: now + 100,
        revoked_at: null,
      },

      {
        packet_json: JSON.stringify({
          ...privatePacket,
          contentHash: '0'.repeat(64),
        }),
        expires_at: now + 100,
        revoked_at: null,
      },
    ];

    for (const row of states) {
      const result = await handlePrivateContextSession(
        request({
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ token }),
        }),
        environment(d1(row)),
        {
          now: () => now,
        },
      );

      expect(result.status).toBe(404);
    }
  });

  it('clears invalid sessions and supports explicit deletion', async () => {
    const invalid = await handlePrivateContextSession(
      request({
        method: 'GET',
        headers: {
          Cookie: 'private_context=tampered',
        },
      }),
      environment(d1(null)),
      {
        now: () => now,
      },
    );

    expect(invalid.status).toBe(404);
    expect(invalid.headers.get('Set-Cookie')).toContain(
      'Max-Age=0',
    );

    const deleted = await handlePrivateContextSession(
      request({
        method: 'DELETE',
      }),
      environment(d1(null)),
      {
        now: () => now,
      },
    );

    expect(deleted.status).toBe(204);
    expect(deleted.headers.get('Set-Cookie')).toContain(
      'Max-Age=0',
    );
  });

  it('returns unavailable rather than falling back to public mode', async () => {
    const result = await handlePrivateContextSession(
      request({
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ token }),
      }),
      environment(d1(null, {
        fail: true,
      })),
      {
        now: () => now,
      },
    );

    expect(result.status).toBe(503);
  });
});
