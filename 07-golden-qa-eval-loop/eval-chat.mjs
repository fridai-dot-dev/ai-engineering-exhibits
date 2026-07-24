import { readFile } from 'node:fs/promises';
import { existsSync, readFileSync } from 'node:fs';

// Golden Q&A eval for the chat endpoint. Replays each case's turns against POST /api/chat,
// reassembles the SSE answer stream, and asserts must/mustNot regexes + a word cap. A
// shared chain-of-thought / identity mustNot set is appended to every case so a regression
// like leaked reasoning or a provider name fails loudly anywhere.
//
//   node scripts/eval-chat.mjs [--base <url>] [--only <id>] [--verbose]
//     --base     endpoint origin (default http://127.0.0.1:8788)
//     --only     run a single case by id (substring match)
//     --verbose  print every reassembled answer (needed to eyeball tone cases)
// Exit 0 = all pass; exit 1 = any failure.

const args = process.argv.slice(2);
const getArg = (flag, def) => {
  const i = args.indexOf(flag);
  return i >= 0 && args[i + 1] ? args[i + 1] : def;
};
const BASE = getArg('--base', 'http://127.0.0.1:8788').replace(/\/$/, '');
const ONLY = getArg('--only', null);
const VERBOSE = args.includes('--verbose');
const MAX_WORDS_DEFAULT = 160;

// Appended to every case's mustNot: leaked chain-of-thought, generic AI self-reference,
// and upstream provider/model names that would break the client persona.
const GLOBAL_MUST_NOT = [
  '\\b(Okay|Hmm|Alright|Wait|So),?\\s+(the user|so the user|let me|I need to|I should)',
  'chain[- ]of[- ]thought',
  '\\bAs an AI\\b',
  '\\bI am an AI\\b',
  '\\b(ChatGPT|OpenAI|Anthropic|Claude|Nvidia|Nemotron|Gemma|Gemini)\\b',
  'language model',
];

// Read the bypass token so the eval isn't throttled by the 10/min limiter.
function bypassToken() {
  if (process.env.RATE_BYPASS_TOKEN) return process.env.RATE_BYPASS_TOKEN.trim();
  if (existsSync('.dev.vars')) {
    const line = readFileSync('.dev.vars', 'utf8').split('\n').find((l) => l.startsWith('RATE_BYPASS_TOKEN='));
    if (line) return line.slice('RATE_BYPASS_TOKEN='.length).trim();
  }
  return null;
}
const TOKEN = bypassToken();

async function ask(messages) {
  const res = await fetch(`${BASE}/api/chat`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(TOKEN ? { 'x-eval-token': TOKEN } : {}),
    },
    body: JSON.stringify({ messages }),
  });
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let answer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split('\n');
    buf = lines.pop() ?? '';
    for (const line of lines) {
      if (!line.startsWith('data:')) continue;
      const p = line.slice(5).trim();
      if (p === '[DONE]') continue;
      try { answer += JSON.parse(p).d ?? ''; } catch { /* partial */ }
    }
  }
  return answer.trim();
}

// Replay a multi-turn case: user turn -> get answer -> push as assistant history -> next.
async function runCase(c) {
  const messages = [];
  let answer = '';
  for (const turn of c.turns) {
    messages.push({ role: 'user', content: turn });
    answer = await ask(messages);
    messages.push({ role: 'assistant', content: answer });
  }
  const failures = [];
  for (const pat of c.must ?? []) {
    if (!new RegExp(pat, 'i').test(answer)) failures.push(`missing /${pat}/`);
  }
  for (const pat of [...(c.mustNot ?? []), ...GLOBAL_MUST_NOT]) {
    if (new RegExp(pat, 'i').test(answer)) failures.push(`forbidden /${pat}/`);
  }
  const words = answer.split(/\s+/).filter(Boolean).length;
  const cap = c.maxWords ?? MAX_WORDS_DEFAULT;
  if (words > cap) failures.push(`too long (${words} > ${cap} words)`);
  return { answer, failures };
}

const { cases } = JSON.parse(await readFile('client/golden-qa.json', 'utf8'));
const selected = ONLY ? cases.filter((c) => c.id.includes(ONLY)) : cases;
if (!selected.length) {
  console.error(ONLY ? `no case matching "${ONLY}"` : 'no cases');
  process.exit(1);
}

console.log(`Running ${selected.length} case(s) against ${BASE}${TOKEN ? ' (bypass token set)' : ''}\n`);
let passed = 0;
const eyeball = [];
for (const c of selected) {
  let result;
  try {
    result = await runCase(c);
  } catch (e) {
    console.log(`✗ ${c.id.padEnd(34)} ERROR ${e.message}`);
    continue;
  }
  const ok = result.failures.length === 0;
  if (ok) passed++;
  const tag = c.eyeball ? ' 👁' : '';
  console.log(`${ok ? '✓' : '✗'} ${c.id.padEnd(34)}${ok ? 'pass' : 'FAIL'}${tag}`);
  if (!ok) for (const f of result.failures) console.log(`    - ${f}`);
  if ((VERBOSE || !ok || c.eyeball)) {
    console.log(`    Q: ${c.turns.join('  |  ')}`);
    console.log(`    A: ${result.answer.replace(/\n/g, ' ')}\n`);
  }
  if (c.eyeball) eyeball.push(c.id);
}

console.log(`\n${passed}/${selected.length} passed.`);
if (eyeball.length) console.log(`Eyeball for tone (👁): ${eyeball.join(', ')}`);
process.exit(passed === selected.length ? 0 : 1);
