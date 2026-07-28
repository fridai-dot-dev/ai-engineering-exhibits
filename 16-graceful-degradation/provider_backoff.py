"""Provider-level retry: distinguishing transient failure from terminal failure.

Extracted from the same analysis pipeline (my authorship). This is the
infrastructure counterpart to `hierarchical_fallback.py`: that module decides
what to do when the model answers unhelpfully, this one decides what to do
when the call does not come back at all.

The judgement being exercised is the same in both: never retry blindly, and
never treat a permanent error as a temporary one. A 429 is worth waiting for.
A malformed request is not -- retrying it just burns the quota that the 429
is already telling you is scarce.

Two things here are worth more than the code around them:

- The retryable-error set is explicit rather than "except Exception: retry".
  Both the typed provider exceptions and the string forms are matched,
  because in practice these errors arrive wrapped by intermediate SDK layers
  and the type is not always preserved.

- 500s get a 1.5x longer delay than 429s. A rate limit clears on a schedule;
  a server error usually means the far side is degraded, and hammering it on
  the same curve as a rate limit makes that worse.

Vendor-specific credentials, model IDs and client construction are redacted.
"""

import asyncio

# `google.api_core.exceptions` in the original; imported inside the function
# there because the provider is optional at runtime.
from google.api_core import exceptions as google_exceptions


async def generate(self, prompt: str, generation_config, max_retries: int = 5):
    """Generate text, retrying only on errors that can plausibly succeed later.

    Excerpted from the Gemini provider implementation. The equivalent AWS
    Bedrock path uses a hand-tuned throttling ladder instead of a pure
    exponential curve -- see 02-bedrock-langchain-structured-outputs.
    """
    base_delay = 1.0  # Start with 1 second

    for attempt in range(max_retries):
        try:
            chat = self.client_no_tools.start_chat()
            response = await chat.send_message_async(
                prompt,
                generation_config=generation_config
            )

            # Handle safety filters. An empty candidate list is not a
            # transport failure and must not be retried -- the model
            # deliberately declined, and asking again changes nothing.
            if not response.candidates:
                raise ValueError("No response generated - content may have been filtered")

            return response.text

        except Exception as e:
            # Check if it's a retryable error (rate limit, quota, or server error)
            error_str = str(e).lower()
            is_retryable = any(keyword in error_str for keyword in [
                '429', '499', '500', '502', '503', '504',
                'rate limit', 'quota', 'resource exhausted',
                'too many requests', 'service unavailable',
                'internal server error', 'bad gateway', 'gateway timeout'
            ])

            # Check for Google API specific exceptions
            if isinstance(e, (google_exceptions.ResourceExhausted,
                              google_exceptions.ServiceUnavailable,
                              google_exceptions.TooManyRequests,
                              google_exceptions.InternalServerError,
                              google_exceptions.BadGateway)):
                is_retryable = True

            if is_retryable and attempt < max_retries - 1:
                # Exponential backoff: 1s, 2s, 4s, 8s, 16s
                # For 500 errors, use slightly longer delays
                delay = base_delay * (2 ** attempt)
                if '500' in error_str or isinstance(e, google_exceptions.InternalServerError):
                    delay *= 1.5  # 50% longer for server errors
                await asyncio.sleep(delay)
                continue
            else:
                # Not a retryable error or max retries reached
                raise
