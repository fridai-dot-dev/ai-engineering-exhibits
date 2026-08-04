import { createPcmInput, createPcmOutput } from './pcm-audio.js';
import { buildGeminiLiveSetup } from './gemini-live-wire.js';

const PHASES = new Set(['idle', 'connecting', 'listening', 'thinking', 'speaking', 'evidence', 'ended', 'error']);
const MAX_TYPED_CHARACTERS = 4_000;
const SETUP_LIMIT_MS = 10_000;
const GEMINI_SOCKET = 'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent';
const GEMINI_CONSTRAINED_SOCKET = 'wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained';
const CLIENT_LIVE_CONFIG = Object.freeze({
  responseModalities: ['AUDIO'],
  inputAudioTranscription: {},
  outputAudioTranscription: {},
});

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

function withTranscriptDelta(transcript, role, text) {
  if (!text) return transcript;
  const last = transcript.at(-1);
  if (last?.role === role && !last.final) {
    return [...transcript.slice(0, -1), { ...last, text: `${last.text}${text}` }];
  }
  return [...transcript, { role, text, final: false }];
}

function finalizeRole(transcript, role, text = '') {
  const last = transcript.at(-1);
  if (last?.role === role && !last.final) {
    return [...transcript.slice(0, -1), { ...last, text: text || last.text, final: true }];
  }
  return text ? [...transcript, { role, text, final: true }] : transcript;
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
    case 'visitorDelta':
      return { ...state, transcript: withTranscriptDelta(state.transcript, 'visitor', event.text) };
    case 'visitorDone':
      return { ...state, transcript: finalizeRole(state.transcript, 'visitor', event.text) };
    case 'guideDelta':
      return { ...state, phase: 'speaking', transcript: withTranscriptDelta(state.transcript, 'guide', event.text) };
    case 'guideDone':
      return { ...state, transcript: finalizeRole(state.transcript, 'guide', event.text) };
    case 'evidence': {
      const evidenceIds = [...new Set([...state.evidenceIds, ...event.ids])];
      return { ...state, phase: 'evidence', evidenceIds };
    }
    case 'answerComplete':
      return {
        ...state,
        phase: 'listening',
        answeredTurns: state.answeredTurns + 1,
        transcript: finalizeRole(finalizeRole(state.transcript, 'visitor'), 'guide'),
      };
    case 'ended':
      return { ...state, phase: 'ended', transcript: finalizeRole(finalizeRole(state.transcript, 'visitor'), 'guide'), error: null };
    case 'error':
      return { ...state, phase: 'error', transcript: finalizeRole(finalizeRole(state.transcript, 'visitor'), 'guide'), error: event.code || 'connection' };
    default:
      return state;
  }
}

function validCallId(value) {
  return typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/u.test(value);
}

function surfaceEvidenceEffects(call, evidenceIds) {
  if (!validCallId(call.id)) return [{ type: 'error', code: 'realtime' }];
  const ids = Array.isArray(call.args?.ids)
    ? [...new Set(call.args.ids.filter((id) => typeof id === 'string' && evidenceIds.has(id)))].slice(0, 3)
    : [];
  const effects = [];
  if (ids.length) effects.push({ type: 'evidence', ids });
  effects.push({
    type: 'toolResponse',
    functionResponse: { id: call.id, name: call.name, response: { ids } },
  });
  return effects;
}

function functionCallEffects(call, evidenceIds) {
  if (!call || typeof call.name !== 'string') return [{ type: 'error', code: 'realtime' }];
  if (call.name === 'surface_evidence') return surfaceEvidenceEffects(call, evidenceIds);
  return [{ type: 'error', code: 'realtime' }];
}

export function interpretServerEvent(message, evidenceIds) {
  if (!message || typeof message !== 'object') return [];
  if (message.error || message.goAway) return [{ type: 'error', code: 'realtime' }];
  const effects = [];
  const content = message.serverContent;
  if (typeof content?.inputTranscription?.text === 'string' && content.inputTranscription.text) {
    effects.push({ type: 'visitorDelta', text: content.inputTranscription.text }, { type: 'activity' });
  }
  if (typeof content?.outputTranscription?.text === 'string' && content.outputTranscription.text) {
    effects.push({ type: 'guideDelta', text: content.outputTranscription.text });
  }
  for (const part of content?.modelTurn?.parts ?? []) {
    if (typeof part?.inlineData?.data === 'string' && part.inlineData.data) effects.push({ type: 'audio', data: part.inlineData.data });
  }
  if (content?.interrupted === true) effects.push({ type: 'interrupted' });
  if (content?.turnComplete === true) effects.push({ type: 'turnComplete' });
  for (const call of message.toolCall?.functionCalls ?? []) effects.push(...functionCallEffects(call, evidenceIds));
  return effects;
}

function socketUrl({ token, apiKey }) {
  if (typeof token === 'string' && token) return `${GEMINI_CONSTRAINED_SOCKET}?access_token=${encodeURIComponent(token)}`;
  if (typeof apiKey === 'string' && apiKey) return `${GEMINI_SOCKET}?key=${encodeURIComponent(apiKey)}`;
  throw new Error('Gemini credential unavailable');
}

async function socketMessageText(data) {
  if (typeof data === 'string') return data;
  if (typeof data?.text === 'function') return data.text();
  if (data instanceof ArrayBuffer) return new TextDecoder().decode(data);
  if (ArrayBuffer.isView(data)) return new TextDecoder().decode(data);
  return null;
}

export function connectGeminiLive({ token, apiKey, model, config, callbacks = {}, WebSocketImpl = globalThis.WebSocket }) {
  if (typeof WebSocketImpl !== 'function') return Promise.reject(new Error('WebSocket unavailable'));
  return new Promise((resolve, reject) => {
    const socket = new WebSocketImpl(socketUrl({ token, apiKey }));
    let connected = false;
    let settled = false;
    let messageQueue = Promise.resolve();
    const setupTimer = setTimeout(() => {
      if (settled) return;
      settled = true;
      try { socket.close(); } catch { /* The connection never became usable. */ }
      reject(new Error('Gemini WebSocket setup timed out'));
    }, SETUP_LIMIT_MS);
    const finishSetup = () => clearTimeout(setupTimer);
    const send = (payload) => {
      if (socket.readyState !== 1) throw new Error('Gemini session is not open');
      socket.send(JSON.stringify(payload));
    };
    const session = {
      sendRealtimeInput: (input) => send({ realtimeInput: input }),
      sendToolResponse: ({ functionResponses }) => send({ toolResponse: { functionResponses } }),
      close: () => socket.close(),
    };
    socket.onopen = () => {
      try {
        send({ setup: buildGeminiLiveSetup(model, config) });
      } catch (error) {
        settled = true;
        finishSetup();
        reject(error);
      }
    };
    socket.onmessage = (event) => {
      messageQueue = messageQueue.then(async () => {
        let message;
        try {
          const value = await socketMessageText(event.data);
          if (value === null) return;
          message = JSON.parse(value);
        } catch {
          return;
        }
        if (message.setupComplete && !connected) {
          connected = true;
          settled = true;
          finishSetup();
          callbacks.onopen?.();
          resolve(session);
          return;
        }
        callbacks.onmessage?.(message);
      });
    };
    socket.onerror = (event) => {
      if (!settled) {
        settled = true;
        finishSetup();
        reject(new Error('Gemini WebSocket failed'));
      } else if (connected) callbacks.onerror?.(event);
    };
    socket.onclose = (event) => {
      if (!settled) {
        settled = true;
        finishSetup();
        reject(new Error('Gemini WebSocket closed during setup'));
      } else if (connected) callbacks.onclose?.(event);
    };
  });
}

function defaultDependencies() {
  return {
    getUserMedia: globalThis.navigator?.mediaDevices?.getUserMedia?.bind(globalThis.navigator.mediaDevices),
    fetch: (...args) => globalThis.fetch(...args),
    connectLive: connectGeminiLive,
    createAudioInput: createPcmInput,
    createAudioOutput: createPcmOutput,
    now: () => Date.now(),
  };
}

function validInitializer(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.getPrototypeOf(value) !== Object.prototype) return null;
  if (Object.keys(value).length !== 2 || !Object.hasOwn(value, 'token') || !Object.hasOwn(value, 'model')) return null;
  if (typeof value.token !== 'string' || value.token.length > 4_096 || !/^auth_tokens\/[A-Za-z0-9._~/-]+$/u.test(value.token)) return null;
  if (typeof value.model !== 'string' || !/^gemini-[a-z0-9.-]+$/u.test(value.model)) return null;
  return { token: value.token, model: value.model };
}

export function createRealtimeClient({
  endpoint,
  evidenceIds,
  audioContext,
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
  let session;
  let localStream;
  let inputBridge;
  let outputBridge;
  let started = false;
  let stopped = false;
  let releasing = false;
  let assistantTurnActive = false;

  function publish(event) {
    state = reduceState(state, event);
    onState(state);
    return state;
  }

  function recordActivity() {
    publish({ type: 'activity', at: dependencies.now() });
  }

  function stopTracks(stream) {
    stream?.getTracks?.().forEach((track) => track.stop());
  }

  function releaseConnection() {
    releasing = true;
    inputBridge?.stop?.();
    outputBridge?.stop?.();
    stopTracks(localStream);
    inputBridge = undefined;
    outputBridge = undefined;
    localStream = undefined;
    try { session?.close?.(); } catch { /* Session is already closed. */ }
    session = undefined;
    releasing = false;
  }

  function endWithError(code) {
    if (stopped) return;
    stopped = true;
    releaseConnection();
    publish({ type: 'error', code });
  }

  function stop(reason = 'stopped') {
    if (stopped) return;
    stopped = true;
    releaseConnection();
    publish({ type: 'ended', reason });
  }

  function sendRealtimeInput(input) {
    if (!session) return false;
    try {
      session.sendRealtimeInput(input);
      return true;
    } catch {
      return false;
    }
  }

  function sendToolResponse(functionResponse) {
    if (!session) return false;
    try {
      session.sendToolResponse({ functionResponses: [functionResponse] });
      return true;
    } catch {
      return false;
    }
  }

  function handleServerEvent(message) {
    for (const effect of interpretServerEvent(message, knownEvidenceIds)) {
      if (effect.type === 'toolResponse') {
        if (!sendToolResponse(effect.functionResponse)) endWithError('connection');
      } else if (effect.type === 'audio') {
        assistantTurnActive = true;
        try { outputBridge?.enqueue?.(effect.data); } catch { endWithError('realtime'); }
        if (!stopped) publish({ type: 'phase', phase: 'speaking' });
      } else if (effect.type === 'evidence') {
        publish(effect);
        onEvidence(effect.ids);
      } else if (effect.type === 'activity') {
        recordActivity();
      } else if (effect.type === 'guideDelta') {
        assistantTurnActive = true;
        publish(effect);
      } else if (effect.type === 'interrupted') {
        assistantTurnActive = false;
        outputBridge?.clear?.();
        publish({ type: 'guideDone' });
        publish({ type: 'phase', phase: 'listening' });
      } else if (effect.type === 'turnComplete') {
        publish({ type: 'visitorDone' });
        publish({ type: 'guideDone' });
        if (assistantTurnActive) {
          assistantTurnActive = false;
          publish({ type: 'answerComplete' });
        } else {
          publish({ type: 'phase', phase: 'listening' });
        }
      } else if (effect.type === 'error') {
        endWithError(effect.code);
      } else {
        publish(effect);
      }
      if (stopped) return;
    }
  }

  function startSession() {
    if (started || stopped) return;
    started = true;
    publish({ type: 'started', at: dependencies.now() });
  }

  async function initializer() {
    const turnstileToken = await getTurnstileToken();
    const response = await dependencies.fetch(endpoint, {
      method: 'POST',
      headers: { 'X-Turnstile-Token': turnstileToken },
    });
    if (!response.ok || !response.headers.get('Content-Type')?.toLowerCase().includes('application/json')) {
      throw new Error('initializer unavailable');
    }
    return validInitializer(await response.json());
  }

  async function connect() {
    const initialized = await initializer();
    if (!initialized) throw new Error('invalid initializer');
    outputBridge = dependencies.createAudioOutput({ audioContext, onStream: onRemoteStream });
    session = await dependencies.connectLive({
      token: initialized.token,
      model: initialized.model,
      config: CLIENT_LIVE_CONFIG,
      callbacks: {
        onopen: startSession,
        onmessage: handleServerEvent,
        onerror: () => { if (!stopped && !releasing) endWithError('connection'); },
        onclose: () => { if (!stopped && !releasing) endWithError('disconnected'); },
      },
    });

    try {
      if (typeof dependencies.getUserMedia !== 'function') throw new Error('microphone unavailable');
      localStream = await dependencies.getUserMedia({ audio: true });
      inputBridge = await dependencies.createAudioInput({
        audioContext,
        stream: localStream,
        onChunk: (data) => sendRealtimeInput({ audio: { data, mimeType: 'audio/pcm;rate=16000' } }),
      });
      onLocalStream(localStream);
    } catch {
      stopTracks(localStream);
      localStream = undefined;
      inputBridge?.stop?.();
      inputBridge = undefined;
      publish({ type: 'micUnavailable' });
    }
  }

  async function start() {
    if (session || stopped) return false;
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
    if (!value || value.length > MAX_TYPED_CHARACTERS || !sendRealtimeInput({ text: value })) return false;
    publish({ type: 'visitorTranscript', text: value });
    publish({ type: 'phase', phase: 'thinking' });
    recordActivity();
    return true;
  }

  return { start, sendText, stop };
}
