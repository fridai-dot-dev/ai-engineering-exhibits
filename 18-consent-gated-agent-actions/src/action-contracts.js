import { z } from 'zod';

const CONTROL_CONTENT = /[\u0000-\u0009\u000B-\u001F\u007F]/u;
const HTML_TAG = /<\/?[a-z][^>]*>/iu;
const SCRIPT_TAG = /<\s*script\b/iu;
const TOOL_NAMES = {
  draft_contact_message: 'message',
  draft_meeting_request: 'meeting_request',
};

export class AgentActionValidationError extends Error {
  constructor() {
    super('invalid agent action');
    this.name = 'AgentActionValidationError';
  }
}

function invalidAction() {
  throw new AgentActionValidationError();
}

function deepFreeze(value) {
  if (!value || typeof value !== 'object' || Object.isFrozen(value)) return value;
  for (const child of Object.values(value)) deepFreeze(child);
  return Object.freeze(value);
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function normalizeText(value) {
  if (typeof value !== 'string') invalidAction();
  const normalized = value.replace(/\r\n?/gu, '\n').trim();
  if (!normalized || CONTROL_CONTENT.test(normalized) || HTML_TAG.test(normalized) || SCRIPT_TAG.test(normalized)) invalidAction();
  return normalized;
}

function normalizeObject(raw) {
  if (!isPlainObject(raw)) invalidAction();
  return Object.fromEntries(Object.entries(raw).map(([key, value]) => [key, normalizeText(value)]));
}

const textField = (maximum) => z.string().min(1).max(maximum);
const emailField = textField(254).email();
const messagePayloadSchema = z.object({
  message: textField(1200),
  contactName: textField(120),
  contactEmail: emailField,
  company: textField(160),
  role: textField(160),
}).strict();
const meetingPayloadSchema = messagePayloadSchema.extend({
  timezone: textField(64),
  availability: textField(600),
}).strict();
const confirmedEnvelopeSchema = z.object({
  toolCallId: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/u),
  type: z.enum(['message', 'meeting_request']),
  payload: z.unknown(),
}).strict();
const applicationSchema = z.object({
  company: textField(160),
  role: textField(160),
}).strict();

function parsePayload(type, raw) {
  const schema = type === 'message' ? messagePayloadSchema : type === 'meeting_request' ? meetingPayloadSchema : null;
  if (!schema) invalidAction();
  const parsed = schema.safeParse(normalizeObject(raw));
  if (!parsed.success) invalidAction();
  return parsed.data;
}

function actionFrom(type, payload) {
  return deepFreeze({ type, payload: parsePayload(type, payload) });
}

export function parseDraftAction({ name, arguments: rawArguments } = {}) {
  const type = TOOL_NAMES[name];
  if (!type || typeof rawArguments !== 'string') invalidAction();
  let payload;
  try {
    payload = JSON.parse(rawArguments);
  } catch {
    invalidAction();
  }
  return actionFrom(type, payload);
}

export function parseConfirmedAction(raw) {
  const envelope = confirmedEnvelopeSchema.safeParse(raw);
  if (!envelope.success) invalidAction();
  return deepFreeze({
    toolCallId: envelope.data.toolCallId,
    ...actionFrom(envelope.data.type, envelope.data.payload),
  });
}

const commonParameters = {
  message: { type: 'string', minLength: 1, maxLength: 1200 },
  contactName: { type: 'string', minLength: 1, maxLength: 120 },
  contactEmail: { type: 'string', format: 'email', minLength: 1, maxLength: 254 },
  company: { type: 'string', minLength: 1, maxLength: 160 },
  role: { type: 'string', minLength: 1, maxLength: 160 },
};

const actionTools = deepFreeze([
  {
    type: 'function',
    name: 'draft_contact_message',
    description: 'Draft only a contact message for the owner. Requires visible confirmation and must never claim completion from this call.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['message', 'contactName', 'contactEmail', 'company', 'role'],
      properties: commonParameters,
    },
  },
  {
    type: 'function',
    name: 'draft_meeting_request',
    description: 'Draft only a meeting request for the owner. Requires visible confirmation and must never claim completion from this call.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['message', 'contactName', 'contactEmail', 'company', 'role', 'timezone', 'availability'],
      properties: {
        ...commonParameters,
        timezone: { type: 'string', minLength: 1, maxLength: 64 },
        availability: { type: 'string', minLength: 1, maxLength: 600 },
      },
    },
  },
]);

export function actionToolDefinitions() {
  return actionTools;
}

export function displayActionFields(action) {
  const parsed = actionFrom(action?.type, action?.payload);
  const fields = [
    ['Message', parsed.payload.message],
    ['Contact name', parsed.payload.contactName],
    ['Contact email', parsed.payload.contactEmail],
    ['Company', parsed.payload.company],
    ['Role', parsed.payload.role],
  ];
  if (parsed.type === 'meeting_request') {
    fields.push(['Timezone', parsed.payload.timezone], ['Availability', parsed.payload.availability]);
  }
  return deepFreeze(fields.map(([label, value]) => ({ label, value })));
}

function normalizedApplication(application, fallback) {
  if (application === null || application === undefined) return fallback;
  const parsed = applicationSchema.safeParse(normalizeObject(application));
  if (!parsed.success) invalidAction();
  return parsed.data;
}

function normalizedReceipt(receipt) {
  const value = normalizeText(receipt);
  if (!/^[A-Za-z0-9_-]{1,128}$/u.test(value)) invalidAction();
  return value;
}

function normalizedUtcTime(createdAt) {
  const timestamp = typeof createdAt === 'number' ? createdAt : Date.parse(createdAt);
  if (!Number.isFinite(timestamp)) invalidAction();
  return new Date(timestamp).toISOString();
}

export function buildNotification({ action, application = null, receipt, createdAt } = {}) {
  let confirmed;
  try {
    confirmed = parseConfirmedAction(action);
  } catch {
    invalidAction();
  }
  const attribution = normalizedApplication(application, {
    company: confirmed.payload.company,
    role: confirmed.payload.role,
  });
  const fields = [
    ['Action', confirmed.type === 'message' ? 'Contact message' : 'Meeting request'],
    ['Receipt', normalizedReceipt(receipt)],
    ['Recorded at (UTC)', normalizedUtcTime(createdAt)],
    ['Message', confirmed.payload.message],
    ['Contact name', confirmed.payload.contactName],
    ['Contact email', confirmed.payload.contactEmail],
    ['Company', attribution.company],
    ['Role', attribution.role],
  ];
  if (confirmed.type === 'meeting_request') {
    fields.push(['Timezone', confirmed.payload.timezone], ['Availability', confirmed.payload.availability]);
  }
  return deepFreeze({
    subject: confirmed.type === 'message' ? 'Agent contact message confirmed' : 'Agent meeting request confirmed',
    text: fields.map(([label, value]) => `${label}: ${value}`).join('\n'),
  });
}
