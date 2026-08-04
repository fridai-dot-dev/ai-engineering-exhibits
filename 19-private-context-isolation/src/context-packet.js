const MAX_PACKET_CHARACTERS = 24_000;
const MAX_SOURCE_CHARACTERS = 18_000;
const encoder = new TextEncoder();

const TOP_LEVEL_KEYS = [
  'schemaVersion',
  'contextId',
  'display',
  'privateContext',
  'evidenceIds',
  'contentHash',
  'generatedAt',
];

const DISPLAY_KEYS = [
  'organization',
  'role',
  'greeting',
  'suggestedQuestions',
];

const PRIVATE_KEYS = [
  'notes',
  'sourceText',
];

export class ContextPacketError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ContextPacketError';
  }
}

function packetError(message) {
  throw new ContextPacketError(message);
}

function isPlainObject(value) {
  if (
    value === null
    || typeof value !== 'object'
    || Array.isArray(value)
  ) {
    return false;
  }

  const prototype = Object.getPrototypeOf(value);

  return (
    prototype === Object.prototype
    || prototype === null
  );
}

function assertJsonCompatible(value, label = 'value') {
  if (
    value === null
    || typeof value === 'boolean'
    || typeof value === 'string'
  ) {
    return;
  }

  if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      packetError(`${label} must be JSON-compatible`);
    }

    return;
  }

  if (Array.isArray(value)) {
    value.forEach((item, index) => {
      assertJsonCompatible(item, `${label}[${index}]`);
    });

    return;
  }

  if (isPlainObject(value)) {
    for (const [key, child] of Object.entries(value)) {
      assertJsonCompatible(child, `${label}.${key}`);
    }

    return;
  }

  packetError(`${label} must be JSON-compatible`);
}

function cloneJson(value, label = 'value') {
  assertJsonCompatible(value, label);

  return JSON.parse(JSON.stringify(value));
}

function assertExactKeys(value, keys, label) {
  if (!isPlainObject(value)) {
    packetError(`${label} must be an object`);
  }

  const actual = Object.keys(value);

  const unknown = actual.find(
    (key) => !keys.includes(key),
  );

  if (unknown) {
    packetError(`${label} has unknown field: ${unknown}`);
  }

  const missing = keys.find(
    (key) => !Object.hasOwn(value, key),
  );

  if (missing) {
    packetError(`${label} is missing field: ${missing}`);
  }
}

function assertNoProhibitedControl(value, label) {
  const normalizedNewlines = value.replace(/\r\n?/gu, '\n');

  if (
    /[\u0000-\u0009\u000B-\u001F\u007F]/u
      .test(normalizedNewlines)
  ) {
    packetError(
      `${label} contains a prohibited control character`,
    );
  }
}

function normalizeProse(
  value,
  label,
  {
    maximum,
    allowEmpty = false,
    canonical = false,
  } = {},
) {
  if (typeof value !== 'string') {
    packetError(`${label} must be a string`);
  }

  assertNoProhibitedControl(value, label);

  const normalized = value
    .replace(/\r\n?/gu, '\n')
    .split('\n')
    .map((line) => line.replace(/[ \t]+$/gu, ''))
    .join('\n')
    .replace(/\n{3,}/gu, '\n\n')
    .trim();

  if (!allowEmpty && !normalized) {
    packetError(`${label} must not be empty`);
  }

  if (
    Number.isSafeInteger(maximum)
    && normalized.length > maximum
  ) {
    packetError(
      `${label} must be at most ${maximum} characters`,
    );
  }

  if (canonical && value !== normalized) {
    packetError(`${label} must be normalized`);
  }

  return normalized;
}

function normalizeContextId(value, { canonical = false } = {}) {
  const normalized = normalizeProse(
    value,
    'contextId',
    {
      maximum: 96,
      canonical,
    },
  );

  if (!/^[a-z0-9][a-z0-9-]{2,95}$/u.test(normalized)) {
    packetError(
      'contextId must be a lowercase URL-safe identifier',
    );
  }

  return normalized;
}

function normalizeStringArray(
  value,
  label,
  {
    minimum = 0,
    maximum,
    itemMaximum,
    canonical = false,
  } = {},
) {
  if (!Array.isArray(value)) {
    packetError(`${label} must be an array`);
  }

  if (value.length < minimum || value.length > maximum) {
    packetError(
      `${label} must contain ${minimum} to ${maximum} items`,
    );
  }

  const normalized = value.map((item, index) => (
    normalizeProse(
      item,
      `${label}[${index}]`,
      {
        maximum: itemMaximum,
        canonical,
      },
    )
  ));

  if (new Set(normalized).size !== normalized.length) {
    packetError(`${label} must not contain duplicates`);
  }

  return normalized;
}

function normalizeEvidenceIds(
  value,
  { canonical = false } = {},
) {
  const ids = normalizeStringArray(
    value,
    'evidenceIds',
    {
      minimum: 1,
      maximum: 8,
      itemMaximum: 128,
      canonical,
    },
  );

  for (const id of ids) {
    if (!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/u.test(id)) {
      packetError(
        'evidenceIds must contain URL-safe identifiers',
      );
    }
  }

  return ids;
}

function normalizeTimestamp(value, label) {
  if (typeof value !== 'string') {
    packetError(`${label} must be an ISO timestamp`);
  }

  assertNoProhibitedControl(value, label);

  if (
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z$/u
      .test(value)
    || !Number.isFinite(Date.parse(value))
  ) {
    packetError(`${label} must be an ISO UTC timestamp`);
  }

  return value;
}

function deepFreeze(value) {
  if (
    value === null
    || typeof value !== 'object'
    || Object.isFrozen(value)
  ) {
    return value;
  }

  for (const child of Object.values(value)) {
    deepFreeze(child);
  }

  return Object.freeze(value);
}

function bytesToHex(bytes) {
  return [...new Uint8Array(bytes)]
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

function assertPacketSize(core) {
  const characters = JSON.stringify(core).length;

  if (characters > MAX_PACKET_CHARACTERS) {
    packetError(
      `context packet exceeds ${MAX_PACKET_CHARACTERS} characters`,
    );
  }
}

async function hashCore(core) {
  if (!globalThis.crypto?.subtle) {
    packetError(
      'Web Crypto is required to hash a context packet',
    );
  }

  const digest = await crypto.subtle.digest(
    'SHA-256',
    encoder.encode(JSON.stringify(core)),
  );

  return bytesToHex(digest);
}

function normalizeDisplay(
  display,
  { canonical = false } = {},
) {
  assertExactKeys(display, DISPLAY_KEYS, 'display');

  return {
    organization: normalizeProse(
      display.organization,
      'display.organization',
      {
        maximum: 160,
        canonical,
      },
    ),

    role: normalizeProse(
      display.role,
      'display.role',
      {
        maximum: 160,
        canonical,
      },
    ),

    greeting: normalizeProse(
      display.greeting,
      'display.greeting',
      {
        maximum: 320,
        canonical,
      },
    ),

    suggestedQuestions: normalizeStringArray(
      display.suggestedQuestions,
      'display.suggestedQuestions',
      {
        minimum: 3,
        maximum: 6,
        itemMaximum: 180,
        canonical,
      },
    ),
  };
}

function normalizePrivateContext(
  privateContext,
  { canonical = false } = {},
) {
  assertExactKeys(
    privateContext,
    PRIVATE_KEYS,
    'privateContext',
  );

  return {
    notes: normalizeStringArray(
      privateContext.notes,
      'privateContext.notes',
      {
        minimum: 0,
        maximum: 8,
        itemMaximum: 1_000,
        canonical,
      },
    ),

    sourceText: normalizeProse(
      privateContext.sourceText,
      'privateContext.sourceText',
      {
        maximum: MAX_SOURCE_CHARACTERS,
        canonical,
      },
    ),
  };
}

function normalizedCore(
  {
    schemaVersion,
    contextId,
    display,
    privateContext,
    evidenceIds,
  },
  { canonical = false } = {},
) {
  if (schemaVersion !== 1) {
    packetError('schemaVersion must be 1');
  }

  const core = {
    schemaVersion: 1,

    contextId: normalizeContextId(
      contextId,
      { canonical },
    ),

    display: normalizeDisplay(
      display,
      { canonical },
    ),

    privateContext: normalizePrivateContext(
      privateContext,
      { canonical },
    ),

    evidenceIds: normalizeEvidenceIds(
      evidenceIds,
      { canonical },
    ),
  };

  assertPacketSize(core);

  return core;
}

export async function computeContextContentHash(core) {
  const cloned = cloneJson(core, 'context core');
  const normalized = normalizedCore(
    cloned,
    { canonical: true },
  );

  return hashCore(normalized);
}

export async function compileContextPacket(input) {
  const source = cloneJson(input, 'context packet input');

  assertExactKeys(
    source,
    [
      'contextId',
      'organization',
      'role',
      'greeting',
      'suggestedQuestions',
      'privateNotes',
      'sourceText',
      'evidenceIds',
      'generatedAt',
    ],
    'context packet input',
  );

  const core = normalizedCore({
    schemaVersion: 1,

    contextId: source.contextId,

    display: {
      organization: source.organization,
      role: source.role,
      greeting: source.greeting,
      suggestedQuestions: source.suggestedQuestions,
    },

    privateContext: {
      notes: source.privateNotes,
      sourceText: source.sourceText,
    },

    evidenceIds: source.evidenceIds,
  });

  const packet = {
    ...core,
    contentHash: await hashCore(core),
    generatedAt: normalizeTimestamp(
      source.generatedAt,
      'generatedAt',
    ),
  };

  return deepFreeze(cloneJson(packet));
}

export async function validateContextPacket(raw) {
  const packet = cloneJson(raw, 'context packet');

  assertExactKeys(
    packet,
    TOP_LEVEL_KEYS,
    'context packet',
  );

  const core = normalizedCore({
    schemaVersion: packet.schemaVersion,
    contextId: packet.contextId,
    display: packet.display,
    privateContext: packet.privateContext,
    evidenceIds: packet.evidenceIds,
  }, {
    canonical: true,
  });

  if (!/^[a-f0-9]{64}$/u.test(packet.contentHash)) {
    packetError(
      'contentHash must be a lowercase SHA-256 hash',
    );
  }

  if (packet.contentHash !== await hashCore(core)) {
    packetError('context packet content hash mismatch');
  }

  const validated = {
    ...core,
    contentHash: packet.contentHash,
    generatedAt: normalizeTimestamp(
      packet.generatedAt,
      'generatedAt',
    ),
  };

  return deepFreeze(cloneJson(validated));
}

export function projectPublicContext(packet) {
  if (
    !isPlainObject(packet)
    || !isPlainObject(packet.display)
  ) {
    packetError('validated context packet is required');
  }

  const display = normalizeDisplay(
    packet.display,
    { canonical: true },
  );

  return deepFreeze(cloneJson(display));
}
