"""Embed chunks with the profile's embedding model and store the vectors."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from readit.db.models import Chunk, ChunkEmbedding, EmbeddingModel
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, Task

MAX_CHARS = 8000  # keep every input well under provider limits
HNSW_MAX_DIM = 2000  # pgvector HNSW limit for `vector`


async def embedding_model_row(
    session: AsyncSession, provider: str, model: str, dim: int
) -> EmbeddingModel:
    row = (
        await session.execute(
            select(EmbeddingModel).where(
                EmbeddingModel.provider == provider, EmbeddingModel.model == model
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = EmbeddingModel(provider=provider, model=model, dim=dim)
        session.add(row)
        await session.flush()
        await ensure_vector_index(session, row)
    return row


async def ensure_vector_index(session: AsyncSession, row: EmbeddingModel) -> None:
    """Partial HNSW index per model, so models with different dimensions can coexist."""
    if session.get_bind().dialect.name != "postgresql" or row.dim > HNSW_MAX_DIM:
        return  # small libraries work fine with an exact scan
    await session.execute(
        text(
            f"CREATE INDEX IF NOT EXISTS ix_chunk_embedding_m{int(row.id)} ON chunk_embedding "
            f"USING hnsw ((embedding::vector({int(row.dim)})) vector_cosine_ops) "
            f"WHERE model_id = {int(row.id)}"
        )
    )


async def embed_chunks(
    session: AsyncSession,
    router: LLMRouter,
    chunks: list[Chunk],
    ctx: CallContext,
    batch_size: int = 32,
    on_progress: object = None,
) -> EmbeddingModel | None:
    if not chunks:
        return None
    choice = await router.resolve(Task.EMBED, ctx)
    model_row: EmbeddingModel | None = None
    for start in range(0, len(chunks), batch_size):
        batch = chunks[start : start + batch_size]
        vectors = await router.embed([c.text[:MAX_CHARS] for c in batch], ctx)
        if model_row is None:
            model_row = await embedding_model_row(
                session, choice.provider, choice.model, len(vectors[0])
            )
        for chunk, vector in zip(batch, vectors, strict=True):
            session.add(ChunkEmbedding(chunk_id=chunk.id, model_id=model_row.id, embedding=vector))
        await session.flush()
        if callable(on_progress):
            await on_progress(min(start + batch_size, len(chunks)), len(chunks))
    return model_row
