# Realtime Voice Agent — OpenAI WebRTC to Gemini Live

A sanitized architectural exhibit from a production voice-first AI portfolio
guide.

The same product requirement was implemented against two materially different
realtime protocols:

- **OpenAI Realtime:** WebRTC media transport, browser-generated SDP, a data
  channel for realtime events, semantic voice activity detection,
  interruption, transcription and function calling.
- **Gemini Live:** direct browser WebSocket transport, streamed PCM microphone
  and response audio, automatic activity detection, interruption,
  transcription and function-response loops.

The OpenAI implementation was the original complete version. The production
application was later ported to Gemini Live to use a different provider and
transport model. This exhibit does not claim that live sessions dynamically
route between providers.

## What this demonstrates

- Browser-based bidirectional voice agents
- OpenAI Realtime API integration
- Gemini Live API integration
- WebRTC and WebSocket transports
- Browser microphone capture
- PCM resampling, encoding and playback
- Streaming input and output transcription
- Voice activity and turn detection
- Response interruption
- Typed-message fallback
- Function calling with allowlisted evidence identifiers
- Server-side permanent-key isolation
- Short-lived, single-use Gemini session credentials
- Same-origin checks, Turnstile verification and rate limiting
- Cloudflare Worker session provisioning

## Architecture comparison

| Concern | OpenAI implementation | Gemini implementation |
|---|---|---|
| Browser transport | WebRTC | WebSocket |
| Audio transport | WebRTC media tracks | Base64-encoded PCM chunks |
| Session establishment | Browser SDP relayed through Worker | Constrained token created by Worker |
| Permanent API key | Held by Worker | Held by Worker |
| Transcription | Realtime input transcription | Live input and output transcription |
| Turn detection | Semantic VAD | Automatic activity detection |
| Interruption | Provider interruption setting | Server interruption event clears playback |
| Tool results | Realtime data-channel events | WebSocket function responses |

## Files

```text
openai/
  realtime-client.js       WebRTC connection and realtime event handling
  session-config.js        Audio, transcription, VAD and tool configuration
  worker-session.js        Validated SDP exchange with OpenAI

gemini/
  live-client.js           Gemini WebSocket lifecycle and state machine
  gemini-live-wire.js      Gemini wire-format normalization
  pcm-audio.js             Microphone capture and response-audio playback
  session-config.js        Live audio, transcription and tool configuration
  worker-session.js        Constrained single-use token provisioning

tests/
  pcm-audio.test.js        PCM conversion and audio-bridge tests
```

## Security boundary

Neither browser implementation needs access to the permanent provider key.

For OpenAI Realtime, the browser creates an SDP offer and sends it to the
Cloudflare Worker. The Worker validates the request, attaches the server-held
API key and session configuration, exchanges the offer with OpenAI, and returns
only the SDP answer.

For Gemini Live, the Worker uses the permanent API key to create a constrained
credential with:

- one permitted use;
- a ten-minute token lifetime; and
- a sixty-second window in which a new live session may begin.

The browser receives the temporary credential and connects directly to Gemini
Live.

## Sanitization

This is an architectural code exhibit rather than a deployable copy of the
underlying product.

Removed or replaced material includes:

- the production system prompt;
- portfolio knowledge and personal details;
- private application-context handling;
- recruiter action tools and booking details;
- deployment domains;
- unrelated site routing; and
- operational secret values.

Environment-variable names remain where they clarify the security boundary, but
the repository contains no credentials.

## Authorship and provenance

The implementation and the adaptations shown here are my work.

The exact private source revisions are recorded in
[`SOURCE_REVISIONS.md`](./SOURCE_REVISIONS.md). The public files have been
reduced and renamed for clarity, so they should not be treated as byte-for-byte
copies of the private source.
