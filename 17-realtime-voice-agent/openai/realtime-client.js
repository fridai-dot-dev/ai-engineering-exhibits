const PHASES = new Set(['idle', 'connecting', 'listening', 'thinking', 'speaking', 'evidence', 'ended', 'error']);
const MAX_TYPED_CHARACTERS = 4_000;
const MAX_ANSWERED_TURNS = 6;
const SESSION_LIMIT_MS = 5 * 60 * 1_000;
const IDLE_LIMIT_MS = 2 * 60 * 1_000;

export function initialState() {
  return {
    phase: 'idle',
    answeredTurns: 0,
    transcript: [],
    evidenceIds: [],
    micAvailable: true,
    startedAt: null,
    lastActivityAt: null,
    error: null,
  };
}

function withGuideDelta(transcript, text) {
  if (!text) return transcript;
  const last = transcript.at(-1);
  if (last?.role === 'guide' && !last.final) {
    return [...transcript.slice(0, -1), { ...last, text: `${last.text}${text}` }];
  }
  return [...transcript, { role: 'guide', text, final: false }];
}

function finalizeGuide(transcript, text = '') {
  const last = transcript.at(-1);
  if (last?.role === 'guide' && !last.final) {
    return [...transcript.slice(0, -1), { ...last, text: text || last.text, final: true }];
  }
  return text ? [...transcript, { role: 'guide', text, final: true }] : transcript;
}

export function reduceState(state, event) {
  switch (event?.type) {
    case 'phase':
      return PHASES.has(event.phase) ? { ...state, phase: event.phase, error: event.phase === 'error' ? state.error : null } : state;
    case 'started':
      return { ...state, phase: 'listening', startedAt: event.at, lastActivityAt: event.at, error: null };
    case 'activity':
      return { ...state, lastActivityAt: event.at };
    case 'micUnavailable':
      return { ...state, micAvailable: false };
    case 'visitorTranscript':
      return event.text ? { ...state, transcript: [...state.transcript, { role: 'visitor', text: event.text, final: true }] } : state;
    case 'guideDelta':
      return { ...state, phase: 'speaking', transcript: withGuideDelta(state.transcript, event.text) };
    case 'guideDone':
      return { ...state, transcript: finalizeGuide(state.transcript, event.text) };
    case 'evidence': {
      const evidenceIds = [...new Set([...state.evidenceIds, ...event.ids])];
      return { ...state, phase: 'evidence', evidenceIds };
    }
    case 'answerComplete':
      return { ...state, phase: 'listening', answeredTurns: state.answeredTurns + 1, transcript: finalizeGuide(state.transcript) };
    case 'ended':
      return { ...state, phase: 'ended', transcript: finalizeGuide(state.transcript), error: null };
    case 'error':
      return { ...state, phase: 'error', transcript: finalizeGuide(state.transcript), error: event.code || 'connection' };
    default:
      return state;
  }
}

function assistantMessageOutput(response) {
  return response?.output?.some((item) => item?.type === 'message' && item.role === 'assistant');
}

function finalOutputText(item) {
  if (!item || item.type !== 'message' || item.role !== 'assistant') return '';
  return item.content?.map((content) => content.text ?? content.transcript ?? '').join('') ?? '';
}

function surfaceEvidenceEffect(event, evidenceIds) {
  if (event.name !== 'surface_evidence' || !event.call_id) return [];
  let parsed;
  try {
    parsed = JSON.parse(event.arguments);
  } catch {
    parsed = {};
  }
  const ids = Array.isArray(parsed?.ids)
    ? [...new Set(parsed.ids.filter((id) => typeof id === 'string' && evidenceIds.has(id)))].slice(0, 3)
    : [];
  const effects = [];
  if (ids.length) effects.push({ type: 'evidence', ids });
  effects.push({
    type: 'send',
    event: {
      type: 'conversation.item.create',
      item: { type: 'function_call_output', call_id: event.call_id, output: JSON.stringify({ ids }) },
    },
  });
  effects.push({ type: 'send', event: { type: 'response.create' } });
  return effects;
}

export function interpretServerEvent(event, evidenceIds) {
  if (!event || typeof event.type !== 'string') return [];
  switch (event.type) {
    case 'conversation.item.input_audio_transcription.completed':
      return typeof event.transcript === 'string' ? [{ type: 'visitorTranscript', text: event.transcript }] : [];
    case 'input_audio_buffer.speech_started':
      return [{ type: 'phase', phase: 'listening' }, { type: 'activity' }];
    case 'input_audio_buffer.speech_stopped':
    case 'response.created':
      return [{ type: 'phase', phase: 'thinking' }];
    case 'response.output_audio.delta':
      return [{ type: 'phase', phase: 'speaking' }];
    case 'response.output_audio_transcript.delta':
    case 'response.output_text.delta':
      return typeof event.delta === 'string' ? [{ type: 'guideDelta', text: event.delta }] : [];
    case 'response.output_audio_transcript.done':
    case 'response.output_text.done':
      return [{ type: 'guideDone', text: event.transcript ?? event.text ?? '' }];
    case 'response.output_item.done': {
      const text = finalOutputText(event.item);
      return text ? [{ type: 'guideDone', text }] : [];
    }
    case 'response.function_call_arguments.done':
      return surfaceEvidenceEffect(event, evidenceIds);
    case 'response.done':
      return assistantMessageOutput(event.response) ? [{ type: 'answerComplete' }] : [];
    case 'error':
      return [{ type: 'error', code: 'realtime' }];
    default:
      return [];
  }
}

function defaultDependencies() {
  return {
    RTCPeerConnection: globalThis.RTCPeerConnection,
    getUserMedia: globalThis.navigator?.mediaDevices?.getUserMedia?.bind(globalThis.navigator.mediaDevices),
    fetch: globalThis.fetch,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    now: Date.now,
  };
}

export function createRealtimeClient({
  endpoint,
  evidenceIds,
  remoteAudio,
  getTurnstileToken,
  onState = () => {},
  onEvidence = () => {},
  onLocalStream = () => {},
  onRemoteStream = () => {},
  deps = {},
}) {
  const dependencies = { ...defaultDependencies(), ...deps };
  const knownEvidenceIds = new Set(evidenceIds);
  let state = initialState();
  let peer;
  let channel;
  let localStream;
  let remoteStream;
  let elapsedTimer;
  let idleTimer;
  let timersStarted = false;
  let stopped = false;

  function publish(event) {
    state = reduceState(state, event);
    onState(state);
    return state;
  }

  function clearTimers() {
    if (elapsedTimer) dependencies.clearTimeout(elapsedTimer);
    if (idleTimer) dependencies.clearTimeout(idleTimer);
    elapsedTimer = undefined;
    idleTimer = undefined;
  }

  function resetIdleTimer() {
    if (!timersStarted || stopped) return;
    if (idleTimer) dependencies.clearTimeout(idleTimer);
    idleTimer = dependencies.setTimeout(() => stop('idle-limit'), IDLE_LIMIT_MS);
  }

  function recordActivity() {
    publish({ type: 'activity', at: dependencies.now() });
    resetIdleTimer();
  }

  function stopTracks(stream) {
    stream?.getTracks?.().forEach((track) => track.stop());
  }

  function releaseConnection() {
    stopTracks(localStream);
    stopTracks(remoteStream);
    localStream = undefined;
    remoteStream = undefined;
    if (channel && channel.readyState !== 'closed') {
      channel.onclose = null;
      channel.onerror = null;
      channel.close();
    }
    if (peer) peer.close();
    if (remoteAudio) remoteAudio.srcObject = null;
    channel = undefined;
    peer = undefined;
  }

  function endWithError(code) {
    if (stopped) return;
    stopped = true;
    clearTimers();
    releaseConnection();
    publish({ type: 'error', code });
  }

  function stop(reason = 'stopped') {
    if (stopped) return;
    stopped = true;
    clearTimers();
    releaseConnection();
    publish({ type: 'ended', reason });
  }

  function send(event) {
    if (channel?.readyState !== 'open') return false;
    channel.send(JSON.stringify(event));
    return true;
  }

  function handleServerEvent(event) {
    for (const effect of interpretServerEvent(event, knownEvidenceIds)) {
      if (effect.type === 'send') {
        send(effect.event);
      } else if (effect.type === 'evidence') {
        publish(effect);
        onEvidence(effect.ids);
      } else if (effect.type === 'activity') {
        recordActivity();
      } else if (effect.type === 'error') {
        endWithError(effect.code);
      } else {
        const next = publish(effect);
        if (effect.type === 'answerComplete' && next.answeredTurns >= MAX_ANSWERED_TURNS) stop('turn-limit');
      }
    }
  }

  function startTimers() {
    if (timersStarted || stopped) return;
    timersStarted = true;
    const now = dependencies.now();
    publish({ type: 'started', at: now });
    elapsedTimer = dependencies.setTimeout(() => stop('session-limit'), SESSION_LIMIT_MS);
    resetIdleTimer();
  }

  async function connect() {
    peer = new dependencies.RTCPeerConnection();
    channel = peer.createDataChannel('oai-events');
    channel.onopen = startTimers;
    channel.onclose = () => {
      if (!stopped) endWithError('disconnected');
    };
    channel.onerror = () => {
      if (!stopped) endWithError('connection');
    };
    channel.onmessage = (message) => {
      try {
        handleServerEvent(JSON.parse(message.data));
      } catch {
        // Malformed server data is not actionable in the browser client.
      }
    };
    peer.ontrack = (event) => {
      remoteStream = event.streams?.[0];
      if (remoteAudio && remoteStream) remoteAudio.srcObject = remoteStream;
      if (remoteStream) onRemoteStream(remoteStream);
    };

    try {
      localStream = await dependencies.getUserMedia({ audio: true });
      localStream.getTracks().forEach((track) => peer.addTrack(track, localStream));
      onLocalStream(localStream);
    } catch {
      peer.addTransceiver('audio', { direction: 'recvonly' });
      publish({ type: 'micUnavailable' });
    }

    const offer = await peer.createOffer();
    await peer.setLocalDescription(offer);
    const token = await getTurnstileToken();
    const response = await dependencies.fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/sdp', 'X-Turnstile-Token': token },
      body: offer.sdp,
    });
    if (!response.ok || !response.headers.get('Content-Type')?.toLowerCase().includes('application/sdp')) {
      throw new Error('initializer unavailable');
    }
    await peer.setRemoteDescription({ type: 'answer', sdp: await response.text() });
  }

  async function start() {
    if (peer || stopped) return false;
    publish({ type: 'phase', phase: 'connecting' });
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        await connect();
        return true;
      } catch {
        releaseConnection();
      }
    }
    endWithError('connection');
    return false;
  }

  function sendText(text) {
    const value = typeof text === 'string' ? text.trim() : '';
    if (!value || value.length > MAX_TYPED_CHARACTERS || !send({
      type: 'conversation.item.create',
      item: { type: 'message', role: 'user', content: [{ type: 'input_text', text: value }] },
    })) return false;
    send({ type: 'response.create' });
    publish({ type: 'visitorTranscript', text: value });
    recordActivity();
    return true;
  }

  return { start, sendText, stop };
}
