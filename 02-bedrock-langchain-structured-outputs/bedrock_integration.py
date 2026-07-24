"""
AWS Bedrock integration for a consultation-analysis pipeline using Meta Llama models.

Defaults:
- region: us-east-1
- test model: meta.llama3-3-8b-instruct-v1:0
- full model: meta.llama3-3-70b-instruct-v1:0

This module mirrors the interface expected by the pipeline:
- Provides create_structured_bedrock_llm returning an object with with_structured_output(schema)
- Structured output wrapper exposes ainvoke/invoke that return pydantic schema instances
"""

from __future__ import annotations

import json
import logging
import time
import random
from dataclasses import dataclass
from typing import Any, Dict, Optional, Type

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from langchain_aws import ChatBedrock
from pydantic import BaseModel

# Original import pulled a project-internal logging module; replaced with a
# plain stdlib logger so this file is readable standalone.
logger = logging.getLogger(__name__)


# Known Meta Llama model IDs in Bedrock (using inference profile ARNs)
LLAMA_MODELS = {
    "llama3-8b": "us.meta.llama3-3-8b-instruct-v1:0",
    "llama3-70b": "us.meta.llama3-3-70b-instruct-v1:0",
}


@dataclass
class BedrockConfig:
    model_id: str = LLAMA_MODELS["llama3-8b"]
    region_name: str = "us-east-1"  # Changed from ap-southeast-2 to avoid rate limits
    max_tokens: int = 1024  # generation cap per call; pipeline batches keep prompts small
    temperature: float = 0.2  # conservative defaults for determinism
    top_p: float = 0.9
    top_k: Optional[int] = None  # Llama ignores top_k if not supported
    stop_sequences: Optional[list[str]] = None


class BedrockLLMWithScratchpad:
    def __init__(
        self,
        config: BedrockConfig,
        enable_mental_scratchpad: bool = False,
        credentials_profile: Optional[str] = None,
    ) -> None:
        self.config = config
        self.enable_mental_scratchpad = enable_mental_scratchpad
        self.last_request_time = 0
        self.min_request_interval = 10.0  # Minimum 10 seconds between requests

        # AWS session/client
        session = (
            boto3.Session(profile_name=credentials_profile)
            if credentials_profile
            else boto3.Session()
        )
        self._runtime = session.client(
            service_name="bedrock-runtime",
            region_name=config.region_name,
            config=BotoConfig(
                retries={"max_attempts": 4, "mode": "adaptive"},  # Match standalone script
                read_timeout=600,  # Increased to 10 minutes for large datasets
                connect_timeout=60,
            ),
        )

        # LangChain ChatBedrock handles vendor marshalling; we still keep schema guardrails
        model_kwargs: Dict[str, Any] = {
            "temperature": config.temperature,
            "top_p": config.top_p,
        }
        # Only include supported knobs if user set them
        if config.top_k is not None:
            model_kwargs["top_k"] = config.top_k
        if config.stop_sequences:
            model_kwargs["stop"] = config.stop_sequences
        # Llama on Bedrock uses max_tokens for output cap
        model_kwargs["max_tokens"] = config.max_tokens

        self._llm = ChatBedrock(
            client=self._runtime,
            model_id=config.model_id,
            model_kwargs=model_kwargs,
            streaming=False,
        )

        logger.info(
            f"Initialized Bedrock (region={config.region_name}) model={config.model_id} "
            f"temp={config.temperature} top_p={config.top_p} max_tokens={config.max_tokens}"
        )

    def with_structured_output(self, schema: Type[BaseModel]) -> "BedrockStructuredOutput":
        return BedrockStructuredOutput(
            self._llm, 
            schema, 
            self.last_request_time, 
            self.min_request_interval,
            self._runtime,
            self.config.model_id
        )


class BedrockStructuredOutput:
    def __init__(self, llm: ChatBedrock, schema: Type[BaseModel], last_request_time: float = 0, min_request_interval: float = 10.0, runtime_client=None, model_id: str = None) -> None:
        self._llm = llm
        self._schema = schema
        self.last_request_time = last_request_time
        self.min_request_interval = min_request_interval
        self._runtime_client = runtime_client
        self._model_id = model_id

    async def ainvoke(self, inputs: Dict[str, Any]) -> BaseModel:
        return await self._invoke_structured(inputs)

    def invoke(self, inputs: Dict[str, Any]) -> BaseModel:
        import asyncio
        
        # Check if we're already in an event loop
        try:
            loop = asyncio.get_running_loop()
            # We're in an async context, need to use a different approach
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, self._invoke_structured(inputs))
                return future.result()
        except RuntimeError:
            # No event loop running, safe to use asyncio.run
            return asyncio.run(self._invoke_structured(inputs))

    async def _invoke_structured(self, inputs: Dict[str, Any]) -> BaseModel:
        max_retries = 3
        for attempt in range(max_retries):
            try:
                if isinstance(inputs, dict) and "text" in inputs:
                    prompt_text = inputs["text"]
                else:
                    prompt_text = str(inputs)

                schema_hint = self._schema.model_json_schema()
                
                # Enhanced prompt with more explicit JSON requirements
                if attempt == 0:
                    # [prompt text redacted — proprietary]
                    prompt = (
                        f"{prompt_text}\n\n"
                        "[prompt text redacted — proprietary]\n"
                        f"Schema: {json.dumps(schema_hint, indent=2)}\n"
                    )
                elif attempt == 1:
                    # [prompt text redacted — proprietary]
                    prompt = f"{prompt_text}\n\n[prompt text redacted — proprietary]\n"
                else:
                    # [prompt text redacted — proprietary]
                    prompt = f"{prompt_text}\n\n[prompt text redacted — proprietary]\n"

                # Format prompt using Meta Llama instruction format
                formatted_prompt = self._format_llama_prompt(prompt)
                response = await self._invoke_bedrock_async(formatted_prompt)
                cleaned = self._extract_json(str(response.content))
                
                # Enhanced JSON cleaning
                cleaned = self._clean_json_string(cleaned)
                
                data = json.loads(cleaned)
                return self._schema(**data)
                
            except json.JSONDecodeError as e:
                logger.warning(f"JSON parse attempt {attempt + 1} failed: {e}")
                if attempt == max_retries - 1:
                    logger.error(f"All JSON parsing attempts failed. Last error: {e}")
                    logger.error(f"Raw response: {str(response.content) if 'response' in locals() else 'No response'}")
                    raise ValueError(f"Failed to parse JSON after {max_retries} attempts: {e}")
                continue
            except Exception as e:
                logger.warning(f"Parse attempt {attempt + 1} failed: {e}")
                if attempt == max_retries - 1:
                    raise
                continue

    async def _invoke_bedrock_async(self, formatted_prompt: str):
        """Async wrapper for Bedrock invocation with throttling handling."""
        import asyncio
        loop = asyncio.get_event_loop()
        
        # Rate limiting: ensure minimum interval between requests
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        if time_since_last < self.min_request_interval:
            await asyncio.sleep(self.min_request_interval - time_since_last)
        
        max_retries = 8
        # Custom throttling delays: first 3 very short, 4th at least 61s, cap at 120s
        throttling_delays = [2.0, 5.0, 10.0, 61.0, 80.0, 100.0, 120.0, 120.0]
        
        for attempt in range(max_retries):
            try:
                self.last_request_time = time.time()
                # Use native Bedrock API with proper Meta Llama format
                return await loop.run_in_executor(None, self._invoke_native_bedrock, formatted_prompt)
            except ClientError as e:
                if e.response['Error']['Code'] == 'ThrottlingException':
                    if attempt < max_retries - 1:
                        # Use custom throttling delays with jitter
                        base_delay = throttling_delays[attempt]
                        delay = base_delay + random.uniform(0, 2)  # Add up to 2s jitter
                        logger.warning(f"Throttling detected, waiting {delay:.1f}s before retry {attempt + 1}/{max_retries}")
                        await asyncio.sleep(delay)
                        continue
                    else:
                        # Create a custom exception that won't show the raw ThrottlingException
                        logger.error("Max retries reached for throttling")
                        raise RuntimeError("Bedrock throttling: Maximum retry attempts exceeded. Please try again later.") from None
                else:
                    # Non-throttling error, re-raise immediately
                    raise
            except Exception as e:
                # Check if it's a throttling exception wrapped in another exception
                error_str = str(e).lower()
                if 'throttlingexception' in error_str or 'too many requests' in error_str:
                    if attempt < max_retries - 1:
                        # Use custom throttling delays with jitter
                        base_delay = throttling_delays[attempt]
                        delay = base_delay + random.uniform(0, 2)  # Add up to 2s jitter
                        logger.warning(f"⚠️ Throttling detected (wrapped), waiting {delay:.1f}s before retry {attempt + 1}/{max_retries}")
                        await asyncio.sleep(delay)
                        continue
                    else:
                        # Create a custom exception that won't show the raw ThrottlingException
                        logger.error("❌ Max retries reached for throttling (wrapped)")
                        raise RuntimeError("Bedrock throttling: Maximum retry attempts exceeded. Please try again later.") from None
                elif 'readtimeout' in error_str or 'timeout' in error_str:
                    if attempt < max_retries - 1:
                        # For timeouts, use shorter delay since it's not rate limiting
                        delay = 5.0 + random.uniform(0, 1)
                        logger.warning(f"⚠️ Timeout detected, waiting {delay:.1f}s before retry {attempt + 1}/{max_retries}")
                        await asyncio.sleep(delay)
                        continue
                    else:
                        logger.error("❌ Max retries reached for timeout")
                        raise
                else:
                    # Other errors, re-raise immediately
                    raise

    def _invoke_native_bedrock(self, formatted_prompt: str):
        """Invoke Bedrock using native API with proper Meta Llama format."""
        if not self._runtime_client or not self._model_id:
            # Fallback to LangChain if runtime client not available
            return self._llm.invoke(formatted_prompt)
        
        # Use native Bedrock API with Meta Llama format
        native_request = {
            "prompt": formatted_prompt,
            "max_gen_len": 4096,  # Match standalone script
            "temperature": 0.0,   # Match standalone script
            "top_p": 0.9          # Add top_p parameter from standalone script
        }
        
        response = self._runtime_client.invoke_model(
            modelId=self._model_id,
            body=json.dumps(native_request)
        )
        
        result = json.loads(response['body'].read())
        text = result.get('generation', 'No response')
        
        # Create a mock response object that matches LangChain's format
        class MockResponse:
            def __init__(self, content):
                self.content = content
        
        return MockResponse(text)

    def _format_llama_prompt(self, prompt: str) -> str:
        """Format prompt using Meta Llama instruction format."""
        return f"""<|begin_of_text|><|start_header_id|>user<|end_header_id|>
{prompt}
<|eot_id|>
<|start_header_id|>assistant<|end_header_id|>
"""

    @staticmethod
    def _extract_json(text: str) -> str:
        s = text.strip()
        if s.startswith("```json"):
            s = s[7:]
        if s.startswith("```"):
            s = s[3:]
        if s.endswith("```"):
            s = s[:-3]
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end >= start:
            return s[start : end + 1]
        return s
    
    @staticmethod
    def _clean_json_string(json_str: str) -> str:
        """Enhanced JSON cleaning to fix common LLM output issues."""
        import re
        
        # Remove any text before the first { or after the last }
        json_str = json_str.strip()
        
        # Find the JSON object boundaries
        start = json_str.find('{')
        end = json_str.rfind('}')
        
        if start == -1 or end == -1 or end <= start:
            return json_str
        
        json_str = json_str[start:end+1]
        
        # Fix common JSON issues
        # 1. Remove trailing commas before closing brackets/braces
        json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)
        
        # 2. Fix unescaped quotes in strings (basic approach)
        # This is tricky, so we'll be conservative and only fix obvious cases
        
        # 3. Ensure proper comma placement between array elements
        # Look for patterns like "}" "{" and add comma if missing
        json_str = re.sub(r'}\s*{\s*"', r'}, {"', json_str)
        
        # 4. Skip key quoting fix - LLM outputs valid JSON with quoted keys already
        
           # 5. Field name corrections are no longer needed - schema matches LLM output
        
        # 6. Remove any non-JSON characters that might have slipped in
        # Keep only JSON-relevant characters
        json_str = re.sub(r'[^\x20-\x7E\n\r\t]', '', json_str)
        
        return json_str


def create_structured_bedrock_llm(
    model_id: str = LLAMA_MODELS["llama3-8b"],
    region_name: str = "us-east-1",  # Changed from ap-southeast-2 to avoid rate limits
    temperature: float = 0.2,
    max_tokens: int = 1024,
    top_p: float = 0.9,
    top_k: Optional[int] = None,
    stop_sequences: Optional[list[str]] = None,
    enable_mental_scratchpad: bool = False,
    credentials_profile: Optional[str] = None,
    **_: Any,
) -> BedrockLLMWithScratchpad:
    config = BedrockConfig(
        model_id=model_id,
        region_name=region_name,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        top_k=top_k,
        stop_sequences=stop_sequences,
    )
    return BedrockLLMWithScratchpad(
        config=config,
        enable_mental_scratchpad=enable_mental_scratchpad,
        credentials_profile=credentials_profile,
    )


def create_structured_ollama_llm(**kwargs: Any):
    logger.warning(
        "create_structured_ollama_llm is deprecated; redirecting to Bedrock Llama integration."
    )
    # Allow callers who pass 'model' to map to Llama defaults
    model = kwargs.pop("model", None)
    if model and isinstance(model, str):
        lower = model.lower()
        if "llama" in lower:
            kwargs["model_id"] = LLAMA_MODELS["llama3-8b"]
    return create_structured_bedrock_llm(**kwargs)


def create_llama_test_llm(
    *,
    region_name: str = "us-east-1",  # Changed from ap-southeast-2 to avoid rate limits
    temperature: float = 0.2,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
) -> BedrockLLMWithScratchpad:
    return create_structured_bedrock_llm(
        model_id=LLAMA_MODELS["llama3-8b"],
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        credentials_profile=credentials_profile,
    )


def create_llama_full_llm(
    *,
    region_name: str = "us-east-1",  # Changed from ap-southeast-2 to avoid rate limits
    temperature: float = 0.1,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
) -> BedrockLLMWithScratchpad:
    return create_structured_bedrock_llm(
        model_id=LLAMA_MODELS["llama3-70b"],
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        credentials_profile=credentials_profile,
    )


# Original Mistral functions (restored for compatibility)
def create_mistral_test_llm(
    *,
    region_name: str = "ap-southeast-2",
    temperature: float = 0.2,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
) -> BedrockLLMWithScratchpad:
    """Create Mistral test LLM using the original BedrockStructuredOutput approach."""
    return create_structured_bedrock_llm(
        model_id="mistral.mixtral-8x7b-instruct-v0:1",
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        credentials_profile=credentials_profile,
    )


def create_mistral_full_llm(
    *,
    region_name: str = "ap-southeast-2",
    temperature: float = 0.1,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
) -> BedrockLLMWithScratchpad:
    """Create Mistral full LLM using the original BedrockStructuredOutput approach."""
    return create_structured_bedrock_llm(
        model_id="mistral.mistral-large-2402-v1:0",
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        credentials_profile=credentials_profile,
    )


# Mistral-specific structured output wrapper
class MistralStructuredOutput:
    """Custom structured output wrapper for Mistral models that don't support LangChain's structured output."""
    
    def __init__(self, llm, schema):
        self.llm = llm
        self.schema = schema
        self.schema_name = schema.__name__ if hasattr(schema, '__name__') else str(schema)
    
    def with_structured_output(self, schema, **kwargs):
        """Return a new instance with the schema to maintain compatibility with LangChain's interface."""
        return MistralStructuredOutput(self.llm, schema)
    
    async def ainvoke(self, inputs):
        """Async invoke with structured output parsing."""
        import json
        import re
        
        # Get the prompt text
        if isinstance(inputs, dict) and "text" in inputs:
            prompt_text = inputs["text"]
        else:
            prompt_text = str(inputs)
        
        # Add structured output instructions
        if self.schema is None:
            # Fallback to basic JSON instruction
            structured_prompt = f"{prompt_text}\n\nReturn ONLY valid JSON. Start with {{ and end with }}."
        else:
            schema_hint = self.schema.model_json_schema()
            # [prompt text redacted — proprietary]
            structured_prompt = (
                f"{prompt_text}\n\n"
                "[prompt text redacted — proprietary]\n"
                f"{json.dumps(schema_hint, indent=2)}\n"
            )
        
        # Call the underlying LLM
        response = await self.llm.ainvoke(structured_prompt)
        
        # Extract JSON from response
        content = str(response.content)
        cleaned = self._extract_json(content)
        
        try:
            data = json.loads(cleaned)
            if self.schema is not None:
                return self.schema(**data)
            else:
                # Return raw data if no schema specified
                return data
        except Exception as e:
            logger.warning(f"Failed to parse structured output: {e}")
            # Retry with simpler prompt
            retry_prompt = f"{prompt_text}\n\nReturn ONLY valid JSON. Start with {{ and end with }}."
            retry_response = await self.llm.ainvoke(retry_prompt)
            retry_content = str(retry_response.content)
            retry_cleaned = self._extract_json(retry_content)
            data = json.loads(retry_cleaned)
            if self.schema is not None:
                return self.schema(**data)
            else:
                return data
    
    def invoke(self, inputs):
        """Sync invoke with structured output parsing."""
        import asyncio
        
        # Check if we're already in an event loop
        try:
            loop = asyncio.get_running_loop()
            # We're in an async context, need to use a different approach
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, self.ainvoke(inputs))
                return future.result()
        except RuntimeError:
            # No event loop running, safe to use asyncio.run
            return asyncio.run(self.ainvoke(inputs))
    
    def _extract_json(self, text: str) -> str:
        """Extract JSON from text response."""
        import json
        import re
        
        # Try to find JSON in the response
        json_patterns = [
            r'\{.*\}',  # Basic JSON object
            r'\[.*\]',  # JSON array
        ]
        
        for pattern in json_patterns:
            matches = re.findall(pattern, text, re.DOTALL)
            for match in matches:
                try:
                    json.loads(match)
                    return match
                except json.JSONDecodeError:
                    continue
        
        # If no valid JSON found, return the original text
        return text


# Mistral-specific functions for proper API compatibility
def create_mistral_test_llm_proper(
    *,
    region_name: str = "ap-southeast-2",
    temperature: float = 0.2,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
):
    """Create a Mistral test LLM with proper API compatibility and 8000 token limit."""
    from langchain_aws import ChatBedrock
    
    # Create ChatBedrock instance directly for Mistral
    llm = ChatBedrock(
        model_id="mistral.mixtral-8x7b-instruct-v0:1",
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        model_kwargs={
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
        },
        credentials_profile_name=credentials_profile,
    )
    
    # Wrap with Mistral-compatible structured output
    return MistralStructuredOutput(llm, None)


def create_mistral_full_llm_proper(
    *,
    region_name: str = "ap-southeast-2",
    temperature: float = 0.1,
    max_tokens: int = 8000,
    top_p: float = 0.9,
    credentials_profile: Optional[str] = None,
):
    """Create a Mistral full LLM with proper API compatibility and 8000 token limit."""
    from langchain_aws import ChatBedrock
    
    # Create ChatBedrock instance directly for Mistral
    llm = ChatBedrock(
        model_id="mistral.mistral-large-2402-v1:0",
        region_name=region_name,
        temperature=temperature,
        max_tokens=max_tokens,
        model_kwargs={
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
        },
        credentials_profile_name=credentials_profile,
    )
    
    # Wrap with Mistral-compatible structured output
    return MistralStructuredOutput(llm, None)

