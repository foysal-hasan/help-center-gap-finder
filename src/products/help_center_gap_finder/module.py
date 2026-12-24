"""Connects the gap finder's parts and hands them to the service."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from foundation.infrastructure.jobs import Job
from foundation.services import ProductModule, Services

from .api.routes import build_router
from .application.analyses import ANALYSE_JOB, Analyses
from .application.meaning import Meaning
from .application.searches import SEARCH_JOB, Searches
from .application.topics import OUTLINE_JOB, PRODUCT, Topics
from .infrastructure.store import PostgresGapUnits

DATA = Path(__file__).parent / "data"


def create(services: Services) -> ProductModule:
    units = PostgresGapUnits(services.database)
    meaning = Meaning(units, services.embedder)
    analyses, topics = Analyses(units, meaning), Topics(units, services.model)
    searches = Searches(units, meaning)
    sample = (DATA / "sample_tickets.csv").read_bytes(), (DATA / "sample_articles.csv").read_bytes()

    async def analyse(job: Job) -> None:
        await analyses.analyse(_org(job), UUID(job.payload["analysis_id"]))

    async def give_up_analysis(job: Job) -> None:
        await analyses.give_up(_org(job), UUID(job.payload["analysis_id"]))

    async def outline(job: Job) -> None:
        await topics.write_outline(_org(job), UUID(job.payload["topic_id"]), job.payload["run"], job.payload["actor"])

    async def give_up_outline(job: Job) -> None:
        await topics.give_up_outline(_org(job), UUID(job.payload["topic_id"]), job.payload["run"])

    async def search(job: Job) -> None:
        await searches.run(_org(job), UUID(job.payload["search_id"]))

    async def give_up_search(job: Job) -> None:
        await searches.give_up(_org(job), UUID(job.payload["search_id"]))

    return ProductModule(
        slug=PRODUCT,
        name="Help center gap finder",
        summary="See which help articles your customers' tickets ask for, and outline the missing ones.",
        router=build_router(analyses, topics, searches, sample),
        jobs={ANALYSE_JOB: analyse, OUTLINE_JOB: outline, SEARCH_JOB: search},
        failed_jobs={ANALYSE_JOB: give_up_analysis, OUTLINE_JOB: give_up_outline, SEARCH_JOB: give_up_search},
    )


def _org(job: Job) -> UUID:
    if job.org_id is None:
        raise ValueError(f"{job.kind} needs an organization")
    return job.org_id
