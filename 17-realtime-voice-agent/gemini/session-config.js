export const GEMINI_LIVE_MODEL = 'gemini-3.1-flash-live-preview';

function evidenceTool(evidenceIds) {
  const allowedIds = [...new Set(
    evidenceIds.filter((id) => typeof id === 'string' && id.length > 0),
  )];

  return {
    name: 'surface_evidence',
    description: 'Surface one to three supporting evidence cards.',
    parametersJsonSchema: {
      type: 'object',
      additionalProperties: false,
      required: ['ids'],
      properties: {
        ids: {
          type: 'array',
          minItems: 1,
          maxItems: 3,
          uniqueItems: true,
          items: {
            type: 'string',
            enum: allowedIds,
          },
        },
      },
    },
  };
}

export function buildGeminiLiveSession({
  instructions,
  evidenceIds,
  model = GEMINI_LIVE_MODEL,
}) {
  if (typeof instructions !== 'string' || !instructions.trim()) {
    throw new Error('instructions are required');
  }
  if (!Array.isArray(evidenceIds) || evidenceIds.length === 0) {
    throw new Error('at least one evidence ID is required');
  }
  if (typeof model !== 'string' || !/^gemini-[a-z0-9.-]+$/u.test(model)) {
    throw new Error('model must be a Gemini model ID');
  }

  return {
    model,
    config: {
      responseModalities: ['AUDIO'],
      maxOutputTokens: 1_024,
      systemInstruction: {
        parts: [{ text: instructions }],
      },
      inputAudioTranscription: {},
      outputAudioTranscription: {},
      speechConfig: {
        voiceConfig: {
          prebuiltVoiceConfig: {
            voiceName: 'Algenib',
          },
        },
      },
      realtimeInputConfig: {
        automaticActivityDetection: {
          disabled: false,
          prefixPaddingMs: 40,
          silenceDurationMs: 700,
        },
      },
      tools: [{
        functionDeclarations: [evidenceTool(evidenceIds)],
      }],
    },
  };
}
