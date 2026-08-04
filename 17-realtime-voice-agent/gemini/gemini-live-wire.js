export function buildGeminiLiveSetup(model, config = {}) {
  const {
    responseModalities,
    maxOutputTokens,
    speechConfig,
    temperature,
    topP,
    topK,
    ...setup
  } = config;
  const generationConfig = {
    ...(responseModalities === undefined ? {} : { responseModalities }),
    ...(maxOutputTokens === undefined ? {} : { maxOutputTokens }),
    ...(speechConfig === undefined ? {} : { speechConfig }),
    ...(temperature === undefined ? {} : { temperature }),
    ...(topP === undefined ? {} : { topP }),
    ...(topK === undefined ? {} : { topK }),
  };
  return {
    model: `models/${model}`,
    ...setup,
    ...(Object.keys(generationConfig).length ? { generationConfig } : {}),
  };
}
