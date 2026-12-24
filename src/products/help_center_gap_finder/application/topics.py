"""Work on the gaps: who writes what, and AI outlines for missing articles."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from foundation.application.ports import LanguageModel
from foundation.domain.errors import Conflict, LimitReached, NotFound, Unavailable
from products.help_center_gap_finder.domain.gaps import WorkState
from products.help_center_gap_finder.domain.outline import INSTRUCTIONS, MAX_TICKETS, Outline, build_prompt, check
from products.help_center_gap_finder.domain.text import Doc

from .ports import GapUnits, PlacedTicket, SavedTopic

PRODUCT = "help-center-gap-finder"
OUTLINE_JOB = "gap_finder.outline"


class Topics:
    def __init__(self, units: GapUnits, model: LanguageModel):
        self._units, self._model = units, model

    async def list(self, org_id: UUID, analysis_id: UUID, after: UUID | None, limit: int) -> Sequence[SavedTopic]:
        """Largest gap first."""
        async with self._units(org_id) as unit:
            if await unit.store.analysis(analysis_id) is None:
                raise NotFound("There is no such analysis.")
            return await unit.store.topics(analysis_id, after, limit)

    async def get(self, org_id: UUID, topic_id: UUID) -> SavedTopic:
        async with self._units(org_id) as unit:
            topic = await unit.store.topic(topic_id)
        if topic is None:
            raise NotFound("There is no such topic.")
        return topic

    async def tickets(self, org_id: UUID, topic_id: UUID, after: int, limit: int) -> Sequence[PlacedTicket]:
        await self.get(org_id, topic_id)
        async with self._units(org_id) as unit:
            return await unit.store.topic_tickets(topic_id, after, limit)

    async def change_state(
        self, org_id: UUID, topic_id: UUID, before: WorkState, after: WorkState, actor: str
    ) -> SavedTopic:
        topic = await self.get(org_id, topic_id)
        async with self._units(org_id) as unit:
            if not await unit.store.change_state(topic_id, before, after, actor):
                by = f" by {topic.state_by}" if topic.state_by else ""
                raise Conflict(f"This topic was changed{by} meanwhile. Load it again.")
        return await self.get(org_id, topic_id)

    async def request_outline(self, org_id: UUID, topic_id: UUID, actor: str) -> SavedTopic:
        await self.get(org_id, topic_id)
        async with self._units(org_id) as unit:
            run = await unit.store.start_outline(topic_id)
            if run is None:
                raise Conflict("An outline for this topic is already being written.")
            await unit.jobs.add(OUTLINE_JOB, {"topic_id": str(topic_id), "run": run, "actor": actor}, org_id)
        return await self.get(org_id, topic_id)

    async def write_outline(self, org_id: UUID, topic_id: UUID, run: int, actor: str) -> None:
        async with self._units(org_id) as unit:
            topic = await unit.store.topic(topic_id)
            if topic is None or not topic.drafting or topic.run != run:
                return
            placed = await unit.store.topic_tickets(topic_id, 0, MAX_TICKETS)
            article = await unit.store.article(topic.analysis_id, topic.article_id) if topic.article_id else None
            plan = await unit.store.plan()
        tickets = [Doc(t.id, t.title, t.body) for t in placed]
        outline, error = None, None
        try:
            draft = await self._model.structured(
                org_id=org_id, plan=plan, product=PRODUCT, system=INSTRUCTIONS,
                prompt=build_prompt(tickets, article), schema=Outline,
            )
            outline = check(draft, tickets, article)
        except (LimitReached, Unavailable) as e:
            error = e.message
        async with self._units(org_id) as unit:
            await unit.store.finish_outline(topic, actor, outline, error)

    async def give_up_outline(self, org_id: UUID, topic_id: UUID, run: int) -> None:
        async with self._units(org_id) as unit:
            topic = await unit.store.topic(topic_id)
            if topic and topic.run == run:
                await unit.store.finish_outline(topic, "", None, "The app failed while writing this outline.")
