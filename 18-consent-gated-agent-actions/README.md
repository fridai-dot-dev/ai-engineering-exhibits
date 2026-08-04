# Consent-Gated Agent Actions

A sanitized architectural exhibit showing how an AI agent can propose useful
actions without being allowed to execute them silently.

The model-facing tools in this example are deliberately **draft-only**. A tool
call produces a structured proposal that must be shown to the user and returned
through a separate confirmed-action envelope before the server records or
notifies anyone.

## What this demonstrates

- Draft-only agent tools
- Explicit user-confirmation boundaries
- Strict Zod validation
- Rejection of unknown and additional fields
- Input length limits and content normalization
- HTML, script and control-character rejection
- Immutable validated action objects
- HMAC-signed, short-lived authorization cookies
- Authorization bound to a privacy-preserving client identifier
- Same-origin request enforcement
- Server-controlled notification recipients
- Idempotent action recording
- Durable per-session action limits
- Opaque receipts
- Notification failure tracking
- Cloudflare Worker and D1 patterns

## Control flow

```text
Model proposes action
        |
        v
Strict draft-action parser
        |
        v
Visible confirmation interface
        |
        v
Confirmed-action envelope
        |
        v
Same-origin Worker endpoint
        |
        +--> Verify signed action cookie
        +--> Validate confirmed payload again
        +--> Derive idempotency key
        +--> Record durable D1 row
        +--> Send fixed-destination notification
        +--> Return opaque receipt
```

A draft tool call is not treated as consent and does not claim that anything was
sent, booked or completed.

## Files

```text
src/
  action-contracts.js
    Strict schemas, draft-only tool definitions, confirmation parsing,
    display-safe field projection and plain-text notification construction.

worker/
  action-handler.js
    Signed-cookie verification, same-origin enforcement, idempotent recording,
    durable action limits, fixed-destination notification and opaque receipts.

migrations/
  0001_agent_actions.sql
    Durable D1 schema with unique idempotency keys, two session slots and expiry.

tests/
  action-contracts.test.js
    Contract validation, rejection cases, immutable values and notification tests.

  action-handler.test.js
    Authorization, retry, session-cap and failure-mode tests.
```

## Consent boundary

The architecture separates three concepts that are often incorrectly combined:

1. **Proposal:** the model may draft a structured action.
2. **Confirmation:** the application must visibly present that proposal and
   receive an explicit confirmation.
3. **Execution:** only the separately authorized Worker endpoint may create the
   durable record and notification.

The Worker accepts only the confirmed-action schema. It does not accept arbitrary
recipient addresses or a model instruction to send something directly.

## Authorization

The action endpoint requires a short-lived cookie containing:

- a random session nonce;
- a privacy-preserving client safety identifier; and
- an expiry timestamp.

The payload is signed using HMAC-SHA-256. Verification includes canonical
base64url encoding, timing-safe signature comparison, client binding and expiry
checking.

The cookie is HTTP-only, SameSite Strict and scoped to the action endpoint.

## Idempotency and limits

The idempotency key is derived from the authorized session nonce and the model
tool-call identifier. Repeating the same confirmed request therefore returns the
existing receipt instead of creating another action.

Each session has two durable database slots. The limit is enforced through a
database uniqueness constraint rather than browser state alone, so concurrent
requests cannot bypass it.

## Failure semantics

The action is recorded before notification is attempted.

If notification delivery fails, the durable action remains recorded with a
`failed` notification status. If database insertion fails, no notification is
sent.

This prevents an ambiguous provider failure from causing repeated or
unaccounted-for external effects.

## Sanitization

The published exhibit removes or replaces:

- personal names and contact addresses;
- production domains;
- booking links;
- product-specific tool names;
- private application-context handling;
- deployment-specific bindings; and
- operational secret values.

Example addresses use reserved `example.com` domains. No production credentials
or notification destinations are included.

## Authorship and provenance

The implementation and adaptations shown here are my work.

The source revision is recorded in
[`SOURCE_REVISIONS.md`](./SOURCE_REVISIONS.md). Files have been reduced and
renamed for publication, so they are not byte-for-byte copies of the private
application.
