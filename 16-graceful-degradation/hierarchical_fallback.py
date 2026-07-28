"""Progressive semantic fallback for LLM theme mapping.

Extracted from the analysis pipeline of a consultation/feedback-analysis
platform (private repo; this module is my authorship).

The problem this solves: when an LLM is asked to assign a free-text response
to one of N specific themes, some responses will not fit any of them. The
naive options are both bad -- fail the row (losing a real submission from the
analysis), or let the model pick the closest theme anyway (fabricating a
finding that a human reviewer will later have to catch).

This module takes a third option: degrade the *specificity of the answer*
rather than the availability of the service. A response that will not map to
a narrow leaf theme is offered progressively broader parent themes, and is
only ever recorded as unmapped if no level of the hierarchy fits. It never
invents a mapping to avoid an empty cell.

Ladder, in order:
  1. map to leaf themes (most specific)
  2. re-map the unmapped set with a more lenient prompt
  3. climb the parent hierarchy P1 -> P2 -> P3..., stopping as soon as
     a level takes the response
  4. preserve OTHER -- refuse to force a mapping

Prompt bodies and the theme-clustering agent are redacted (client IP);
the degradation strategy is the exhibit. `_standard_theme_mapping` and
`_retry_theme_mapping` are reduced to their signatures for the same reason:
both are ordinary batched LLM calls, differing only in prompt template.
"""

import logging
from pathlib import Path
from typing import Any

import pandas as pd
from langchain_core.prompts import PromptTemplate
from langchain_core.runnables import RunnableWithFallbacks

# Original import pulled a project-internal logging module; replaced with a
# plain stdlib logger so this file is readable standalone.
logger = logging.getLogger(__name__)


async def _standard_theme_mapping(
    responses_df: pd.DataFrame,
    llm: RunnableWithFallbacks,
    question: str,
    themes_df: pd.DataFrame,
    batch_size: int,
    prompt_template: str | Path | PromptTemplate,
    system_prompt: str,
    concurrency: int,
    per_topic_stance: bool = True,
    theme_contexts: dict | None = None,
    progress_callback: callable = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Batched LLM call mapping responses onto a given theme set.

    Returns (mapping, unprocessable). Rows the model could not label at all
    land in `unprocessable`; rows it labelled but could not place land in
    `mapping` with 'OTHER' among their labels. The distinction matters: the
    first is a pipeline failure, the second is a legitimate answer.

    Body redacted -- see exhibit 01 for the batching/retry machinery this
    sits on.
    """
    raise NotImplementedError("redacted: see 01-llm-batch-reliability")


async def _retry_theme_mapping(
    responses_df: pd.DataFrame,
    llm: RunnableWithFallbacks,
    question: str,
    refined_themes_df: pd.DataFrame,
    batch_size: int,
    system_prompt: str,
    concurrency: int,
    per_topic_stance: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Second pass over the unmapped set using a more lenient prompt template.

    Same themes, same model. The only change is a prompt that permits a
    looser match, on the theory that a first-pass OTHER is often the model
    being conservative rather than the response being genuinely off-topic.

    Body redacted (prompt is client IP).
    """
    raise NotImplementedError("redacted: prompt body is client IP")


async def _hierarchical_theme_mapping(
    responses_df: pd.DataFrame,
    llm: RunnableWithFallbacks,
    question: str,
    refined_themes_df: pd.DataFrame,
    clustering_agent: Any,
    batch_size: int,
    prompt_template: str | Path | PromptTemplate,
    system_prompt: str,
    concurrency: int,
    per_topic_stance: bool = True,
    theme_contexts: dict | None = None,
    progress_callback: callable = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hierarchical theme mapping with progressive fallback through parent levels."""

    logger.info("Starting progressive hierarchical theme mapping process")

    # Get theme hierarchy levels
    leaf_themes_df = clustering_agent.get_leaf_themes()
    parent_themes_df = clustering_agent.get_parent_themes()

    logger.info(f"Processing {len(responses_df)} responses")
    logger.info(f"Mapping hierarchy: {len(leaf_themes_df)} leaf themes, {len(parent_themes_df)} parent themes")

    # Log theme counts by level for debugging
    if not parent_themes_df.empty:
        parent_levels = _group_themes_by_level(parent_themes_df)
        for level in sorted(parent_levels.keys()):
            logger.info(f"  P{level} level: {len(parent_levels[level])} themes")

    # Step 1: Try mapping to leaf themes first
    logger.info("Step 1: Attempting mapping to leaf themes")
    leaf_mapping, leaf_unprocessable = await _standard_theme_mapping(
        responses_df, llm, question, leaf_themes_df,
        batch_size, prompt_template, system_prompt, concurrency, per_topic_stance,
        theme_contexts=theme_contexts, progress_callback=progress_callback,
    )

    # Identify responses that were mapped to OTHER
    other_responses = leaf_mapping[leaf_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]
    successfully_mapped = leaf_mapping[~leaf_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]

    logger.info(f"Leaf mapping results: {len(successfully_mapped)} successfully mapped, {len(other_responses)} need fallback")

    if len(other_responses) == 0:
        logger.info("All responses successfully mapped to leaf themes")
        return leaf_mapping, leaf_unprocessable

    # RETRY STEP: Give OTHER responses another chance to map to leaf themes
    logger.info(f"Retrying leaf mapping for {len(other_responses)} OTHER responses")
    fallback_response_ids = other_responses['response_id'].tolist()
    fallback_responses_df = responses_df[responses_df['response_id'].isin(fallback_response_ids)]

    # Retry leaf mapping with a more lenient approach
    retry_leaf_mapping, retry_leaf_unprocessable = await _retry_theme_mapping(
        fallback_responses_df, llm, question, leaf_themes_df,
        batch_size, system_prompt, concurrency, per_topic_stance
    )

    # Identify responses that were successfully mapped in retry
    retry_successfully_mapped = retry_leaf_mapping[~retry_leaf_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]
    retry_still_other = retry_leaf_mapping[retry_leaf_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]

    logger.info(f"Leaf retry results: {len(retry_successfully_mapped)} successfully remapped, {len(retry_still_other)} still need fallback")

    # Combine successful mappings from both attempts
    final_successfully_mapped = pd.concat([successfully_mapped, retry_successfully_mapped], ignore_index=True)
    all_unprocessable = pd.concat([leaf_unprocessable, retry_leaf_unprocessable], ignore_index=True)

    # Update remaining unmapped responses for hierarchical fallback
    remaining_unmapped = retry_still_other

    if len(remaining_unmapped) == 0:
        logger.info("All responses successfully mapped to leaf themes after retry")
        return final_successfully_mapped, all_unprocessable

    # Progressive fallback through parent levels
    final_mapping = final_successfully_mapped.copy()

    # Group parent themes by level (P1, P2, P3, etc.)
    parent_levels = _group_themes_by_level(parent_themes_df)

    logger.info(f"Found parent theme levels: {list(parent_levels.keys())}")

    # Try each parent level progressively
    for level in sorted(parent_levels.keys()):
        if len(remaining_unmapped) == 0:
            break

        level_themes_df = parent_levels[level]
        logger.info(f"Step {level+2}: Attempting mapping to P{level} parent themes ({len(level_themes_df)} themes)")

        # Get response IDs that still need fallback
        remaining_response_ids = remaining_unmapped['response_id'].tolist()
        remaining_responses_df = responses_df[responses_df['response_id'].isin(remaining_response_ids)]

        # Try mapping to this level
        level_mapping, level_unprocessable = await _standard_theme_mapping(
            remaining_responses_df, llm, question, level_themes_df,
            batch_size, prompt_template, system_prompt, concurrency, per_topic_stance,
            theme_contexts=theme_contexts, progress_callback=progress_callback,
        )

        # Identify responses that were mapped to OTHER at this level
        level_other_responses = level_mapping[level_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]
        level_successfully_mapped = level_mapping[~level_mapping['labels'].apply(lambda x: 'OTHER' in x if isinstance(x, list) else False)]

        logger.info(f"P{level} mapping results: {len(level_successfully_mapped)} successfully mapped, {len(level_other_responses)} still need fallback")

        # Add successful mappings to final result
        final_mapping = pd.concat([final_mapping, level_successfully_mapped], ignore_index=True)

        # Update remaining unmapped responses for next iteration
        remaining_unmapped = level_other_responses

        # Combine unprocessable responses
        all_unprocessable = pd.concat([all_unprocessable, level_unprocessable], ignore_index=True)

    # Preserve OTHER when no parent can be resolved to a concrete leaf. A
    # synthetic sentiment category is not a valid final theme ID.
    if len(remaining_unmapped) > 0:
        final_mapping = pd.concat(
            [final_mapping, remaining_unmapped],
            ignore_index=True,
        )
        logger.info(
            f"Retained {len(remaining_unmapped)} responses as OTHER after "
            "hierarchical fallback"
        )

    final_mapping = _resolve_hierarchical_mappings_to_leaves(
        final_mapping,
        responses_df,
        leaf_themes_df,
        parent_themes_df,
    )
    logger.info(f"Progressive hierarchical mapping complete: {len(final_mapping)} total mappings")

    return final_mapping, all_unprocessable


def _group_themes_by_level(parent_themes_df: pd.DataFrame) -> dict[int, pd.DataFrame]:
    """Group parent themes by their hierarchy level based on naming convention.

    Theme IDs encode their level: P1A -> level 1, P2B -> level 2. Anything
    unparseable defaults to level 1 rather than raising, so a malformed theme
    ID degrades to "try it early" instead of dropping that theme out of the
    fallback ladder entirely.

    Args:
        parent_themes_df: DataFrame containing parent themes

    Returns:
        dict[int, pd.DataFrame]: Mapping of level number to themes at that level
    """
    levels = {}

    for _, row in parent_themes_df.iterrows():
        theme_id = row['topic_id']

        # Extract level from theme ID (P1A -> level 1, P2B -> level 2, etc.)
        if theme_id.startswith('P') and len(theme_id) > 1:
            try:
                level_str = theme_id[1:]
                # Find where the numeric part ends and alphabetic part begins
                level_num = 1  # Default to level 1
                for i, char in enumerate(level_str):
                    if not char.isdigit():
                        if i > 0:  # If we found digits before non-digit
                            level_num = int(level_str[:i])
                        break

                if level_num not in levels:
                    levels[level_num] = []
                levels[level_num].append(row)

            except (ValueError, IndexError):
                # If we can't parse the level, default to level 1
                if 1 not in levels:
                    levels[1] = []
                levels[1].append(row)
        else:
            # If theme ID doesn't match expected pattern, default to level 1
            if 1 not in levels:
                levels[1] = []
            levels[1].append(row)

    # Convert lists to DataFrames
    level_dfs = {}
    for level, theme_rows in levels.items():
        level_dfs[level] = pd.DataFrame(theme_rows)

    return level_dfs


def _resolve_hierarchical_mappings_to_leaves(
    final_mapping: pd.DataFrame,
    responses_df: pd.DataFrame,
    leaf_themes_df: pd.DataFrame,
    parent_themes_df: pd.DataFrame,
) -> pd.DataFrame:
    """Resolve parent-level mappings down to concrete leaf theme IDs where possible.

    A response mapped at P2 is reported against a real theme in the tree, not
    against the synthetic bucket it happened to land in. Where a parent cannot
    be resolved to a single defensible leaf, the parent-level mapping stands
    and is reported at that granularity.

    Body redacted (resolution rules are tied to the client's theme schema).
    """
    raise NotImplementedError("redacted: resolution rules are client-specific")
