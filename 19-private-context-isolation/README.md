# Private Context Isolation

A sanitized architectural exhibit showing how private, per-recipient context can
be made available to an AI application without exposing the full context packet
to the browser or allowing context to cross session boundaries.

A high-entropy bearer token is presented once. The server hashes that token
before database lookup, validates the stored packet, and exchanges the bearer
for a short-lived signed HTTP-only cookie. Browser responses contain only an
explicitly allowlisted display projection.

## What this demonstrates

- Strict private-context packet schemas
- Explicit public and private field separation
- Deterministic SHA-256 content integrity
- Immutable validated context packets
- High-entropy bearer-token generation
- Token hashing before database storage and lookup
- Signed, short-lived HTTP-only session cookies
- Same-origin exchange enforcement
- Safe browser projections
- Context revalidation on every session restore
- Expiry and revocation checks
- Explicit session deletion
- No-store and no-referrer response policies
- Cloudflare Worker and D1 patterns
- Fail-closed behavior when storage or signing is unavailable

## Isolation model

```text
Private source material
        |
        v
Strict context compiler
        |
        +--> Public display fields
        |
        +--> Private server-only fields
        |
        v
Canonical packet + SHA-256 content hash
        |
        v
D1 row keyed by SHA-256(bearer token)
        |
        v
One-time bearer exchange
        |
        +--> Validate origin and request shape
        +--> Hash bearer before lookup
        +--> Revalidate packet integrity
        +--> Check expiry and revocation
        +--> Issue signed HTTP-only cookie
        +--> Return only public projection
```

The raw bearer token is never stored in the database or placed inside the
session cookie.

## Files

```text
src/
  context-packet.js
    Strict packet compilation, canonical validation, deterministic hashing,
    immutable values and public projection.

worker/
  private-context-session.js
    Bearer exchange, signed-cookie verification, same-origin enforcement,
    expiry and revocation checks, context restoration and session deletion.

scripts/
  context-lifecycle.mjs
    Bearer generation, hashed publication, refresh and revocation operations.

migrations/
  0001_private_context_packets.sql
    D1 schema for hashed tokens, packet integrity metadata, expiry and
    revocation state.

tests/
  context-packet.test.js
    Schema, normalization, integrity, immutability and projection tests.

  private-context-session.test.js
    Exchange, cookie, isolation, origin, restore, revocation and failure tests.

  context-lifecycle.test.js
    Token generation, hashing, publication, refresh and revocation tests.
```

## Packet boundary

The packet contains two deliberately separate sections:

- `display`: organization, role, greeting and suggested questions that may be
  returned to the browser;
- `privateContext`: notes and source material that remain available only to
  trusted server-side code.

The public projection is constructed from an allowlist. It does not remove
fields from a larger object after the fact.

## Integrity

The normalized packet core is serialized canonically and hashed with SHA-256.

The generation timestamp is excluded from the content hash, so rebuilding the
same underlying context at a later time produces the same integrity value.
Stored packets are revalidated and rehashed before use.

Unknown fields, non-canonical values, prohibited control characters, invalid
identifiers and altered hashes are rejected.

## Bearer-token handling

Publication generates 32 random bytes and encodes them as a 43-character
base64url bearer token.

Only the SHA-256 hash of that bearer is stored in D1. The raw token is returned
once to the publishing workflow and is required to establish the browser
session.

This means a database read does not directly reveal usable access links.

## Session handling

A valid bearer is exchanged for a signed cookie containing:

- the bearer-token hash; and
- a short expiry timestamp.

The cookie is:

- HTTP-only;
- SameSite Strict;
- Secure over HTTPS;
- scoped to the site; and
- cryptographically signed with HMAC-SHA-256.

The bearer itself is not copied into the cookie.

Every restore performs another D1 lookup and rechecks packet integrity, expiry
and revocation. Revoking a context therefore invalidates an existing browser
session without waiting for its cookie to expire.

## Browser-safe projection

Successful exchange and restore responses contain only:

- organization;
- role;
- greeting; and
- suggested questions.

They do not include:

- private notes;
- private source text;
- the raw bearer;
- the token hash;
- the context identifier;
- the packet content hash; or
- storage metadata.

Responses use `Cache-Control: no-store` and `Referrer-Policy: no-referrer`.

## Failure semantics

The implementation fails closed:

- invalid, expired, revoked or corrupted packets return a neutral not-found
  state;
- invalid cookies are cleared;
- unavailable storage or signing configuration returns an unavailable state;
- private context is never silently replaced with a broader public mode.

## Sanitization

The published exhibit removes or replaces:

- personal names and contact details;
- production domains;
- private application materials;
- product-specific field names;
- deployment-specific database bindings;
- source-directory conventions; and
- operational secret values.

Fixtures use reserved example domains and synthetic private content.

## Authorship and provenance

The implementation and adaptations shown here are my work.

The source revision is recorded in
[`SOURCE_REVISIONS.md`](./SOURCE_REVISIONS.md). Files have been reduced and
renamed for publication, so they are not byte-for-byte copies of the private
application.
