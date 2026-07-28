# AWS Bedrock + LangChain Structured Outputs

From the same platform's sovereign-deployment work (my authorship).
Wraps Meta Llama 3 8B/70B on AWS Bedrock via `langchain_aws.ChatBedrock`
with `.with_structured_output(schema)` returning validated Pydantic
instances. `models_excerpt.py` holds the response schemas (enums +
validators).

Context: part of an AWS migration I led (Bedrock evaluation, GPU
self-hosting of Llama 70B via Ollama on p3-class instances, RunPod
test rigs) for a data-sovereignty-constrained client.

## Throttling: a hand-tuned ladder, not an exponential curve

The retry behaviour in `_invoke_bedrock_async` is the part of this file
worth reading. Bedrock enforces a **per-minute** token quota, so a
textbook exponential backoff (1s, 2s, 4s, 8s…) spends every one of its
attempts inside the same window that is already exhausted, then gives up
just as the window is about to reset. The delays here are shaped to the
quota instead:

```python
throttling_delays = [2.0, 5.0, 10.0, 61.0, 80.0, 100.0, 120.0, 120.0]
```

Three fast retries absorb incidental contention. If those fail, the
fourth waits **61 seconds** — past the quota boundary — because at that
point the evidence says the minute itself is spent, not that the call
was unlucky. Jitter (up to 2s) is added on every attempt to stop
concurrent workers resynchronising into a thundering herd.

The rest of the error handling follows from operating this on real runs:

- **Two catch paths for one error.** `ThrottlingException` is matched as a
  typed `ClientError` *and* by string-sniffing wrapped exceptions, because
  intermediate SDK layers do not reliably preserve the type.
- **Timeouts are not throttling.** They get a short 5s delay rather than
  the quota ladder — nothing is rate-limited, the request just died.
- **Non-throttling `ClientError`s re-raise immediately.** A malformed
  request will fail identically on attempt eight.
- **Failure surfaces as a clean `RuntimeError`**, raised `from None`, so
  operators get "Bedrock throttling: maximum retry attempts exceeded"
  rather than a raw botocore traceback.
- Supporting config: botocore `retries={"max_attempts": 4, "mode":
  "adaptive"}`, a 600s read timeout for large batches, and a
  `min_request_interval` pacing gate ahead of the call.

For the semantic half of this system's failure handling — what happens
when the call *succeeds* but the answer is unusable — see
[16-graceful-degradation](../16-graceful-degradation).
