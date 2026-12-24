"""Adding ticket and article sets, and the background job that finds their gaps."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from foundation.domain.errors import InvalidInput, LimitReached, NotFound
from foundation.domain.plans import PLANS
from products.help_center_gap_finder.domain.gaps import Topic, by_gap, find_topics
from products.help_center_gap_finder.domain.intake import check_docs, read_csv
from products.help_center_gap_finder.domain.text import Doc

from .meaning import Meaning, MeaningUnavailable
from .ports import Analysis, AnalysisInfo, GapUnits, PlacedTicket, Status

ANALYSE_JOB = "gap_finder.analyse"
MAX_NAME = 100
KEYWORDS_ONLY = "Compared by keywords only, because comparison by meaning failed. Add the files again to retry."
GAVE_UP = "The app failed while comparing these files. Delete this analysis and add the files again."


class Analyses:
    def __init__(self, units: GapUnits, meaning: Meaning):
        self._units, self._meaning = units, meaning

    async def add(
        self, org_id: UUID, actor: str, name: str, tickets: Sequence[Doc], articles: Sequence[Doc]
    ) -> Analysis:
        tickets, articles = check_docs(tickets, "tickets"), check_docs(articles, "articles")
        name = name.strip() or "Untitled"
        if len(name) > MAX_NAME or "\x00" in name:
            raise InvalidInput(f"Use a name of at most {MAX_NAME} characters.")
        async with self._units(org_id) as unit:
            await unit.store.lock_storage()
            limit = PLANS[await unit.store.plan()].storage_items
            if await unit.store.stored_items() + len(tickets) + len(articles) > limit:
                raise LimitReached(f"Your plan stores {limit:,} tickets and articles. Delete an analysis or upgrade.")
            analysis_id = await unit.store.add_analysis(name, actor, tickets, articles)
            await unit.jobs.add(ANALYSE_JOB, {"analysis_id": str(analysis_id)}, org_id)
        return await self.get(org_id, analysis_id)

    async def add_csv(self, org_id: UUID, actor: str, name: str, tickets: bytes, articles: bytes) -> Analysis:
        parsed = await asyncio.to_thread(lambda: (read_csv(tickets, "tickets"), read_csv(articles, "articles")))
        return await self.add(org_id, actor, name, *parsed)

    async def list(self, org_id: UUID, before: UUID | None, limit: int) -> list[AnalysisInfo]:
        async with self._units(org_id) as unit:
            return await unit.store.analyses(before, limit)

    async def get(self, org_id: UUID, analysis_id: UUID) -> Analysis:
        async with self._units(org_id) as unit:
            analysis = await unit.store.analysis(analysis_id)
        if analysis is None:
            raise NotFound("There is no such analysis.")
        return analysis

    async def unclustered(self, org_id: UUID, analysis_id: UUID, after: int, limit: int) -> Sequence[PlacedTicket]:
        await self.get(org_id, analysis_id)
        async with self._units(org_id) as unit:
            return await unit.store.unclustered(analysis_id, after, limit)

    async def delete(self, org_id: UUID, analysis_id: UUID) -> None:
        async with self._units(org_id) as unit:
            if not await unit.store.delete_analysis(analysis_id):
                raise NotFound("There is no such analysis.")

    async def analyse(self, org_id: UUID, analysis_id: UUID) -> None:
        async with self._units(org_id) as unit:
            analysis = await unit.store.analysis(analysis_id)
            if analysis is None or analysis.status is not Status.WORKING:
                return
            tickets, articles = await unit.store.tickets(analysis_id), await unit.store.articles(analysis_id)
        found, _ = await asyncio.to_thread(find_topics, tickets, articles)
        topics: Sequence[Topic] = found
        notice = None
        try:
            topics = await self._compare_meaning(org_id, analysis_id, topics, articles)
        except MeaningUnavailable:
            notice = KEYWORDS_ONLY
        async with self._units(org_id) as unit:
            await unit.store.finish(analysis_id, by_gap(topics), notice)

    async def give_up(self, org_id: UUID, analysis_id: UUID) -> None:
        async with self._units(org_id) as unit:
            await unit.store.fail(analysis_id, GAVE_UP)

    async def _compare_meaning(
        self, org_id: UUID, analysis_id: UUID, topics: Sequence[Topic], articles: Sequence[Doc]
    ) -> Sequence[Topic]:
        await self._meaning.index(org_id, analysis_id)
        found = await self._meaning.nearest_each(org_id, analysis_id, [t.examples for t in topics])
        article = {a.id: a for a in articles}
        return [t.compared_with(article[key], score) for t, (key, score) in zip(topics, found, strict=True)]
