import { webcrypto } from 'node:crypto';
import { describe, expect, it, vi } from 'vitest';
import {
  handleAgentAction,
  signActionCookie,
  verifyActionCookie,
} from '../worker/action-handler.js';

globalThis.crypto ??= webcrypto;

const secret = 'a-local-test-secret-with-at-least-32-bytes';
const now = 1_800_000_000;
const ip = '198.51.100.7';
const safetyIdentifier = 'a'.repeat(64);

const messagePayload = {
  message: 'Please send the architecture diagram.',
  contactName: 'Alex Example',
  contactEmail: 'alex@example.com',
  company: 'Example Company',
  role: 'Applied AI Engineer',
};

const meetingPayload = {
  ...messagePayload,
  message: 'Discuss the role and delivery expectations.',
  timezone: 'Europe/London',
  availability: 'Tuesday or Wednesday, 14:00–17:00 local time',
};

function normalizedSql(sql) {
  return sql.replace(/\s+/gu, ' ').trim();
}

function fakeD1({ failInsert = false } = {}) {
  const rows = [];

  return {
    rows,

    prepare: vi.fn((rawSql) => {
      const sql = normalizedSql(rawSql);

      return {
        bind: vi.fn((...values) => ({
          first: vi.fn(async () => {
            if (sql.includes('WHERE idempotency_key = ?')) {
              return rows.find(
                (row) => row.idempotency_key === values[0],
              ) ?? null;
            }

            throw new Error('unexpected D1 read');
          }),

          run: vi.fn(async () => {
            if (
              sql.startsWith(
                'INSERT OR IGNORE INTO agent_actions',
              )
            ) {
              if (failInsert) {
                throw new Error('D1 unavailable');
              }

              const [
                id,
                idempotencyKey,
                nonceHash,
                slot,
                actionType,
                payloadJson,
                createdAt,
                expiresAt,
              ] = values;

              const conflicts = rows.some(
                (row) => (
                  row.idempotency_key === idempotencyKey
                  || (
                    row.session_nonce_hash === nonceHash
                    && row.session_slot === slot
                  )
                ),
              );

              if (conflicts) {
                return { meta: { changes: 0 } };
              }

              rows.push({
                id,
                idempotency_key: idempotencyKey,
                session_nonce_hash: nonceHash,
                session_slot: slot,
                action_type: actionType,
                payload_json: payloadJson,
                status: 'recorded',
                notification_status: 'pending',
                notification_message_id: null,
                created_at: createdAt,
                expires_at: expiresAt,
              });

              return { meta: { changes: 1 } };
            }

            if (
              sql.startsWith(
                'UPDATE agent_actions SET notification_status',
              )
            ) {
              const [
                notificationStatus,
                messageId,
                id,
              ] = values;

              const row = rows.find(
                (candidate) => candidate.id === id,
              );

              if (!row) {
                return { meta: { changes: 0 } };
              }

              row.notification_status = notificationStatus;
              row.notification_message_id = messageId;

              return { meta: { changes: 1 } };
            }

            if (
              sql.startsWith(
                'DELETE FROM agent_actions',
              )
            ) {
              const cutoff = values[0];

              for (
                let index = rows.length - 1;
                index >= 0;
                index -= 1
              ) {
                if (rows[index].expires_at <= cutoff) {
                  rows.splice(index, 1);
                }
              }

              return { meta: { changes: 1 } };
            }

            throw new Error('unexpected D1 write');
          }),
        })),
      };
    }),
  };
}

function environment(
  db,
  notify = vi.fn(async () => ({
    messageId: 'mail_123',
  })),
) {
  return {
    ACTION_DB: db,
    ACTION_COOKIE_SECRET: secret,
    ACTION_SAFETY_SALT: 'local-safety-salt-for-tests',
    ACTION_RECIPIENT: 'owner@example.com',
    ACTION_SENDER: 'agent@example.com',
    ACTION_NOTIFY: {
      send: notify,
    },
  };
}

function dependencies(overrides = {}) {
  let serial = 0;

  return {
    now: () => now,
    safetyIdentifier: vi.fn(
      async () => safetyIdentifier,
    ),
    randomUUID: () => (
      `00000000-0000-4000-8000-${
        String(++serial).padStart(12, '0')
      }`
    ),
    ...overrides,
  };
}

async function actionCookie(overrides = {}) {
  return signActionCookie({
    nonce: 'action-nonce-123',
    safetyIdentifier,
    expiresAt: now + 300,
    ...overrides,
  }, secret);
}

async function actionRequest({
  body = {
    toolCallId: 'call_action-1',
    type: 'message',
    payload: messagePayload,
  },
  headers = {},
  ...overrides
} = {}) {
  const cookie = await actionCookie();

  return new Request('https://agent.example/api/actions', {
    method: 'POST',
    body: JSON.stringify(body),
    headers: {
      Origin: 'https://agent.example',
      'Content-Type': 'application/json',
      'CF-Connecting-IP': ip,
      Cookie: `agent_action=${cookie}`,
      ...headers,
    },
    ...overrides,
  });
}

describe('agent action authorization', () => {
  it('signs and verifies a short-lived bound cookie', async () => {
    const cookie = await actionCookie();

    await expect(verifyActionCookie(cookie, {
      safetyIdentifier,
      secret,
      now,
    })).resolves.toEqual({
      nonce: 'action-nonce-123',
      expiresAt: now + 300,
    });

    await expect(verifyActionCookie(
      `${cookie}x`,
      {
        safetyIdentifier,
        secret,
        now,
      },
    )).resolves.toBeNull();

    await expect(verifyActionCookie(
      cookie,
      {
        safetyIdentifier: 'b'.repeat(64),
        secret,
        now,
      },
    )).resolves.toBeNull();

    await expect(verifyActionCookie(
      await actionCookie({ expiresAt: now }),
      {
        safetyIdentifier,
        secret,
        now,
      },
    )).resolves.toBeNull();
  });

  it('rejects unauthorized and malformed requests', async () => {
    const db = fakeD1();
    const notify = vi.fn();
    const env = environment(db, notify);

    const cases = [
      new Request(
        'https://agent.example/api/actions',
        {
          method: 'POST',
          headers: {
            Origin: 'https://agent.example',
            'Content-Type': 'application/json',
            'CF-Connecting-IP': ip,
          },
          body: '{}',
        },
      ),

      await actionRequest({
        headers: {
          Origin: 'https://evil.example',
        },
      }),

      await actionRequest({
        headers: {
          'Content-Type': 'text/plain',
        },
      }),

      await actionRequest({
        body: 'not an action',
      }),

      await actionRequest({
        body: {
          toolCallId: 'call-1',
          type: 'message',
          payload: {
            ...messagePayload,
            recipient: 'other@example.com',
          },
        },
      }),

      await actionRequest({
        body: 'x'.repeat(4097),
      }),
    ];

    for (const request of cases) {
      const result = await handleAgentAction(
        request,
        env,
        dependencies(),
      );

      expect(result.status).toBeGreaterThanOrEqual(400);
      expect(result.status).toBeLessThan(500);
    }

    expect(db.rows).toEqual([]);
    expect(notify).not.toHaveBeenCalled();
  });
});

describe('agent action recording', () => {
  it('records once, sends to fixed addresses and returns an opaque receipt', async () => {
    const db = fakeD1();

    const notify = vi.fn(async () => ({
      messageId: 'mail_123',
    }));

    const result = await handleAgentAction(
      await actionRequest(),
      environment(db, notify),
      dependencies(),
    );

    const body = await result.json();

    expect(result.status).toBe(201);

    expect(body).toEqual({
      receipt: 'act_00000000-0000-4000-8000-000000000001',
      status: 'recorded',
      notification: 'sent',
    });

    expect(db.rows).toHaveLength(1);

    expect(db.rows[0]).toMatchObject({
      session_slot: 1,
      action_type: 'message',
      notification_status: 'sent',
      notification_message_id: 'mail_123',
    });

    expect(JSON.parse(db.rows[0].payload_json)).toEqual(
      messagePayload,
    );

    expect(notify).toHaveBeenCalledWith({
      to: 'owner@example.com',
      from: 'agent@example.com',
      subject: 'Agent contact message confirmed',
      text: expect.stringContaining(
        'Contact email: alex@example.com',
      ),
    });

    expect(JSON.stringify(body)).not.toContain(ip);
    expect(JSON.stringify(body)).not.toContain(
      messagePayload.contactEmail,
    );
  });

  it('is idempotent and caps a session at two actions', async () => {
    const db = fakeD1();

    const notify = vi.fn(async () => ({
      messageId: 'mail_123',
    }));

    const env = environment(db, notify);
    const deps = dependencies();

    const first = await handleAgentAction(
      await actionRequest({
        body: {
          toolCallId: 'call_action-1',
          type: 'message',
          payload: messagePayload,
        },
      }),
      env,
      deps,
    );

    const firstBody = await first.json();

    const retry = await handleAgentAction(
      await actionRequest({
        body: {
          toolCallId: 'call_action-1',
          type: 'message',
          payload: messagePayload,
        },
      }),
      env,
      deps,
    );

    const second = await handleAgentAction(
      await actionRequest({
        body: {
          toolCallId: 'call_action-2',
          type: 'meeting_request',
          payload: meetingPayload,
        },
      }),
      env,
      deps,
    );

    const third = await handleAgentAction(
      await actionRequest({
        body: {
          toolCallId: 'call_action-3',
          type: 'message',
          payload: messagePayload,
        },
      }),
      env,
      deps,
    );

    expect(first.status).toBe(201);
    expect(retry.status).toBe(200);
    expect(await retry.json()).toEqual(firstBody);
    expect(second.status).toBe(201);
    expect(third.status).toBe(429);

    expect(
      db.rows.map((row) => row.session_slot),
    ).toEqual([1, 2]);

    expect(notify).toHaveBeenCalledTimes(2);
  });

  it('records notification failure but never sends after insert failure', async () => {
    const notificationFailure = fakeD1();

    const failedNotification = vi.fn(async () => {
      throw new Error('notification provider unavailable');
    });

    const recorded = await handleAgentAction(
      await actionRequest(),
      environment(
        notificationFailure,
        failedNotification,
      ),
      dependencies(),
    );

    expect(recorded.status).toBe(201);

    expect(await recorded.json()).toEqual(
      expect.objectContaining({
        status: 'recorded',
        notification: 'failed',
      }),
    );

    expect(notificationFailure.rows[0]).toMatchObject({
      notification_status: 'failed',
      notification_message_id: null,
    });

    const insertFailure = fakeD1({
      failInsert: true,
    });

    const notify = vi.fn();

    const unavailable = await handleAgentAction(
      await actionRequest(),
      environment(insertFailure, notify),
      dependencies(),
    );

    expect(unavailable.status).toBe(503);
    expect(await unavailable.text()).toBe(
      '{"error":"unavailable"}',
    );

    expect(notify).not.toHaveBeenCalled();
  });
});
