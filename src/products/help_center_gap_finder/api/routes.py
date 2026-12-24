"""HTTP routes. They translate between JSON and the use cases, and nothing else."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from foundation.api.dependencies import PrincipalDep
from products.help_center_gap_finder.application.analyses import Analyses
from products.help_center_gap_finder.application.searches import Searches
from products.help_center_gap_finder.application.topics import Topics

from .schemas import (
    AnalysisIn,
    AnalysisInfoOut,
    AnalysisOut,
    SearchIn,
    SearchOut,
    StateChange,
    TicketOut,
    TopicInfo,
    TopicOut,
)

Limit = Annotated[int, Query(ge=1, le=100)]
Before = Annotated[UUID | None, Query(description="Return items older than this id")]
After = Annotated[UUID | None, Query(description="Return items that follow this id")]
Position = Annotated[int, Query(ge=0, le=1_000_000, description="Return tickets that follow this position")]


def build_router(analyses: Analyses, topics: Topics, searches: Searches, sample: tuple[bytes, bytes]) -> APIRouter:
    router = APIRouter(tags=["Help center gap finder"])

    @router.get("/analyses")
    async def list_analyses(who: PrincipalDep, before: Before = None, limit: Limit = 50) -> list[AnalysisInfoOut]:
        """Your analyses, newest first."""
        return [AnalysisInfoOut.model_validate(a) for a in await analyses.list(who.org_id, before, limit)]

    @router.post("/analyses", status_code=202)
    async def add_analysis(body: AnalysisIn, who: PrincipalDep) -> AnalysisOut:
        """Compare tickets with articles. Read the analysis until its status is no longer `working`."""
        tickets, articles = [t.doc() for t in body.tickets], [a.doc() for a in body.articles]
        return AnalysisOut.model_validate(await analyses.add(who.org_id, who.actor, body.name, tickets, articles))

    @router.post("/analyses/csv", status_code=202)
    async def add_csv(
        tickets: Annotated[UploadFile, File(description="Columns: id, subject, body")],
        articles: Annotated[UploadFile, File(description="Columns: id, title, body")],
        who: PrincipalDep,
        name: Annotated[str, Form(max_length=100)] = "Untitled",
    ) -> AnalysisOut:
        """Two UTF-8 CSV files, up to 5 MB together."""
        files = await tickets.read(), await articles.read()
        return AnalysisOut.model_validate(await analyses.add_csv(who.org_id, who.actor, name, *files))

    @router.post("/analyses/sample", status_code=202)
    async def add_sample(who: PrincipalDep) -> AnalysisOut:
        """Tickets and articles of an invented company, to try the product with."""
        return AnalysisOut.model_validate(await analyses.add_csv(who.org_id, who.actor, "Example company", *sample))

    @router.get("/analyses/{analysis_id}")
    async def get_analysis(analysis_id: UUID, who: PrincipalDep) -> AnalysisOut:
        """The status of an analysis, and how many tickets are about topics that are not fully covered."""
        return AnalysisOut.model_validate(await analyses.get(who.org_id, analysis_id))

    @router.delete("/analyses/{analysis_id}", status_code=204)
    async def delete_analysis(analysis_id: UUID, who: PrincipalDep) -> None:
        """Delete an analysis with its tickets, articles, topics, outlines and searches."""
        await analyses.delete(who.org_id, analysis_id)

    @router.get("/analyses/{analysis_id}/topics")
    async def list_topics(
        analysis_id: UUID, who: PrincipalDep, after: After = None, limit: Limit = 50
    ) -> list[TopicInfo]:
        """Topics of an analysis, largest gap first."""
        return [TopicInfo.of(t) for t in await topics.list(who.org_id, analysis_id, after, limit)]

    @router.get("/analyses/{analysis_id}/unclustered")
    async def list_unclustered(
        analysis_id: UUID, who: PrincipalDep, after: Position = 0, limit: Limit = 50
    ) -> list[TicketOut]:
        """Tickets that fit no topic."""
        found = await analyses.unclustered(who.org_id, analysis_id, after, limit)
        return [TicketOut.model_validate(t) for t in found]

    @router.post("/analyses/{analysis_id}/searches", status_code=202)
    async def start_search(analysis_id: UUID, body: SearchIn, who: PrincipalDep) -> SearchOut:
        """Finds the articles closest to a question, by keywords and by meaning, in the background."""
        return SearchOut.model_validate(await searches.start(who.org_id, analysis_id, body.query))

    @router.get("/searches/{search_id}")
    async def get_search(search_id: UUID, who: PrincipalDep) -> SearchOut:
        """A search and its results. The newest 20 searches of an analysis are kept."""
        return SearchOut.model_validate(await searches.get(who.org_id, search_id))

    @router.get("/topics/{topic_id}")
    async def get_topic(topic_id: UUID, who: PrincipalDep) -> TopicOut:
        """The topic with its closest article and its outline."""
        return TopicOut.of(await topics.get(who.org_id, topic_id))

    @router.get("/topics/{topic_id}/tickets")
    async def list_tickets(
        topic_id: UUID, who: PrincipalDep, after: Position = 0, limit: Limit = 50
    ) -> list[TicketOut]:
        """Tickets of a topic, most typical first."""
        return [TicketOut.model_validate(t) for t in await topics.tickets(who.org_id, topic_id, after, limit)]

    @router.patch("/topics/{topic_id}")
    async def change_state(topic_id: UUID, body: StateChange, who: PrincipalDep) -> TopicOut:
        """Mark a topic as open, planned, written or ignored."""
        return TopicOut.of(await topics.change_state(who.org_id, topic_id, body.expected, body.state, who.actor))

    @router.post("/topics/{topic_id}/outline", status_code=202)
    async def request_outline(topic_id: UUID, who: PrincipalDep) -> TopicOut:
        """Ask for an outline. The AI writes in the background. Read the topic until `drafting` is false."""
        return TopicOut.of(await topics.request_outline(who.org_id, topic_id, who.actor))

    return router
