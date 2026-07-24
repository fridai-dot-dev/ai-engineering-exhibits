import MiniSearch from 'minisearch';
import { CHAT } from './client.gen.js';

// Hybrid retrieval: keyword (MiniSearch) + vector (gemini-embedding-001) fused by
// Reciprocal Rank Fusion. Loads three build artifacts once per warm isolate:
//   /chat-index.json        { options, index, chunks, facts, chunksHash }
//   /chat-vectors.bin       Float32Array [count × dims], row i aligns with chunks[i]
//   /chat-vectors.meta.json { model, dims, count, chunksHash }
// Vectors are optional and self-guarding: if the file is missing or its chunksHash
// doesn't match the index, retrieval silently degrades to keyword-only (never stale,
// never a hard failure).

const EMBED_MODEL = 'gemini-embedding-001';
const EMBED_DIMS = 768;
const RRF_K = 60;            // standard RRF damping constant
const PER_LIST = CHAT.retrieval?.perList ?? 20; // candidates from each retriever before fusion
const TOP_K = CHAT.retrieval?.topK ?? 8;        // chunks handed to the model
const EMBED_TIMEOUT_MS = 2500;

let cached; // { mini, chunks, facts, idToIndex, vectors|null, dims }

export async function getArtifacts(env, request) {
  if (cached) return cached;
  const res = await env.ASSETS.fetch(new URL('/chat-index.json', request.url));
  const { options, index, chunks, facts, chunksHash } = await res.json();
  const mini = MiniSearch.loadJS(index, options);
  const idToIndex = new Map(chunks.map((c, i) => [c.id, i]));

  let vectors = null;
  let dims = EMBED_DIMS;
  try {
    const metaRes = await env.ASSETS.fetch(new URL('/chat-vectors.meta.json', request.url));
    if (metaRes.ok) {
      const meta = await metaRes.json();
      if (meta.chunksHash === chunksHash && meta.count === chunks.length) {
        const binRes = await env.ASSETS.fetch(new URL('/chat-vectors.bin', request.url));
        if (binRes.ok) {
          const buf = await binRes.arrayBuffer();
          if (buf.byteLength === meta.count * meta.dims * 4) {
            vectors = new Float32Array(buf);
            dims = meta.dims;
          }
        }
      } else {
        console.warn('chat-vectors stale (hash/count mismatch) — keyword-only retrieval');
      }
    }
  } catch (e) {
    console.warn('chat-vectors unavailable — keyword-only retrieval:', e.message);
  }

  cached = { mini, chunks, facts, idToIndex, vectors, dims };
  return cached;
}

// Retrieval query = the last up-to-2 user turns, newest last, capped. Concatenating the
// prior user turn is what lets a bare follow-up ("What about arabic?") still retrieve
// against the topic it continues ("What languages do you teach?").
export function buildQuery(messages, { maxLen = 500, turns = 2 } = {}) {
  const users = messages.filter((m) => m.role === 'user').map((m) => m.content);
  const q = users.slice(-turns).join(' ').trim();
  return q.length > maxLen ? q.slice(q.length - maxLen) : q;
}

// Embed the query with RETRIEVAL_QUERY task type, L2-normalized to match the stored
// (normalized) document vectors so a plain dot product is cosine similarity. Returns null
// on any failure/timeout — caller falls back to keyword-only.
export async function embedQuery(env, text, dims) {
  if (!env.GEMINI_API_KEY) return null;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), EMBED_TIMEOUT_MS);
  try {
    const res = await fetch(
      `https://generativelanguage.googleapis.com/v1beta/models/${EMBED_MODEL}:embedContent`,
      {
        method: 'POST',
        headers: { 'x-goog-api-key': env.GEMINI_API_KEY, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          content: { parts: [{ text }] },
          taskType: 'RETRIEVAL_QUERY',
          outputDimensionality: dims,
        }),
        signal: ctrl.signal,
      },
    );
    if (!res.ok) return null;
    const values = (await res.json()).embedding?.values;
    if (!values || values.length !== dims) return null;
    let sum = 0;
    for (const v of values) sum += v * v;
    const norm = Math.sqrt(sum) || 1;
    return values.map((v) => v / norm);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

// Rank all chunks by dot product with the (normalized) query vector; return the top
// `limit` chunk indices, best first.
export function vectorTopK(queryVec, vectors, dims, count, limit = PER_LIST) {
  const scores = new Array(count);
  for (let i = 0; i < count; i++) {
    let dot = 0;
    const base = i * dims;
    for (let j = 0; j < dims; j++) dot += queryVec[j] * vectors[base + j];
    scores[i] = { i, dot };
  }
  scores.sort((a, b) => b.dot - a.dot);
  return scores.slice(0, limit).map((s) => s.i);
}

// Reciprocal Rank Fusion of any number of ranked id-lists. Scale-free (only ranks
// matter), so incomparable MiniSearch scores and cosine sims fuse cleanly.
export function rrf(lists, { k = RRF_K, limit = TOP_K } = {}) {
  const score = new Map();
  for (const list of lists) {
    list.forEach((id, rank) => {
      score.set(id, (score.get(id) ?? 0) + 1 / (k + rank));
    });
  }
  return [...score.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, limit)
    .map(([id]) => id);
}

// Run keyword + (optional) vector retrieval, fuse, and return the top chunk records.
// `mapPath` remaps each chunk's url to its nearest surviving page (nearestPage).
export async function retrieve(env, request, messages, mapPath) {
  const { mini, chunks, facts, idToIndex, vectors, dims } = await getArtifacts(env, request);
  const query = buildQuery(messages);

  const keywordIds = mini
    .search(query, { fuzzy: 0.2, prefix: true, boost: { title: 2 } })
    .slice(0, PER_LIST)
    .map((r) => r.id);

  let fusedIds;
  if (vectors) {
    const queryVec = await embedQuery(env, query, dims);
    if (queryVec) {
      const vectorIds = vectorTopK(queryVec, vectors, dims, chunks.length).map((i) => chunks[i].id);
      fusedIds = rrf([keywordIds, vectorIds]);
    }
  }
  if (!fusedIds) fusedIds = keywordIds.slice(0, TOP_K); // keyword-only fallback

  const context = fusedIds
    .map((id) => chunks[idToIndex.get(id)])
    .filter(Boolean)
    .map((c) => `## ${c.title} (${mapPath(c.url)})\n${c.text}`)
    .join('\n\n');

  return { context, facts };
}
