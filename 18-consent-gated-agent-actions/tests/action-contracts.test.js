import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  AgentActionValidationError,
  actionToolDefinitions,
  buildNotification,
  displayActionFields,
  parseConfirmedAction,
  parseDraftAction,
} from '../src/action-contracts.js';

const messagePayload = {
  message: 'Please send the architecture diagram.',
  contactName: 'Alex Example',
  contactEmail: 'alex@example.com',
  company: 'Example Company',
  role: 'Applied AI Engineer',
};

const meetingPayload = {
  message: 'Discuss the role and delivery expectations.',
  contactName: 'Alex Example',
  contactEmail: 'alex@example.com',
  company: 'Example Company',
  role: 'Applied AI Engineer',
  timezone: 'Europe/London',
  availability: 'Tuesday or Wednesday, 14:00–17:00 local time',
};

function draft(name, payload) {
  return parseDraftAction({
    name,
    arguments: JSON.stringify(payload),
  });
}

describe('bounded agent action contracts', () => {
  it.each([
    ['draft_contact_message', 'message', messagePayload],
    ['draft_meeting_request', 'meeting_request', meetingPayload],
  ])(
    'parses, normalizes, freezes and projects %s',
    (name, type, payload) => {
      const action = draft(name, {
        ...payload,
        message: `  ${payload.message}\r\nThanks.  `,
      });

      expect(action).toEqual({
        type,
        payload: {
          ...payload,
          message: `${payload.message}\nThanks.`,
        },
      });

      expect(Object.isFrozen(action)).toBe(true);
      expect(Object.isFrozen(action.payload)).toBe(true);

      expect(displayActionFields(action)).toEqual(
        expect.arrayContaining([
          {
            label: 'Message',
            value: `${payload.message}\nThanks.`,
          },
          {
            label: 'Contact name',
            value: payload.contactName,
          },
          {
            label: 'Contact email',
            value: payload.contactEmail,
          },
          {
            label: 'Company',
            value: payload.company,
          },
          {
            label: 'Role',
            value: payload.role,
          },
        ]),
      );
    },
  );

  it('publishes exactly two strict draft-only tools', () => {
    const tools = actionToolDefinitions();

    expect(tools.map((tool) => tool.name)).toEqual([
      'draft_contact_message',
      'draft_meeting_request',
    ]);

    expect(Object.isFrozen(tools)).toBe(true);

    for (const tool of tools) {
      expect(tool.type).toBe('function');
      expect(tool.description).toMatch(/draft only/iu);
      expect(tool.description).toMatch(/visible confirmation/iu);
      expect(tool.description).toMatch(/never claim completion/iu);
      expect(tool.parameters.additionalProperties).toBe(false);
    }

    expect(tools[0].parameters.required).toEqual(
      Object.keys(messagePayload),
    );

    expect(tools[1].parameters.required).toEqual(
      Object.keys(meetingPayload),
    );
  });

  it.each([
    [
      'unknown tool',
      () => parseDraftAction({
        name: 'send_email',
        arguments: '{}',
      }),
    ],
    [
      'malformed JSON',
      () => parseDraftAction({
        name: 'draft_contact_message',
        arguments: '{',
      }),
    ],
    [
      'extra property',
      () => draft('draft_contact_message', {
        ...messagePayload,
        recipient: 'other@example.com',
      }),
    ],
    [
      'oversized message',
      () => draft('draft_contact_message', {
        ...messagePayload,
        message: 'x'.repeat(1201),
      }),
    ],
    [
      'invalid email',
      () => draft('draft_contact_message', {
        ...messagePayload,
        contactEmail: 'not-an-email',
      }),
    ],
    [
      'control content',
      () => draft('draft_contact_message', {
        ...messagePayload,
        message: 'Hello\u0000there',
      }),
    ],
    [
      'HTML content',
      () => draft('draft_contact_message', {
        ...messagePayload,
        message: '<strong>Hello</strong>',
      }),
    ],
    [
      'missing timezone',
      () => draft('draft_meeting_request', {
        ...meetingPayload,
        timezone: '',
      }),
    ],
  ])('rejects %s', (_name, parse) => {
    expect(parse).toThrow(AgentActionValidationError);
    expect(parse).toThrow('invalid agent action');
  });

  it('requires an explicit confirmed-action envelope', () => {
    expect(parseConfirmedAction({
      toolCallId: 'call_action-1',
      type: 'meeting_request',
      payload: meetingPayload,
    })).toEqual({
      toolCallId: 'call_action-1',
      type: 'meeting_request',
      payload: meetingPayload,
    });

    expect(() => parseConfirmedAction({
      toolCallId: 'bad call id',
      type: 'message',
      payload: messagePayload,
    })).toThrow(AgentActionValidationError);

    expect(() => parseConfirmedAction({
      toolCallId: 'call-2',
      type: 'message',
      payload: meetingPayload,
    })).toThrow(AgentActionValidationError);
  });

  it('builds a fixed-header plain-text notification', () => {
    const action = parseConfirmedAction({
      toolCallId: 'call_action-1',
      type: 'message',
      payload: messagePayload,
    });

    const notification = buildNotification({
      action,
      application: {
        company: 'Authoritative Company',
        role: 'Authoritative Role',
      },
      receipt: 'act_opaque-receipt',
      createdAt: '2026-08-02T12:00:00.000Z',
    });

    expect(notification).toEqual(
      expect.objectContaining({
        subject: 'Agent contact message confirmed',
      }),
    );

    expect(Object.keys(notification)).toEqual([
      'subject',
      'text',
    ]);

    expect(notification.subject).not.toContain(
      messagePayload.contactName,
    );

    expect(notification.subject).not.toContain(
      messagePayload.contactEmail,
    );

    expect(notification.text).toContain(
      'Action: Contact message',
    );

    expect(notification.text).toContain(
      'Receipt: act_opaque-receipt',
    );

    expect(notification.text).toContain(
      'Recorded at (UTC): 2026-08-02T12:00:00.000Z',
    );

    expect(notification.text).toContain(
      'Contact name: Alex Example',
    );

    expect(notification.text).toContain(
      'Contact email: alex@example.com',
    );

    expect(notification.text).toContain(
      'Company: Authoritative Company',
    );

    expect(notification.text).toContain(
      'Role: Authoritative Role',
    );
  });

  it('defines durable idempotency, limits and expiry', async () => {
    const migration = await readFile(
      resolve('migrations/0001_agent_actions.sql'),
      'utf8',
    );

    expect(migration).toContain(
      'idempotency_key TEXT NOT NULL UNIQUE',
    );

    expect(migration).toContain(
      'UNIQUE(session_nonce_hash, session_slot)',
    );

    expect(migration).toContain(
      'expires_at INTEGER NOT NULL',
    );

    expect(migration).toContain(
      'CREATE INDEX agent_actions_expiry',
    );
  });
});
