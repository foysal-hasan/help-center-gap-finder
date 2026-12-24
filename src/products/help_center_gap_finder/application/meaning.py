"""Comparison by meaning. When embeddings cannot be computed, callers continue with keywords."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import batched
from uuid import UUID

import structlog

from foundation.application.ports import Embedder

from .ports import GapUnits

log = structlog.get_logger()
BATCH = 32  # Small, so other customers' texts get their turn between batches.
MAX_ARTICLE, MAX_QUERY = 6000, 4000


class MeaningUnavailable(Exception):
    pass


class Meaning:
    def __init__(self, units: GapUnits, embedder: Embedder):
        self._units, self._embedder = units, embedder

    async def index(self, org_id: UUID, analysis_id: UUID) -> None:
        """Saves each batch, so a repeated job continues where the last one stopped."""
        while True:
            async with self._units(org_id) as unit:
                waiting = await unit.store.articles_without_embedding(analysis_id, BATCH)
            if not waiting:
                return
            vectors = await self._embed([a.text[:MAX_ARTICLE] for a in waiting])
            async with self._units(org_id) as unit:
                await unit.store.save_embeddings(analysis_id, [a.id for a in waiting], vectors)

    async def nearest_each(self, org_id: UUID, analysis_id: UUID, texts: Sequence[str]) -> list[tuple[str, float]]:
        found: list[tuple[str, float]] = []
        for batch in batched(texts, BATCH, strict=False):
            vectors = await self._embed([text[:MAX_QUERY] for text in batch])
            async with self._units(org_id) as unit:
                found += await unit.store.nearest_each(analysis_id, vectors)
        return found

    async def nearest(self, org_id: UUID, analysis_id: UUID, text: str, limit: int) -> dict[str, float]:
        [vector] = await self._embed([text[:MAX_QUERY]])
        async with self._units(org_id) as unit:
            return await unit.store.nearest(analysis_id, vector, limit)

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        try:
            return await self._embedder.embed(texts)
        except Exception as e:
            log.exception("embedding_failed")
            raise MeaningUnavailable from e

