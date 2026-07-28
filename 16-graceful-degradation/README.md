# Graceful Degradation Under Failure

From the analysis pipeline of Stoa, a sovereign consultation-analysis
platform I co-developed for a NZ research firm (private repo; both modules
here are my authorship, built on a fork of UK i.AI's open-source Consult).

Most "reliability" in LLM pipelines is a retry decorator. That handles the
easy failure: the call didn't come back. The harder failure is the call
coming back with an answer the pipeline can't use, which is where a system
either degrades honestly or starts quietly making things up.

This exhibit is the two halves of that, from a pipeline that runs unattended
over tens of thousands of public submissions per job.

## `hierarchical_fallback.py` — degrading the answer, not the service

When the model is asked to place a free-text response into one of N specific
themes, some responses won't fit any. Both obvious options are bad: fail the
row and lose a real submission from a government consultation, or let the
model pick the nearest theme and fabricate a finding a human reviewer has to
catch later.

This takes the third option. It degrades **how specific the answer is**
rather than whether there is one:

1. Map to leaf themes (most specific).
2. Re-run the unmapped set with a more lenient prompt. A first-pass `OTHER`
   is often the model being conservative, not the response being off-topic.
3. Climb the parent hierarchy `P1 → P2 → P3…`, stopping at the first level
   that takes the response. A submission reported at "waste and recycling"
   is less useful than one reported at "kerbside collection frequency", and
   far more useful than one dropped.
4. If nothing fits, **keep it as `OTHER`**:

   ```python
   # Preserve OTHER when no parent can be resolved to a concrete leaf. A
   # synthetic sentiment category is not a valid final theme ID.
   ```

   That last step is the point of the module. The ladder exists to avoid
   losing data, but it stops short of inventing a mapping to avoid an empty
   cell — in a pipeline whose output goes into a public-consultation report,
   an unmapped response is a fact and a fabricated theme is a defect.

Note also the distinction the return signature preserves throughout:
`unprocessable` (the pipeline failed) is never merged with `OTHER` (the
model gave a legitimate "none of these"). Collapsing those two is how
systems end up reporting a quota error as a research finding.

## `provider_backoff.py` — deciding what's worth retrying

The infrastructure counterpart. An explicit retryable-error set rather than
`except Exception: retry`, matched on both typed provider exceptions and
their string forms, because these arrive wrapped by intermediate SDK layers
and the type isn't always preserved.

Two judgements in it:

- Server errors (5xx) back off **1.5× longer** than rate limits. A 429
  clears on a schedule; a 500 means the far side is degraded, and retrying
  it on the same curve makes that worse.
- A safety-filtered empty response raises rather than retries. The model
  declined on purpose; asking again identically changes nothing and just
  spends quota.

The AWS Bedrock path in the same system uses a hand-tuned throttling ladder
instead of a pure exponential curve — see
[02-bedrock-langchain-structured-outputs](../02-bedrock-langchain-structured-outputs).

## Related exhibits

| Exhibit | Layer |
|---|---|
| [01-llm-batch-reliability](../01-llm-batch-reliability) | batch integrity + strict-JSON re-prompting |
| [02-bedrock-langchain-structured-outputs](../02-bedrock-langchain-structured-outputs) | Bedrock throttling ladder |
| [03-model-router-fallback](../03-model-router-fallback) | cross-provider fallback chain |
| **16 (this)** | semantic degradation + retryability classification |

Prompt bodies, the theme-clustering agent, and the leaf-resolution rules are
redacted (client IP); `_standard_theme_mapping`, `_retry_theme_mapping` and
`_resolve_hierarchical_mappings_to_leaves` are reduced to their signatures
and docstrings for the same reason. The degradation strategy is the exhibit.
