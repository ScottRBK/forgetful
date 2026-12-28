"""Provider-independent contract for generating embeddings."""

from typing import Protocol


class EmbeddingsAdapter(Protocol):
    """Contract for an Embeddings Adapter.

    Adapters satisfy this structurally; they do not need to inherit from it.
    ``generate_embedding`` embeds stored content unchanged. Some checkpoints are
    trained asymmetrically and expect an instruction prefix on queries only;
    repositories compose that prefix (see
    ``app.utils.embedding_helpers.generate_query_embedding``) unless an adapter
    exposes its own ``generate_query_embedding``.
    """

    async def generate_embedding(self, text: str) -> list[float]:
        """Embed stored content. The text is sent unchanged."""
        ...
