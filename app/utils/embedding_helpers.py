"""Text preparation shared by embedding workflows and repositories"""

import logging

from app.config.settings import settings
from app.models.memory_models import Memory, MemoryCreate

logger = logging.getLogger(__name__)

QUERY_PLACEHOLDER = "{query}"


def build_query_embedding_text(query: str) -> str:
    """Compose the text sent to the embedder for a search query.

    An empty ``EMBEDDING_QUERY_INSTRUCTION`` returns the query unchanged, which
    preserves the behaviour of checkpoints that were not trained with an
    instruction prefix. A non-empty template must contain ``{query}``; the
    placeholder is replaced literally so braces in the query cannot raise or
    inject through ``str.format``.
    """
    template = settings.EMBEDDING_QUERY_INSTRUCTION
    if not template:
        return query

    if QUERY_PLACEHOLDER not in template:
        raise ValueError(
            "EMBEDDING_QUERY_INSTRUCTION must contain the {query} placeholder",
        )

    return template.replace(QUERY_PLACEHOLDER, query)


async def generate_query_embedding(adapter, text: str) -> list[float]:
    """Embed a search query through an adapter that may only expose ``generate_embedding``.

    Configuration owns the composition: when the adapter provides its own
    ``generate_query_embedding`` it is used as-is, otherwise the configured
    instruction is applied here and the composed text goes to
    ``generate_embedding``. Keeping the decision in this call path means an adapter
    satisfying the Protocol structurally still enforces
    ``EMBEDDING_QUERY_INSTRUCTION``, and the Protocol module stays contract-only.
    """
    own = getattr(adapter, "generate_query_embedding", None)
    if own is not None:
        return await own(text=text)
    return await adapter.generate_embedding(text=build_query_embedding_text(text))


def build_embedding_text(memory_data: MemoryCreate) -> str:
    """Build combined text for embedding generation

    Combines title, content, context, keywords and tags into a single
    text string optimized for semantic search.

    Args:
        memory_data: Memory creation

    Returns:
        Combined text string for embedding
    """
    parts = []

    if memory_data.title:
        parts.append(memory_data.title)

    if memory_data.content:
        parts.append(memory_data.content)

    if memory_data.context:
        parts.append(memory_data.context)

    if memory_data.keywords:
        parts.append(" ".join(memory_data.keywords))

    if memory_data.tags:
        parts.append(" ".join(memory_data.tags))

    combined = " ".join(parts)
    logger.debug(f"Built embedding text: {len(combined)} characters")

    return combined


def build_memory_text(memory: Memory) -> str:
    memory_parts = []

    memory_parts.append(f"Title: {memory.title or ''}")
    memory_parts.append(f"Content: {memory.content or ''}")

    if memory.context:
        memory_parts.append(f"Context: {memory.context}")

    if memory.keywords:
        keywords = ", ".join(memory.keywords)
        memory_parts.append(f"Keywords: {keywords}")

    if memory.tags:
        tags = ", ".join(memory.tags)
        memory_parts.append(f"Tags: {tags}")

    memory_text = "\n".join(memory_parts)

    return memory_text

def build_skill_embedding_text(skill_data) -> str:
    """Build text for skill embedding generation.

    Per design decision, only the description field is embedded
    as it serves as the semantic key for skill discovery.
    """
    return skill_data.description


def build_contextual_query(query: str, context: str) -> str:
    return f"query: {query}, context: {context}"

