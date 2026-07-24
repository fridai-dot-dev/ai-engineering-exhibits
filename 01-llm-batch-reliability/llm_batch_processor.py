import asyncio
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

try:
    import openai  # type: ignore
    OpenAI_BadRequestError = openai.BadRequestError
except Exception:  # openai is optional; define fallback error type
    openai = None  # type: ignore
    class OpenAI_BadRequestError(Exception):
        pass
import pandas as pd
try:
    import tiktoken  # type: ignore
except Exception:
    tiktoken = None  # type: ignore
from langchain_core.prompts import PromptTemplate
from langchain_core.runnables import Runnable
from pydantic import ValidationError
from tenacity import (
    before,
    before_sleep_log,
    retry,
    stop_after_attempt,
    wait_random_exponential,
)

# Original import pulled a project-internal logging module; replaced with a
# plain stdlib logger so this file is readable standalone.
logger = logging.getLogger(__name__)


@dataclass
class BatchPrompt:
    prompt_string: str
    response_ids: list[int]


def _preprocess_input_data(input_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Pre-filter problematic inputs and create local fallback responses."""
    if 'response' not in input_df.columns:
        return input_df, pd.DataFrame()
    
    # Identify blank/whitespace-only responses
    blank_mask = input_df['response'].isna() | (input_df['response'].astype(str).str.strip() == '')
    
    if not blank_mask.any():
        return input_df, pd.DataFrame()
    
    # Split into processable and pre-handled
    processable_df = input_df[~blank_mask].copy()
    blank_df = input_df[blank_mask].copy()
    
    # Create local fallback responses for blank inputs
    if len(blank_df) > 0:
        # For sentiment analysis, tag as NONE (unclear position)
        blank_df = blank_df.copy()
        blank_df['position'] = 'NONE'
        logger.info(f"Pre-filtered {len(blank_df)} blank/whitespace responses as NONE")
    
    return processable_df, blank_df


async def batch_and_run(
    input_df: pd.DataFrame,
    prompt_template: str | Path | PromptTemplate,
    llm: Runnable,
    batch_size: int = 10,
    partition_key: str | None = None,
    integrity_check: bool = False,
    concurrency: int = 1,
    progress_callback: callable = None,
    **kwargs: Any,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Process a DataFrame of responses in batches using an LLM.

    Args:
        input_df (pd.DataFrame): DataFrame containing input to be processed.
            Must include a 'response_id' column.
        prompt_template (Union[str, Path, PromptTemplate]): Template for LLM prompts.
            Can be a string (file path), Path object, or PromptTemplate.
        llm (Runnable): LangChain Runnable instance that will process the prompts.
        batch_size (int, optional): Number of input rows to process in each batch.
            Defaults to 10.
        partition_key (str | None, optional): Optional column name to group input rows
            before batching. Defaults to None.
        integrity_check (bool, optional): If True, verifies that all input
            response IDs are present in LLM output.
            If False, no integrity checking or retrying occurs. Defaults to False.
        concurrency (int, optional): Maximum number of simultaneous LLM calls allowed.
            Defaults to 10.
        **kwargs (Any): Additional keyword arguments to pass to the prompt template.

    Returns:
        pd.DataFrame: DataFrame containing the original responses merged with the
            LLM-processed results.
    Returns:
        tuple[pd.DataFrame, pd.DataFrame]:
            A tuple containing two DataFrames:
                - The first DataFrame contains the rows that were successfully processes by the LLM
                - The second DataFrame contains the rows that could not be processed by the LLM
    """

    # Allow env override of batch size
    try:
        env_batch_size = int(os.getenv("BATCH_SIZE", "0") or 0)
        if env_batch_size > 0:
            batch_size = env_batch_size
    except Exception:
        pass
    logger.info(f"Running batch and run with batch size {batch_size}")
    
    # Pre-filter problematic inputs
    processable_df, pre_handled_df = _preprocess_input_data(input_df)
    
    if len(processable_df) == 0:
        # All inputs were pre-handled
        return pre_handled_df, pd.DataFrame()
    
    prompt_template = convert_to_prompt_template(prompt_template)
    batch_prompts = generate_prompts(
        prompt_template,
        processable_df,
        batch_size=batch_size,
        partition_key=partition_key,
        **kwargs,
    )
    processed_rows, failed_ids = await call_llm(
        batch_prompts=batch_prompts,
        llm=llm,
        integrity_check=integrity_check,
        concurrency=concurrency,
        progress_callback=progress_callback,
    )
    processed_results = process_llm_responses(processed_rows, processable_df)

    if failed_ids:
        # First validation-level retry (batch_size=1)
        retry_df = processable_df[processable_df["response_id"].isin(failed_ids)]
        retry_prompts = generate_prompts(
            prompt_template, retry_df, batch_size=1, partition_key=None, **kwargs
        )
        # Add strict JSON reminder to each retry prompt
        # [prompt text redacted — proprietary]
        strict_hint = "[prompt text redacted — proprietary]"
        retry_prompts = [
            BatchPrompt(prompt_string=p.prompt_string + strict_hint, response_ids=p.response_ids)
            for p in retry_prompts
        ]
        retry_results, unprocessable_ids = await call_llm(
            batch_prompts=retry_prompts,
            llm=llm,
            integrity_check=integrity_check,
            concurrency=concurrency,
            progress_callback=progress_callback,
        )
        retry_processed_results = process_llm_responses(retry_results, retry_df)
        processed_results = pd.concat([processed_results, retry_processed_results])

        # Determine which ids are still missing after first retry
        present_ids_after_retry = set()
        if not retry_processed_results.empty:
            if "response_id" in retry_processed_results.columns:
                present_ids_after_retry = set(retry_processed_results["response_id"].astype(int).tolist())
        remaining_ids = [rid for rid in retry_df["response_id"].astype(int).tolist() if rid not in present_ids_after_retry]

        # Second validation-level retry with extra hint if needed
        if remaining_ids:
            retry2_df = retry_df[retry_df["response_id"].isin(remaining_ids)]
            retry2_prompts = generate_prompts(
                prompt_template, retry2_df, batch_size=1, partition_key=None, **kwargs
            )
            # [prompt text redacted — proprietary]
            extra_hint = "[prompt text redacted — proprietary]"
            retry2_prompts = [
                BatchPrompt(prompt_string=p.prompt_string + extra_hint, response_ids=p.response_ids)
                for p in retry2_prompts
            ]
            retry2_results, unprocessable_ids2 = await call_llm(
                batch_prompts=retry2_prompts,
                llm=llm,
                integrity_check=integrity_check,
                concurrency=concurrency,
                progress_callback=progress_callback,
            )
            retry2_processed_results = process_llm_responses(retry2_results, retry2_df)
            processed_results = pd.concat([processed_results, retry2_processed_results])

            # Final unprocessable = whatever still didn't return
            present_ids_after_retry2 = set()
            if not retry2_processed_results.empty and "response_id" in retry2_processed_results.columns:
                present_ids_after_retry2 = set(retry2_processed_results["response_id"].astype(int).tolist())
            still_missing = [rid for rid in remaining_ids if rid not in present_ids_after_retry2]
            unprocessable_df = retry2_df.loc[retry2_df["response_id"].isin(still_missing)]
        else:
            unprocessable_df = pd.DataFrame()
    else:
        unprocessable_df = pd.DataFrame()
    
    # Combine with pre-handled results
    if len(pre_handled_df) > 0:
        processed_results = pd.concat([processed_results, pre_handled_df], ignore_index=True)
    
    return processed_results, unprocessable_df


def load_prompt_from_file(file_path: str | Path) -> str:
    """Load a prompt template from a text file in the prompts directory.

    Args:
        file_path (str | Path): Name of the prompt file (without .txt extension)
            or Path object pointing to the file.

    Returns:
        str: Content of the prompt template file.
    """
    parent_dir = Path(__file__).parent
    with Path.open(parent_dir / "prompts" / f"{file_path}.txt", encoding="utf-8") as file:
        return file.read()


def convert_to_prompt_template(prompt_template: str | Path | PromptTemplate):
    """Convert various input types to a LangChain PromptTemplate.

    Args:
        prompt_template (str | Path | PromptTemplate): Input template that can be either:
            - str: Name of a prompt file in the prompts directory (without .txt extension)
            - Path: Path object pointing to a prompt file
            - PromptTemplate: Already initialized LangChain PromptTemplate

    Returns:
        PromptTemplate: Initialized LangChain PromptTemplate object.

    Raises:
        TypeError: If prompt_template is not one of the expected types.
        FileNotFoundError: If using str/Path input and the prompt file doesn't exist.
    """
    if isinstance(prompt_template, str | Path):
        prompt_content = load_prompt_from_file(prompt_template)
        template = PromptTemplate.from_template(template=prompt_content)
    elif isinstance(prompt_template, PromptTemplate):
        template = prompt_template
    else:
        msg = "Invalid prompt_template type. Expected str, Path, or PromptTemplate."
        raise TypeError(msg)
    return template


def partition_dataframe(
    df: pd.DataFrame, partition_key: Optional[str]
) -> list[pd.DataFrame]:
    """Splits the DataFrame into partitions based on the partition_key if provided."""
    if partition_key:
        return [group.reset_index(drop=True) for _, group in df.groupby(partition_key)]
    return [df]


def split_overflowing_batch(
    batch: pd.DataFrame, allowed_tokens: int
) -> list[pd.DataFrame]:
    """
    Splits a DataFrame batch into smaller sub-batches such that each sub-batch's total token count
    does not exceed the allowed token limit.

    Args:
        batch (pd.DataFrame): The input DataFrame to split.
        allowed_tokens (int): The maximum allowed number of tokens per sub-batch.

    Returns:
        list[pd.DataFrame]: A list of sub-batches, each within the token limit.
    """
    # Expand rows: if a single row exceeds allowed_tokens, chunk its 'response' into pieces
    expanded_rows: list[pd.Series] = []
    model_for_tokens = os.environ.get("MODEL_NAME")
    for _, row in batch.iterrows():
        row_json_tokens = calculate_string_token_length(row.to_json(), model=model_for_tokens)
        if row_json_tokens <= allowed_tokens:
            expanded_rows.append(row)
            continue
        # Attempt chunking only if response text exists
        response_text = str(row.get("response", ""))
        if not response_text:
            logging.warning(
                f"Row at index {row.name} exceeds allowed token limit ({row_json_tokens} > {allowed_tokens}). No 'response' field to chunk; skipping row."
            )
            continue
        # Use conservative per-chunk token budget
        per_chunk_budget = max(min(allowed_tokens - 512, allowed_tokens // 2), 512)
        if tiktoken is not None:
            try:
                # Chunk by tokens using tiktoken base encoding
                enc = tiktoken.get_encoding("cl100k_base")
                token_ids = enc.encode(response_text)
                num_chunks = (len(token_ids) + per_chunk_budget - 1) // per_chunk_budget
                for ci in range(num_chunks):
                    start = ci * per_chunk_budget
                    end = min(start + per_chunk_budget, len(token_ids))
                    chunk_text = enc.decode(token_ids[start:end])
                    new_row = row.copy()
                    new_row["response"] = chunk_text
                    new_row["response_chunk_index"] = ci + 1
                    new_row["response_num_chunks"] = num_chunks
                    expanded_rows.append(new_row)
                logging.info(
                    f"Chunked row at index {row.name} into {num_chunks} pieces to fit token limits."
                )
            except Exception as e:
                logging.warning(
                    f"Failed to chunk oversized row at index {row.name}: {e}. Skipping row."
                )
                continue
        else:
            # Fallback: chunk by character length, approximating 4 chars per token
            chars_budget = max(per_chunk_budget * 4, 512)
            total_len = len(response_text)
            num_chunks = (total_len + chars_budget - 1) // chars_budget
            for ci in range(num_chunks):
                start = ci * chars_budget
                end = min(start + chars_budget, total_len)
                chunk_text = response_text[start:end]
                new_row = row.copy()
                new_row["response"] = chunk_text
                new_row["response_chunk_index"] = ci + 1
                new_row["response_num_chunks"] = num_chunks
                expanded_rows.append(new_row)
            logging.info(
                f"Chunked row at index {row.name} into {num_chunks} char-based pieces (no tiktoken)."
            )

    # Now pack expanded rows into sub-batches by token sum
    sub_batches: list[pd.DataFrame] = []
    current_rows: list[pd.Series] = []
    current_token_sum = 0
    for series_row in expanded_rows:
        row_tokens = calculate_string_token_length(series_row.to_json(), model=model_for_tokens)
        if row_tokens > allowed_tokens:
            # Should not happen after chunking; skip as safeguard
            logging.warning(
                f"Row still exceeds allowed token limit after chunking ({row_tokens} > {allowed_tokens}). Skipping."
            )
            continue
        if current_token_sum + row_tokens > allowed_tokens:
            if current_rows:
                sub_batches.append(pd.DataFrame(current_rows).reset_index(drop=True))
            current_rows = [series_row]
            current_token_sum = row_tokens
        else:
            current_rows.append(series_row)
            current_token_sum += row_tokens

    if current_rows:
        sub_batches.append(pd.DataFrame(current_rows).reset_index(drop=True))
    return sub_batches


def batch_task_input_df(
    df: pd.DataFrame,
    allowed_tokens: int,
    batch_size: int,
    partition_key: Optional[str] = None,
) -> list[pd.DataFrame]:
    """
    Partitions and batches a DataFrame according to a token limit and batch size, optionally using a partition key. Batches that exceed the token limit are further split.

    Args:
        df (pd.DataFrame): The input DataFrame to batch.
        allowed_tokens (int): Maximum allowed tokens per batch.
        batch_size (int): Maximum number of rows per batch before token filtering.
        partition_key (Optional[str], optional): Column name to partition the DataFrame by.
            Defaults to None.

    Returns:
        list[pd.DataFrame]: A list of batches, each within the specified token and size limits.
    """
    batches = []
    partitions = partition_dataframe(df, partition_key)

    for partition in partitions:
        partition_batches = [
            partition.iloc[i : i + batch_size].reset_index(drop=True)
            for i in range(0, len(partition), batch_size)
        ]
        for batch in partition_batches:
            batch_length = calculate_string_token_length(batch.to_json())
            if batch_length <= allowed_tokens:
                batches.append(batch)
            else:
                sub_batches = split_overflowing_batch(batch, allowed_tokens)
                batches.extend(sub_batches)
    return batches


def generate_prompts(
    prompt_template: PromptTemplate,
    input_data: pd.DataFrame,
    batch_size: int = 50,
    max_prompt_length: int = 50_000,
    partition_key: str | None = None,
    **kwargs,
) -> list[BatchPrompt]:
    """
    Generate a list of BatchPrompt objects by splitting the input DataFrame into batches
    and formatting each batch using a prompt template.

    The function first calculates the token length of the prompt template to determine
    the allowed tokens available for the input data. It then splits the input data into batches,
    optionally partitioning by a specified key. Each batch is then formatted into a prompt string
    using the provided prompt template, and a BatchPrompt is created containing the prompt string
    and a list of response IDs from the batch.

    Args:
        prompt_template (PromptTemplate): An object with a 'template' attribute and a 'format' method
            used to create a prompt string from a list of response dictionaries.
        input_data (pd.DataFrame): A DataFrame containing the input responses, with at least a
            'response_id' column.
        batch_size (int, optional): Maximum number of rows to include in each batch. Defaults to 50.
        max_prompt_length (int, optional): The maximum total token length allowed for the prompt,
            including both the prompt template and the input data. Defaults to 50,000.
        partition_key (str | None, optional): Column name used to partition the DataFrame before batching.
            If provided, the DataFrame will be grouped by this key so that rows with the same value
            remain in the same batch. Defaults to None.
        **kwargs: Additional keyword arguments to pass to the prompt template's format method.

    Returns:
        list[BatchPrompt]: A list of BatchPrompt objects where each object contains:
            - prompt_string: The formatted prompt string for a batch.
            - response_ids: A list of response IDs corresponding to the rows in that batch.
    """
    # Compute conservative token budget using env context if available
    prompt_token_length = calculate_string_token_length(prompt_template.template)
    try:
        env_ctx = int(os.getenv("OLLAMA_NUM_CTX", "0") or 0)
    except Exception:
        env_ctx = 0
    if env_ctx and env_ctx > 0:
        # Reserve ~25% for safety and a fixed output margin (default 1024)
        try:
            output_margin = int(os.getenv("OUTPUT_TOKEN_MARGIN", "1024"))
        except Exception:
            output_margin = 1024
        usable_ctx = max(int(env_ctx * 0.75) - output_margin, 1024)
        base_limit = min(max_prompt_length, usable_ctx)
    else:
        base_limit = max_prompt_length
    allowed_tokens_for_data = max(base_limit - prompt_token_length, 512)
    batches = batch_task_input_df(
        input_data, allowed_tokens_for_data, batch_size, partition_key
    )
    prompts = [build_prompt(prompt_template, batch, **kwargs) for batch in batches]
    return prompts


async def call_llm(
    batch_prompts: list[BatchPrompt],
    llm: Runnable,
    concurrency: int = 10,
    integrity_check: bool = False,
    progress_callback: callable = None,
) -> tuple[list[dict], list[int]]:
    """Process multiple batches of prompts concurrently through an LLM with retry logic."""
    semaphore = asyncio.Semaphore(concurrency)

    @retry(
        wait=wait_random_exponential(min=1, max=10),  # Reduced max wait from 20 to 10 seconds
        stop=stop_after_attempt(3),  # Reduced from 6 to 3 attempts to prevent long waits
        before=before.before_log(logger=logger, log_level=logging.DEBUG),
        before_sleep=lambda retry_state: None,  # Suppress error logging for throttling
        reraise=True,
    )
    async def async_llm_call(batch_prompt, batch_index) -> tuple[list[dict], list[int]]:
        async with semaphore:
            try:
                # Debug: Log the prompt being sent for theme mapping
                if "theme_mapping" in str(batch_prompt.prompt_string):
                    logger.info(f"=== THEME MAPPING LLM CALL DEBUG ===")
                    logger.info(f"Processing response IDs: {batch_prompt.response_ids}")
                    logger.info(f"Prompt length: {len(batch_prompt.prompt_string)} characters")
                    logger.info(f"Prompt preview (first 500 chars): {batch_prompt.prompt_string[:500]}...")
                
                llm_response = await llm.ainvoke(batch_prompt.prompt_string)
                all_results = (
                    llm_response.dict()
                    if hasattr(llm_response, "dict")
                    else llm_response
                )
                
                # Debug: Log the response received
                if "theme_mapping" in str(batch_prompt.prompt_string):
                    logger.info(f"LLM Response received: {all_results}")
                    logger.info("=== END THEME MAPPING LLM CALL DEBUG ===")
                
                # Check if the response has the expected structure
                if isinstance(all_results, dict):
                    if "responses" not in all_results:
                        logger.warning(f"Response missing 'responses' key. Keys: {list(all_results.keys())}")
                        logger.warning(f"Raw response: {all_results}")
                        return [], batch_prompt.response_ids
                    responses = all_results["responses"]
                else:
                    if not hasattr(all_results, "responses"):
                        logger.warning(f"Response object missing 'responses' attribute. Type: {type(all_results)}")
                        logger.warning(f"Raw response: {all_results}")
                        return [], batch_prompt.response_ids
                    responses = all_results.responses
                    
            except (OpenAI_BadRequestError, ValueError, json.JSONDecodeError) as e:
                logger.warning(f"LLM call failed: {e}")
                return [], batch_prompt.response_ids
            except ValidationError as e:
                logger.warning(f"Validation error: {e}")
                return [], batch_prompt.response_ids
            except KeyError as e:
                logger.warning(f"KeyError accessing response: {e}")
                logger.warning(f"Response structure: {all_results}")
                return [], batch_prompt.response_ids

            # Only call progress callback if batch succeeded
            if progress_callback:
                progress_callback(batch_index + 1, len(batch_prompts), f"Processed batch {batch_index + 1}")

            if integrity_check:
                failed_ids = get_missing_response_ids(
                    batch_prompt.response_ids, all_results
                )
                return responses, failed_ids
            else:
                return responses, []

    results = await asyncio.gather(
        *[async_llm_call(batch_prompt, i) for i, batch_prompt in enumerate(batch_prompts)]
    )
    valid_inputs = [row for result, _ in results for row in result]
    failed_response_ids = [
        failed_response_id
        for _, batch_failures in results
        for failed_response_id in batch_failures
    ]

    return valid_inputs, failed_response_ids


def get_missing_response_ids(
    input_response_ids: list[int], parsed_response: dict
) -> list[int]:
    """Identify which response IDs are missing from the LLM's parsed response.

    Args:
        input_response_ids (set[str]): Set of response IDs that were included in the
            original prompt.
        parsed_response (dict): Parsed response from the LLM containing a 'responses' key
            with a list of dictionaries, each containing a 'response_id' field.

    Returns:
        set[str]: Set of response IDs that are missing from the parsed response.
    """

    response_ids_set = {int(response_id) for response_id in input_response_ids}
    returned_ids_set = {
        int(element["response_id"])
        for element in parsed_response["responses"]
        if element.get("response_id", False)
    }

    missing_ids = list(response_ids_set - returned_ids_set)
    if missing_ids:
        logger.info(f"Missing response IDs from LLM output: {missing_ids}")
    return missing_ids


def process_llm_responses(
    llm_responses: list[dict[str, Any]], responses: pd.DataFrame
) -> pd.DataFrame:
    """Process and merge LLM responses with the original DataFrame.

    Args:
        llm_responses (list[dict[str, Any]]): List of LLM response dictionaries, where each
            dictionary contains a 'responses' key with a list of individual response objects.
        responses (pd.DataFrame): Original DataFrame containing the input responses, must
            include a 'response_id' column.

    Returns:
        pd.DataFrame: A merged DataFrame containing:
            - If response_id exists in LLM output: Original responses joined with LLM results
              on response_id (inner join)
            - If no response_id in LLM output: DataFrame containing only the LLM results
    """
    responses.loc[:, "response_id"] = responses["response_id"].astype(int)
    task_responses = pd.DataFrame(llm_responses)
    if "response_id" in task_responses.columns:
        task_responses["response_id"] = task_responses["response_id"].astype(int)
        merged = responses.merge(task_responses, how="inner", on="response_id")
        # Consolidate duplicate response_ids for sentiment/detail detection outputs (from chunking)
        merged = _consolidate_sentiment_duplicates(merged)
        # Consolidate duplicate response_ids for theme mapping outputs (from chunking)
        merged = _consolidate_theme_mapping_duplicates(merged)
        return merged
    return task_responses


def _consolidate_sentiment_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    """Consolidate duplicate response_ids for sentiment and detail detection outputs using majority vote.

    Applies when the output columns are compatible with sentiment (contain 'position' field) 
    or detail detection (contain 'evidence_rich' field), but not mapping/theme generation specific fields.
    """
    if "response_id" not in df.columns:
        return df
    
    # Check if this is sentiment analysis or detail detection
    is_sentiment = "position" in df.columns
    is_detail_detection = "evidence_rich" in df.columns
    
    if not (is_sentiment or is_detail_detection):
        return df

    # Avoid consolidating for other tasks
    disallowed_fields = {"labels", "stances", "reasons", "topic_label", "topic_description"}
    if any(col in df.columns for col in disallowed_fields):
        return df

    if not df["response_id"].duplicated().any():
        return df

    if is_sentiment:
        def choose_position(series: pd.Series) -> str:
            counts = series.value_counts()
            if counts.empty:
                return "NONE"
            top = counts.max()
            tied = counts[counts == top].index.tolist()
            if len(tied) == 1:
                return tied[0]
            # Prefer NONE on ties (unclear position takes precedence)
            if "NONE" in tied:
                return "NONE"
            # Deterministic fallback
            return sorted(tied)[0]

        majority_positions = df.groupby("response_id")["position"].agg(choose_position)
        # Keep first occurrence per response_id to preserve original columns, then override position
        deduped = df.sort_values(["response_id"]).drop_duplicates("response_id", keep="first").copy()
        deduped["position"] = deduped["response_id"].map(majority_positions)
        return deduped
    
    elif is_detail_detection:
        def choose_evidence_rich(series: pd.Series) -> str:
            counts = series.value_counts()
            if counts.empty:
                return "NO"
            top = counts.max()
            tied = counts[counts == top].index.tolist()
            if len(tied) == 1:
                return tied[0]
            # Prefer YES on ties (if any chunk is evidence-rich, consider the whole response evidence-rich)
            if "YES" in tied:
                return "YES"
            # Deterministic fallback
            return sorted(tied)[0]

        majority_evidence_rich = df.groupby("response_id")["evidence_rich"].agg(choose_evidence_rich)
        # Keep first occurrence per response_id to preserve original columns, then override evidence_rich
        deduped = df.sort_values(["response_id"]).drop_duplicates("response_id", keep="first").copy()
        deduped["evidence_rich"] = deduped["response_id"].map(majority_evidence_rich)
        return deduped
    
    return df


def _consolidate_theme_mapping_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    """Consolidate duplicate response_ids for theme mapping outputs from chunking.
    
    When a response is chunked due to length, each chunk is processed separately,
    creating multiple rows with the same response_id but potentially different
    labels/reasons/stances. This function merges them intelligently.
    
    Strategy:
    - Collect all unique labels across all chunks for each response_id
    - For each unique label, collect up to 3 reasons (from different chunks)
    - For stances, use majority vote if present
    - Ensure labels, reasons, and stances lists have equal lengths
    """
    if "response_id" not in df.columns:
        return df
    
    # Check if this is theme mapping (has labels field)
    if "labels" not in df.columns:
        return df
    
    # Skip if no duplicates
    if not df["response_id"].duplicated().any():
        return df
    
    # Skip if this looks like sentiment/detail detection (avoid double-processing)
    if "position" in df.columns or "evidence_rich" in df.columns:
        # But only skip if it doesn't also have labels (sentiment doesn't have labels)
        if "labels" not in df.columns or ("position" in df.columns and "labels" not in df.columns):
            return df
    
    def consolidate_mapping(row_group: pd.DataFrame) -> dict:
        """Consolidate mapping results from multiple chunks for a single response_id."""
        # Get the first row to preserve original columns (like response text)
        first_row = row_group.iloc[0].to_dict()
        response_id = first_row['response_id']
        
        # Collect all labels from all chunks
        all_labels = []
        labels_to_reasons = {}  # label -> list of reasons
        labels_to_stances = {}  # label -> list of stances
        
        has_stances = 'stances' in row_group.columns
        
        for _, row in row_group.iterrows():
            labels = row.get('labels', [])
            reasons = row.get('reasons', [])
            stances = row.get('stances', []) if has_stances else []
            
            # Ensure labels is a list
            if not isinstance(labels, list):
                if pd.isna(labels):
                    labels = []
                elif isinstance(labels, str):
                    try:
                        import ast
                        labels = ast.literal_eval(labels) if labels.strip() else []
                    except:
                        labels = []
                else:
                    labels = []
            
            # Ensure reasons and stances are lists
            if not isinstance(reasons, list):
                reasons = [reasons] if not pd.isna(reasons) else []
            if has_stances and not isinstance(stances, list):
                stances = [stances] if not pd.isna(stances) else []
            
            # Collect labels and their corresponding reasons/stances
            for i, label in enumerate(labels):
                if label and not pd.isna(label):
                    # Collect unique labels (preserve order of first occurrence)
                    if label not in all_labels:
                        all_labels.append(label)
                    
                    # Collect reason for this label (up to 3 per label)
                    if label not in labels_to_reasons:
                        labels_to_reasons[label] = []
                    if i < len(reasons) and reasons[i] and not pd.isna(reasons[i]):
                        reason = str(reasons[i]).strip()
                        if reason and reason not in labels_to_reasons[label]:
                            labels_to_reasons[label].append(reason)
                    
                    # Collect stance for this label (for majority vote)
                    if has_stances:
                        if label not in labels_to_stances:
                            labels_to_stances[label] = []
                        if i < len(stances) and stances[i] and not pd.isna(stances[i]):
                            labels_to_stances[label].append(stances[i])
        
        # Build consolidated lists
        consolidated_labels = []
        consolidated_reasons = []
        consolidated_stances = []
        
        for label in all_labels:
            consolidated_labels.append(label)
            
            # Collect up to 3 reasons for this label
            label_reasons = labels_to_reasons.get(label, [])
            # Take up to 3 unique reasons
            unique_reasons = []
            for reason in label_reasons:
                if reason not in unique_reasons:
                    unique_reasons.append(reason)
                if len(unique_reasons) >= 3:
                    break
            
            # If we have reasons, join them; otherwise use a default
            if unique_reasons:
                # Join multiple reasons with " | " separator
                consolidated_reason = " | ".join(unique_reasons[:3])
            else:
                consolidated_reason = "No specific reason provided"
            consolidated_reasons.append(consolidated_reason)
            
            # Majority vote for stance if present
            if has_stances:
                label_stances = labels_to_stances.get(label, [])
                if label_stances:
                    # Count stance occurrences
                    stance_counts = {}
                    for stance in label_stances:
                        stance_counts[stance] = stance_counts.get(stance, 0) + 1
                    
                    # Find majority stance
                    max_count = max(stance_counts.values())
                    majority_stances = [s for s, c in stance_counts.items() if c == max_count]
                    
                    # If tied, prefer in order: MIXED > AGREE > DISAGREE (more inclusive)
                    if "MIXED" in majority_stances:
                        consolidated_stance = "MIXED"
                    elif "AGREE" in majority_stances:
                        consolidated_stance = "AGREE"
                    elif "DISAGREE" in majority_stances:
                        consolidated_stance = "DISAGREE"
                    else:
                        consolidated_stance = sorted(majority_stances)[0]
                else:
                    consolidated_stance = "MIXED"  # Default if no stances found
                consolidated_stances.append(consolidated_stance)
        
        # Build consolidated result
        result = first_row.copy()
        result['labels'] = consolidated_labels
        result['reasons'] = consolidated_reasons
        if has_stances:
            result['stances'] = consolidated_stances
        
        return result
    
    # Group by response_id and consolidate
    consolidated_rows = []
    for response_id, group in df.groupby('response_id'):
        consolidated = consolidate_mapping(group)
        consolidated_rows.append(consolidated)
    
    # Create new DataFrame from consolidated rows
    consolidated_df = pd.DataFrame(consolidated_rows)
    
    logger.info(f"Consolidated {len(df)} chunked rows into {len(consolidated_df)} unique response mappings")
    
    return consolidated_df


def calculate_string_token_length(input_text: str, model: str = None) -> int:
    """
    Calculates the number of tokens in a given string using the specified model's tokenizer.

    Args:
        input_text (str): The input string to tokenize.
        model (str, optional): The model name used for tokenization. If not provided,
            uses the MODEL_NAME environment variable or defaults to "gpt-4o".

    Returns:
        int: The number of tokens in the input string.
    """
    # Use the MODEL_NAME env var if no model is provided; otherwise default to "gpt-4o"
    model = model or os.environ.get("MODEL_NAME", "gpt-4o")

    model_lower = (model or "").lower()

    # Handle Mixtral/Mistral families explicitly
    if ("mixtral" in model_lower) or ("mistral" in model_lower):
        # Prefer HF tokenizer if token provided; else deterministic tiktoken fallback
        hf_token = os.getenv("HUGGING_FACE_HUB_TOKEN") or os.getenv("HF_TOKEN")
        if hf_token:
            try:
                from transformers import AutoTokenizer
                # Use a Mistral instruct tokenizer (version need not match exactly for counting)
                tok = AutoTokenizer.from_pretrained(
                    "mistralai/Mistral-7B-Instruct-v0.2",
                    use_auth_token=hf_token
                )
                return len(tok.encode(input_text))
            except Exception as e:
                logger.warning(f"Failed HF tokenizer for {model}: {e}")
        if tiktoken is not None:
            try:
                enc = tiktoken.get_encoding("cl100k_base")
                return len(enc.encode(input_text))
            except Exception as e:
                logger.warning(f"Failed tiktoken base encoding for {model}: {e}")
        return int(len(input_text) / 4)

    # Handle Llama-family (including many Ollama model labels)
    if model_lower.startswith("llama") or model_lower.startswith("ollama"):
        try:
            from transformers import AutoTokenizer
            if "llama2" in model_lower:
                tokenizer_name = "meta-llama/Llama-2-7b-hf"
            elif "llama3.1" in model_lower:
                tokenizer_name = "meta-llama/Meta-Llama-3.1-8B"
            elif "llama3" in model_lower:
                tokenizer_name = "meta-llama/Meta-Llama-3-8B"
            else:
                tokenizer_name = "meta-llama/Meta-Llama-3-8B"
            tok = AutoTokenizer.from_pretrained(tokenizer_name)
            return len(tok.encode(input_text))
        except Exception as e:
            logger.warning(f"Failed transformers tokenizer for {model}: {e}")
            return int(len(input_text) / 4)

    # Handle other models with tiktoken
    if tiktoken is not None:
        try:
            tokenizer_encoding = tiktoken.encoding_for_model(model)
            return len(tokenizer_encoding.encode(input_text))
        except Exception as e:
            logger.warning(f"Failed to use tiktoken for {model}: {e}")
    return int(len(input_text) / 4)


def build_prompt(
    prompt_template: PromptTemplate, input_batch: pd.DataFrame, **kwargs
) -> BatchPrompt:
    """
    Constructs a BatchPrompt by formatting a prompt template with a batch of responses.

    The function converts the input DataFrame batch into a list of dictionaries (one per row) and passes
    this list to the prompt template's format method under the key 'responses', along with any additional
    keyword arguments. It also extracts the 'response_id' column from the batch,
    and uses these to create the BatchPrompt.

    Args:
        prompt_template (PromptTemplate): An object with a 'template' attribute and a 'format' method that is used
            to generate the prompt string.
        input_batch (pd.DataFrame): A DataFrame containing the batch of responses, which must include a 'response_id'
            column.
        **kwargs: Additional keyword arguments to pass to the prompt template's format method.

    Returns:
        BatchPrompt: An object containing:
            - prompt_string: The formatted prompt string for the batch.
            - response_ids: A list of response IDs (as strings) corresponding to the responses in the batch.
    """
    response_ids = input_batch["response_id"].astype(int).to_list()
    
    # Add response metadata to kwargs for enhanced prompts
    enhanced_kwargs = kwargs.copy()
    enhanced_kwargs.update({
        'responses': input_batch.to_dict(orient="records"),
        'response_ids': response_ids,
        'num_responses': len(response_ids)
    })
    
    prompt = prompt_template.format(**enhanced_kwargs)
    return BatchPrompt(prompt_string=prompt, response_ids=response_ids)
