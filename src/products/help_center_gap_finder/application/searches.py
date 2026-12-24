"""Finding the articles closest to a question. The question needs an embedding, so this is a job too."""

from __future__ import annotations

import asyncio
from uuid import UUID

from foundation.domain.errors import Conflict, InvalidInput, NotFound
from products.help_center_gap_finder.domain.gaps import SIMILAR
from products.help_center_gap_finder.domain.searching import search_articles

from .meaning import Meaning, MeaningUnavailable
from .ports import GapUnits, Search, Status

SEARCH_JOB = "gap_finder.search"
CANDIDATES = 20
KEPT = 20  # searches per analysis
NOT_INDEXED = "Searched by keywords only. These articles were not indexed for meaning."
NO_MATCH = "No article clearly matches. These are the closest."
FAILED = "Searched by keywords only, because search by meaning failed."


class Searches:
    def __init__(self, units: GapUnits, meaning: Meaning):
        self._units, self._meaning = units, meaning

    async def start(self, org_id: UUID, analysis_id: UUID, query: str) -> Search:
        query = query.strip()
        if len(query) < 2:
            raise InvalidInput("Write at least two characters.")
        async with self._units(org_id) as unit:
            analysis = await unit.store.analysis(analysis_id)
            if analysis is None:
                raise NotFound("There is no such analysis.")
            if analysis.status is not Status.READY:
                raise Conflict("This analysis is not ready yet.")
            search_id = await unit.store.add_search(analysis_id, query, KEPT)
            await unit.jobs.add(SEARCH_JOB, {"search_id": str(search_id)}, org_id)
        return await self.get(org_id, search_id)

    async def get(self, org_id: UUID, search_id: UUID) -> Search:
        async with self._units(org_id) as unit:
            search = await unit.store.search(search_id)
        if search is None:
            raise NotFound("There is no such search.")
        return search

    async def run(self, org_id: UUID, search_id: UUID) -> None:
        async with self._units(org_id) as unit:
            search = await unit.store.search(search_id)
            if search is None or search.status is not Status.WORKING:
                return
            articles = await unit.store.articles(search.analysis_id)
        meaning: dict[str, float] = {}
        try:
            meaning = await self._meaning.nearest(org_id, search.analysis_id, search.query, CANDIDATES)
            notice = None if meaning else NOT_INDEXED
        except MeaningUnavailable:
            notice = FAILED
        hits = await asyncio.to_thread(search_articles, search.query, articles, meaning)
        if notice is None and not any(h.matched_terms or (h.similarity or 0) >= SIMILAR for h in hits):
            notice = NO_MATCH
        async with self._units(org_id) as unit:
            await unit.store.finish_search(search_id, Status.READY, hits, notice)

    async def give_up(self, org_id: UUID, search_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.finish_search(search_id, Status.FAILED, [], "The app failed while searching. Try again.")
