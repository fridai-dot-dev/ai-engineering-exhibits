export const OPENAI_REALTIME_MODEL = 'gpt-realtime-2.1-mini';

function evidenceTool(evidenceIds) {
  const allowedIds = [...new Set(
    evidenceIds.filter((id) => typeof id === 'string' && id.length > 0),
  )];

  return {
    type: 'function',
    name: 'surface_evidence',
    description: 'Surface one to three supporting evidence cards.',
    parameters: {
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

export function buildOpenAIRealtimeSession({
  instructions,
  evidenceIds,
  mode = 'audio',
  model = OPENAI_REALTIME_MODEL,
}) {
  if (typeof instructions !== 'string' || !instructions.trim()) {
    throw new Error('instructions are required');
  }
  if (!Array.isArray(evidenceIds) || evidenceIds.length === 0) {
    throw new Error('at least one evidence ID is required');
  }
  if (!['audio', 'text'].includes(mode)) {
    throw new Error('mode must be audio or text');
  }
  if (typeof model !== 'string' || !/^gpt-[a-z0-9.-]+$/u.test(model)) {
    throw new Error('model must be an OpenAI realtime model ID');
  }

  const config = {
    type: 'realtime',
    model,
    instructions,
    output_modalities: mode === 'audio' ? ['audio'] : ['text'],
    max_output_tokens: 256,
    parallel_tool_calls: false,
    tool_choice: 'auto',
    tools: [evidenceTool(evidenceIds)],
  };

  if (mode === 'audio') {
    config.audio = {
      input: {
        transcription: {
          model: 'gpt-4o-mini-transcribe',
        },
        turn_detection: {
          type: 'semantic_vad',
          create_response: true,
          interrupt_response: true,
        },
      },
      output: {
        voice: 'marin',
      },
    };
  }

  return config;
}
