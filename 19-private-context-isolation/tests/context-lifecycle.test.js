import { webcrypto } from 'node:crypto';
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
  createBearerToken,
  hashBearerToken,
  publishPrivateContext,
  refreshPrivateContext,
  revokePrivateContext,
} from '../scripts/context-lifecycle.mjs';

globalThis.crypto ??= webcrypto;

const now = Date.UTC(2026, 7, 4, 10, 0, 0);
const nowSeconds = Math.floor(now / 1_000);

async function packet(overrides = {}) {
  return compileContextPacket({
    contextId: 'example-ai-engineer',
    organization: 'Example Organization',
    role: 'AI Engineer',
    greeting: 'Welcome.',
    suggestedQuestions: [
      'Which project is most relevant?',
      'What are the strongest signals?',
      'Where are the trade-offs?',
    ],
    privateNotes: [
      'Confidential assessment.',
    ],
    sourceText: 'Private source material.',
    evidenceIds: [
      'case-realtime-agent',
    ],
    generatedAt: '2026-08-04T10:00:00.000Z',
    ...overrides,
  });
}

function database({
  changes = 1,
} = {}) {
  const calls = [];

  return {
    calls,

    prepare: vi.fn((sql) => ({
      bind: vi.fn((...values) => ({
        run: vi.fn(async () => {
          calls.push({
            sql: sql.replace(/\s+/gu, ' ').trim(),
            values,
          });

          return {
            meta: {
              changes,
            },
          };
        }),
      })),
    })),
  };
}

describe('private context lifecycle', () => {
  it('creates a 256-bit bearer and hashes it before storage', () => {
    const token = createBearerToken(
      () => new Uint8Array(32).fill(7),
    );

    expect(token).toMatch(/^[A-Za-z0-9_-]{43}$/u);

    const hash = hashBearerToken(token);

    expect(hash).toMatch(/^[a-f0-9]{64}$/u);
    expect(hash).not.toContain(token);
  });

  it('publishes only the token hash and returns the bearer once', async () => {
    const privatePacket = await packet();
    const db = database();

    const result = await publishPrivateContext({
      packet: privatePacket,
      db,
      now,
      lifetimeSeconds: 3_600,
      randomBytes: () => new Uint8Array(32).fill(9),
    });

    expect(result.token).toMatch(
      /^[A-Za-z0-9_-]{43}$/u,
    );

    expect(result.expiresAt).toBe(
      nowSeconds + 3_600,
    );

    expect(db.calls).toHaveLength(1);

    const [
      storedHash,
      contextId,
      contentHash,
      packetJson,
      createdAt,
      updatedAt,
      expiresAt,
    ] = db.calls[0].values;

    expect(storedHash).toBe(
      hashBearerToken(result.token),
    );

    expect(storedHash).not.toBe(result.token);
    expect(contextId).toBe(privatePacket.contextId);
    expect(contentHash).toBe(privatePacket.contentHash);
    expect(JSON.parse(packetJson)).toEqual(privatePacket);
    expect(createdAt).toBe(nowSeconds);
    expect(updatedAt).toBe(nowSeconds);
    expect(expiresAt).toBe(nowSeconds + 3_600);
  });

  it('refreshes and revokes by hashed bearer token', async () => {
    const privatePacket = await packet();
    const token = createBearerToken(
      () => new Uint8Array(32).fill(11),
    );

    const refreshDb = database();

    const refreshed = await refreshPrivateContext({
      token,
      packet: privatePacket,
      db: refreshDb,
      now,
      lifetimeSeconds: 7_200,
    });

    expect(refreshed).toEqual({
      token,
      expiresAt: nowSeconds + 7_200,
    });

    expect(
      refreshDb.calls[0].values.at(-1),
    ).toBe(hashBearerToken(token));

    const revokeDb = database();

    const revoked = await revokePrivateContext({
      token,
      db: revokeDb,
      now,
    });

    expect(revoked).toEqual({
      revoked: true,
      revokedAt: nowSeconds,
    });

    expect(revokeDb.calls[0].values).toEqual([
      nowSeconds,
      hashBearerToken(token),
    ]);
  });

  it('fails closed on invalid tokens or unchanged writes', async () => {
    expect(() => hashBearerToken('invalid')).toThrow(
      'invalid bearer token',
    );

    expect(() => createBearerToken(
      () => new Uint8Array(16),
    )).toThrow('32 bytes');

    await expect(publishPrivateContext({
      packet: await packet(),
      db: database({
        changes: 0,
      }),
      now,
      randomBytes: () => new Uint8Array(32).fill(13),
    })).rejects.toThrow('publication failed');

    await expect(revokePrivateContext({
      token: createBearerToken(
        () => new Uint8Array(32).fill(15),
      ),
      db: database({
        changes: 0,
      }),
      now,
    })).rejects.toThrow('revocation failed');
  });
});
