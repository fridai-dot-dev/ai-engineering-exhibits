"""
MCP server (FastMCP, Streamable HTTP) — exposes tools/resources/prompts for
querying and adding to the user's compiled knowledge wiki.

Transport: Streamable HTTP (stateless, JSON responses).
Mount: this module's `mcp.streamable_http_app()` is mounted at "/" in main.py,
making the MCP endpoint available at /mcp (FastMCP's internal route).

Tools (5):      search_wiki, read_note, read_transcript,
                list_related, ingest_video
Resources (3):  wiki://index, wiki://profile, wiki://recent
Prompts (3):    summarize_topic, find_contradictions, weekly_recap
"""

import hashlib
import json
from contextvars import ContextVar
from typing import Any

from google.cloud import pubsub_v1
from mcp.server.fastmcp import Context, FastMCP

from . import auth, gemini, retrieval
from .config import settings
from .rate_limiter import rate_limiter
from .validators import is_uuid, validate_id_or_slug, validate_uuid

mcp = FastMCP("Wiki", stateless_http=True, json_response=True)

_current_auth: ContextVar[tuple[str, str, Any] | None] = ContextVar("_current_auth", default=None)

_RATE_READ = 60  # read tools: requests/min per user
_RATE_WRITE = 5  # ingest_video: requests/min per user


# ── Internal helpers ──────────────────────────────────────────────────────────


async def _resolve_user(ctx: Context) -> tuple[str, str, Any]:
    """Extract and verify auth from ContextVar (set by middleware) or MCP request headers.

    Returns (user_id, tier, db_client).
    """
    current = _current_auth.get()
    if current is not None:
        return current
    # Fallback: read from MCP request headers (for tools called without middleware)
    request = ctx.request_context.request
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        raise ValueError("Authentication required. Provide Authorization: Bearer app_<key>")
    token = auth_header[7:]
    try:
        return auth.resolve_api_key(token)
    except ValueError as exc:
        code = str(exc)
        if code == "invalid_api_key":
            raise ValueError("Invalid or revoked API key") from exc
        raise


def _check_rate_limit(user_id: str, tool: str, limit: int = _RATE_READ) -> None:
    try:
        rate_limiter.check(f"{user_id}:{tool}", limit=limit)
    except ValueError:
        raise ValueError(f"Rate limit exceeded for {tool}: {limit}/min. Try again later.")


# ── Business-logic helpers (public — unit-tested without MCP wire protocol) ───


def search_wiki_for_user(
    db: Any,
    user_id: str,
    query: str,
    top_k: int = 5,
    filter_topics: list[str] | None = None,
) -> list[dict]:
    """Embed query, run hybrid retrieval, optionally filter by topic tags."""
    embedding = gemini.embed_text(query)
    results = retrieval.retrieve_wiki(db, user_id, embedding, query, top_k=top_k)
    if not filter_topics:
        return results

    filtered = []
    for bundle in results:
        doc_rows = (
            db.table("documents")
            .select("metadata")
            .eq("id", bundle["wiki_note_id"])
            .eq("user_id", user_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        tags: list[str] = (doc_rows[0].get("metadata") or {}).get("tags", []) if doc_rows else []
        if any(t in tags for t in filter_topics):
            filtered.append(bundle)
    return filtered


def fetch_wiki_note(db: Any, user_id: str, id_or_slug: str) -> dict:
    """Fetch full wiki note by UUID or slug.

    Raises ValueError("not_found") if missing or belongs to a different user.
    """
    validate_id_or_slug(id_or_slug)

    select_cols = "id, content, metadata, link_count, mutation_count, created_at, updated_at"

    if is_uuid(id_or_slug):
        rows = (
            db.table("documents")
            .select(select_cols)
            .eq("id", id_or_slug)
            .eq("user_id", user_id)
            .eq("type", "wiki")
            .limit(1)
            .execute()
            .data
            or []
        )
    else:
        # Slug lookup: fetch all user wiki docs and filter on metadata->slug
        all_rows = (
            db.table("documents")
            .select(select_cols)
            .eq("user_id", user_id)
            .eq("type", "wiki")
            .execute()
            .data
            or []
        )
        rows = [r for r in all_rows if (r.get("metadata") or {}).get("slug") == id_or_slug]

    if not rows:
        raise ValueError("not_found")

    doc = rows[0]
    meta = doc.get("metadata") or {}

    children = (
        db.table("documents")
        .select("id, type, content")
        .eq("parent_id", doc["id"])
        .eq("user_id", user_id)
        .eq("type", "transcript")
        .limit(5)
        .execute()
        .data
        or []
    )

    edge_rows = (
        db.table("document_edges")
        .select("target_doc_id, edge_type, weight")
        .eq("source_doc_id", doc["id"])
        .eq("user_id", user_id)
        .execute()
        .data
        or []
    )

    links = []
    for edge in edge_rows:
        target_rows = (
            db.table("documents")
            .select("id, metadata")
            .eq("id", edge["target_doc_id"])
            .eq("user_id", user_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        link_title = (target_rows[0].get("metadata") or {}).get("title", "") if target_rows else ""
        links.append(
            {
                "wiki_note_id": edge["target_doc_id"],
                "title": link_title,
                "edge_type": edge["edge_type"],
                "weight": edge.get("weight", 1.0),
            }
        )

    return {
        "id": doc["id"],
        "type": "wiki",
        "title": meta.get("title", ""),
        "slug": meta.get("slug", ""),
        "content": doc["content"],
        "metadata": meta,
        "link_count": doc["link_count"],
        "mutation_count": doc["mutation_count"],
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
        "children": [{"id": c["id"], "type": c["type"], "content": c["content"]} for c in children],
        "links": links,
    }


def fetch_transcript(db: Any, user_id: str, transcript_id: str) -> dict:
    """Fetch a transcript document by UUID.

    Raises ValueError("not_found") if missing or not a transcript owned by user.
    """
    validate_uuid(transcript_id)

    rows = (
        db.table("documents")
        .select("id, content, metadata, created_at")
        .eq("id", transcript_id)
        .eq("user_id", user_id)
        .eq("type", "transcript")
        .limit(1)
        .execute()
        .data
        or []
    )

    if not rows:
        raise ValueError("not_found")

    doc = rows[0]

    # Find associated source via primary_doc_id
    source_rows = (
        db.table("sources")
        .select("id, source_type, url, creator, title, ingested_at")
        .eq("primary_doc_id", doc["id"])
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
        or []
    )

    return {
        "id": doc["id"],
        "content": doc["content"],
        "source": source_rows[0] if source_rows else None,
    }


# ── Tools ─────────────────────────────────────────────────────────────────────


@mcp.tool()
async def search_wiki(
    query: str,
    top_k: int = 5,
    filter_topics: list[str] | None = None,
    ctx: Context = None,  # type: ignore[assignment]
) -> list[dict]:
    """Search the user's synthesised wiki.

    Returns context bundles with supporting evidence and source citations.
    Call this first for any question about the user's saved knowledge.
    Follow up with read_note for full note content or
    list_related for connected concepts.

    Args:
        query: The search query.
        top_k: Number of wiki notes to return (1–10, default 5).
        filter_topics: Optional tag filter — limit to notes tagged with any of these topics.
    """
    user_id, _, db = await _resolve_user(ctx)
    _check_rate_limit(user_id, "search_wiki")
    top_k = max(1, min(top_k, 10))
    return search_wiki_for_user(db, user_id, query, top_k=top_k, filter_topics=filter_topics)


@mcp.tool()
async def read_note(
    id_or_slug: str,
    ctx: Context = None,  # type: ignore[assignment]
) -> dict:
    """Fetch the full content of a single wiki note by ID or slug.

    Call this after a search_wiki hit when you need the complete note
    rather than the search snippet.

    Args:
        id_or_slug: Note UUID (e.g. '123e4567-...') or URL slug
                    (e.g. 'cold-email-outreach-tactics').
    """
    user_id, _, db = await _resolve_user(ctx)
    _check_rate_limit(user_id, "read_note")
    try:
        return fetch_wiki_note(db, user_id, id_or_slug)
    except ValueError as exc:
        if str(exc) == "not_found":
            raise ValueError(f"Note not found: {id_or_slug!r}") from exc
        raise


@mcp.tool()
async def read_transcript(
    id: str,
    ctx: Context = None,  # type: ignore[assignment]
) -> dict:
    """Fetch a source transcript by ID.

    Use this for provenance — to retrieve the full source text behind a
    specific claim in a wiki note. Get the ID from
    supporting_evidence[].transcript_id in a search_wiki result.

    Args:
        id: Transcript document UUID.
    """
    user_id, _, db = await _resolve_user(ctx)
    _check_rate_limit(user_id, "read_transcript")
    try:
        return fetch_transcript(db, user_id, id)
    except ValueError as exc:
        if str(exc) == "not_found":
            raise ValueError(f"Transcript not found: {id!r}") from exc
        raise


def list_related_nodes(
    db: Any,
    user_id: str,
    note_id: str,
    edge_type: str | None = None,
    depth: int = 2,
) -> dict:
    """BFS graph traversal from note_id up to `depth` hops via document_edges.

    Depth is clamped to 3. N × depth DB queries — acceptable at MVP vault sizes.
    Each hop queries document_edges for all outgoing edges from the current frontier,
    then fetches titles for newly discovered nodes.
    """
    validate_uuid(note_id)
    depth = max(1, min(depth, 3))

    visited: set[str] = {note_id}
    frontier: list[str] = [note_id]
    nodes: list[dict] = []

    for hop in range(1, depth + 1):
        next_frontier: list[str] = []
        for current_id in frontier:
            q = (
                db.table("document_edges")
                .select("target_doc_id, edge_type, weight")
                .eq("source_doc_id", current_id)
                .eq("user_id", user_id)
            )
            if edge_type:
                q = q.eq("edge_type", edge_type)
            edges = q.execute().data or []

            for edge in edges:
                target = edge["target_doc_id"]
                if target in visited:
                    continue
                visited.add(target)
                next_frontier.append(target)

                title_rows = (
                    db.table("documents")
                    .select("id, metadata")
                    .eq("id", target)
                    .eq("user_id", user_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                title = (title_rows[0].get("metadata") or {}).get("title", "") if title_rows else ""
                nodes.append(
                    {
                        "id": target,
                        "title": title,
                        "edge_type": edge["edge_type"],
                        "hop_distance": hop,
                        "edge_weight": edge.get("weight", 1.0),
                    }
                )
        frontier = next_frontier

    return {"root_note_id": note_id, "nodes": nodes}


@mcp.tool()
async def list_related(
    note_id: str,
    edge_type: str | None = None,
    depth: int = 2,
    ctx: Context = None,  # type: ignore[assignment]
) -> dict:
    """Graph traversal from a wiki note.

    Returns connected notes with edge types and hop distance. Use this for
    multi-hop reasoning — "what concepts are connected to this one?"

    Tips:
    - edge_type='contradicts' → surface known conflicts before making an assertion
    - edge_type='extends' → find notes that build on the starting note

    Args:
        note_id: UUID of the starting wiki note.
        edge_type: Optional filter — one of: related_to, same_as, extends,
                   contradicts, parent_child. Omit for all edge types.
        depth: Hop depth (1–3, default 2).
    """
    user_id, _, db = await _resolve_user(ctx)
    _check_rate_limit(user_id, "list_related")
    return list_related_nodes(db, user_id, note_id, edge_type=edge_type, depth=depth)


def _classify_source(url: str) -> str:
    """Classify a source URL into a coarse content-type bucket used for ingestion routing."""
    if any(domain in url for domain in ("youtube.com", "youtu.be", "vimeo.com")):
        return "native"
    return "scraped"


def ingest_video_for_user(
    db: Any,
    publisher: Any,
    user_id: str,
    url: str,
    note: str | None,
    tags: list[str] | None,
    project: str | None,
    tier: str = "standard",
) -> dict:
    """Dedup-check → source upsert → Pub/Sub enqueue.

    Returns {"ingestion_id": str | None, "status": "queued" | "complete"}.
    Raises ValueError("tier_required") if tier == "free".
    """
    if tier == "free":
        raise ValueError("tier_required")

    url_hash = hashlib.sha256(url.encode()).hexdigest()

    existing_sources = (
        db.table("sources")
        .select("id")
        .eq("user_id", user_id)
        .eq("url_hash", url_hash)
        .limit(1)
        .execute()
        .data
        or []
    )

    completed_rows = (
        db.table("ingestions")
        .select("id")
        .eq("user_id", user_id)
        .eq("url_hash", url_hash)
        .eq("status", "complete")
        .limit(1)
        .execute()
        .data
        or []
    )
    completed = bool(completed_rows)

    if existing_sources and completed:
        return {
            "ingestion_id": None,
            "source_id": existing_sources[0]["id"],
            "status": "complete",
            "message": "This URL has already been ingested into your wiki.",
        }

    import uuid as _uuid

    if existing_sources:
        source_id = existing_sources[0]["id"]
    else:
        source_row = (
            db.table("sources")
            .insert(
                {
                    "user_id": user_id,
                    "url": url,
                    "url_hash": url_hash,
                    "source_type": _classify_source(url),
                    "user_note": note,
                    "initial_tags": tags or [],
                }
            )
            .execute()
            .data
        )
        source_id = source_row[0]["id"] if source_row else str(_uuid.uuid4())

    ingestion_id = str(_uuid.uuid4())
    topic = pubsub_v1.PublisherClient.topic_path(  # type: ignore[attr-defined]
        settings.gcp_project_id, settings.pubsub_topic_id
    )
    payload = json.dumps(
        {
            "source_id": source_id,
            "user_id": user_id,
            "url": url,
            "note": note,
            "tags": tags or [],
            "project": project,
            "ingestion_id": ingestion_id,
        }
    ).encode()
    publisher.publish(topic, payload).result()

    return {
        "ingestion_id": ingestion_id,
        "status": "queued",
        "message": "Ingestion queued. Your wiki will be updated shortly.",
    }


@mcp.tool(annotations={"readOnlyHint": False})
async def ingest_video(
    url: str,
    note: str | None = None,
    tags: list[str] | None = None,
    project: str | None = None,
    ctx: Context = None,  # type: ignore[assignment]
) -> dict:
    """Submit a content URL for ingestion into the user's wiki.

    THIS IS A WRITE OPERATION — a new note may be created or an existing
    note updated. Compliant MCP clients (Claude Desktop) will ask for
    confirmation before executing this tool.

    Paid tiers only.

    Args:
        url: Source URL to ingest.
        note: Optional annotation to attach to this ingestion.
        tags: Optional user-supplied tags.
        project: Optional project name to route this ingestion.
    """
    user_id, tier, db = await _resolve_user(ctx)
    _check_rate_limit(user_id, "ingest_video", limit=_RATE_WRITE)

    if not url or not url.startswith(("http://", "https://")) or len(url) > 2000:
        raise ValueError("Invalid URL. Must be a valid http/https URL under 2000 characters.")

    from .clients import get_publisher

    publisher = get_publisher()

    try:
        return ingest_video_for_user(db, publisher, user_id, url, note, tags, project, tier=tier)
    except ValueError as exc:
        if str(exc) == "tier_required":
            raise ValueError(
                "Ingestion via MCP requires a paid plan. Visit the product website to upgrade."
            ) from exc
        raise


# ── Resource helpers (public — unit-tested independently) ─────────────────────


def build_wiki_index(db: Any, user_id: str) -> str:
    """Return plain-text index of up to 50 most-recently-updated wiki notes."""
    rows = (
        db.table("documents")
        .select("id, metadata, updated_at")
        .eq("user_id", user_id)
        .eq("type", "wiki")
        .order("updated_at", desc=True)
        .limit(50)
        .execute()
        .data
        or []
    )

    if not rows:
        return "# Your Wiki Index\n\nYour wiki is empty. Save some content to get started!"

    lines = ["# Your Wiki Index", ""]
    for row in rows:
        meta = row.get("metadata") or {}
        title = meta.get("title") or "(Untitled)"
        one_liner = meta.get("one_liner") or ""
        entry = f"- **{title}**"
        if one_liner:
            entry += f" — {one_liner}"
        lines.append(entry)

    return "\n".join(lines)


def build_wiki_profile(db: Any, user_id: str) -> str:
    """Return plain-text user profile from user_contexts."""
    rows = (
        db.table("user_contexts")
        .select("about_me, focus_areas, location")
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
        or []
    )

    if not rows:
        return "# Your Profile\n\nNo profile set up yet. Complete onboarding to get started."

    ctx = rows[0]
    about_me = ctx.get("about_me") or "(not set)"
    focus_areas = ctx.get("focus_areas") or []
    location = ctx.get("location") or "(not set)"

    focus_str = ", ".join(focus_areas) if focus_areas else "(not set)"
    return (
        "# Your Profile\n\n"
        f"**About:** {about_me}\n"
        f"**Focus areas:** {focus_str}\n"
        f"**Location:** {location}"
    )


def build_wiki_recent(db: Any, user_id: str) -> str:
    """Return plain-text list of the 10 most-recently-updated wiki notes with summaries."""
    rows = (
        db.table("documents")
        .select("id, content, metadata, updated_at")
        .eq("user_id", user_id)
        .eq("type", "wiki")
        .order("updated_at", desc=True)
        .limit(10)
        .execute()
        .data
        or []
    )

    if not rows:
        return "# Recently Updated Notes\n\nNo notes yet."

    lines = ["# Recently Updated Notes", ""]
    for row in rows:
        meta = row.get("metadata") or {}
        title = meta.get("title") or "(Untitled)"
        # Use first 400 chars of content as summary
        content = row.get("content", "")
        snippet = content[:400].rstrip()
        if len(content) > 400:
            snippet += "…"
        lines.append(f"## {title}")
        if snippet:
            lines.append(snippet)
        lines.append("")

    return "\n".join(lines)


# ── Resources ──────────────────────────────────────────────────────────────────


@mcp.resource("wiki://index")
async def resource_wiki_index() -> str:
    """Note titles and one-liners from the user's wiki.

    The always-on vault map — gives the LLM ambient knowledge of what exists
    before any search. Updated at session start; not live during a session.
    """
    current = _current_auth.get()
    if not current:
        return (
            "# Your Wiki Index\n\n"
            "Authentication required: provide Authorization: Bearer app_<key>"
        )
    user_id, _, db = current
    return build_wiki_index(db, user_id)


@mcp.resource("wiki://profile")
async def resource_wiki_profile() -> str:
    """User profile and focus areas.

    Gives the LLM context about who the user is and what they care about —
    essential for generating personalised answers.
    """
    current = _current_auth.get()
    if not current:
        return (
            "# Your Profile\n\n"
            "Authentication required: provide Authorization: Bearer app_<key>"
        )
    user_id, _, db = current
    return build_wiki_profile(db, user_id)


@mcp.resource("wiki://recent")
async def resource_wiki_recent() -> str:
    """The 10 most recently updated wiki notes with summaries.

    Good for daily-context priming: "what was I working on lately?"
    """
    current = _current_auth.get()
    if not current:
        return (
            "# Recently Updated Notes\n\n"
            "Authentication required: provide Authorization: Bearer app_<key>"
        )
    user_id, _, db = current
    return build_wiki_recent(db, user_id)


# ── Prompt helpers (public — unit-tested independently) ───────────────────────


def build_summarize_prompt(db: Any, user_id: str, topic: str) -> str:
    """Build the summarize_topic prompt by retrieving top-10 notes for the topic."""
    results = search_wiki_for_user(db, user_id, topic, top_k=10)

    if not results:
        return (
            f"The user's wiki has no notes on '{topic}' yet.\n\n"
            "Let them know they haven't saved any content on this topic."
        )

    notes_text = "\n\n".join(f"**{r['title']}**\n{r['summary']}" for r in results)
    return (
        f"Using ONLY the following notes from the user's wiki about '{topic}', "
        "generate a synthesis of what they know. "
        "Be concrete — cite specific tactics, tools, or frameworks mentioned. "
        "Do not invent information not present in the notes.\n\n"
        f"Notes:\n\n{notes_text}"
    )


def build_contradictions_prompt(db: Any, user_id: str) -> str:
    """Build the find_contradictions prompt from pending contradiction_reviews."""
    rows = (
        db.table("contradiction_reviews")
        .select("id, new_content_summary, existing_content_excerpt")
        .eq("user_id", user_id)
        .eq("status", "pending")
        .execute()
        .data
        or []
    )

    if not rows:
        return (
            "The user has no pending contradiction reviews in their wiki. "
            "Tell them their knowledge base is internally consistent "
            "(or no conflicts have been detected yet)."
        )

    conflicts_text = "\n\n".join(
        f"Conflict {i + 1}:\n"
        f"  New claim: {r.get('new_content_summary', '(unknown)')}\n"
        f"  Existing:  {r.get('existing_content_excerpt', '(unknown)')}"
        for i, r in enumerate(rows)
    )
    return (
        "The user's wiki has detected the following knowledge conflicts. "
        "Present each conflict side-by-side clearly. "
        "Do NOT resolve them — resolution requires an admin action on the web app.\n\n"
        f"{conflicts_text}"
    )


def build_weekly_recap_prompt(db: Any, user_id: str, days: int = 7) -> str:
    """Build the weekly_recap prompt from notes updated in the last N days."""
    from datetime import datetime, timedelta, timezone

    days = max(1, min(days, 90))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    all_docs = (
        db.table("documents")
        .select("id, content, metadata, updated_at")
        .eq("user_id", user_id)
        .eq("type", "wiki")
        .execute()
        .data
        or []
    )
    recent = [d for d in all_docs if (d.get("updated_at") or "") >= cutoff]

    if not recent:
        return (
            f"The user's wiki has no notes updated in the past {days} days. "
            "Let them know their library hasn't changed recently."
        )

    notes_text = "\n\n".join(
        f"**{(d.get('metadata') or {}).get('title', '(Untitled)')}**\n"
        f"{d.get('content', '')[:300]}"
        for d in recent[:20]
    )
    return (
        f"Generate a narrative summary of what the user has been learning "
        f"over the past {days} days based on these updated wiki notes from their library. "
        "Group related topics. Keep it conversational and concrete.\n\n"
        f"Updated notes:\n\n{notes_text}"
    )


# ── Prompts ───────────────────────────────────────────────────────────────────


@mcp.prompt()
async def summarize_topic(
    topic: str,
    ctx: Context = None,  # type: ignore[assignment]
) -> str:
    """Retrieve all notes on a topic and generate a synthesis of what the user knows.

    Args:
        topic: The topic to summarise.
    """
    user_id, _, db = await _resolve_user(ctx)
    return build_summarize_prompt(db, user_id, topic)


@mcp.prompt()
async def find_contradictions(
    ctx: Context = None,  # type: ignore[assignment]
) -> str:
    """Surface the user's current contradiction review queue.

    Shows notes where the system detected conflicting information from
    different saved sources. Does not resolve contradictions — resolution
    requires an admin action on the web app.
    """
    user_id, _, db = await _resolve_user(ctx)
    return build_contradictions_prompt(db, user_id)


@mcp.prompt()
async def weekly_recap(
    days: int = 7,
    ctx: Context = None,  # type: ignore[assignment]
) -> str:
    """Generate a summary of what the user has been learning over a recent period.

    Args:
        days: Number of days to look back (default 7, max 90).
    """
    user_id, _, db = await _resolve_user(ctx)
    return build_weekly_recap_prompt(db, user_id, days=days)
