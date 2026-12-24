"""Storage the gap finder needs. Each unit of work belongs to one organization."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from foundation.application.ports import JobQueue
from products.help_center_gap_finder.domain.gaps import Coverage, Topic, WorkState
from products.help_center_gap_finder.domain.outline import CheckedOutline
from products.help_center_gap_finder.domain.searching import Hit
from products.help_center_gap_finder.domain.text import Doc


class Status(StrEnum):
    WORKING = "working"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class AnalysisInfo:
    id: UUID
    name: str
    status: Status
    ticket_count: int
    article_count: int
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class Analysis(AnalysisInfo):
    notice: str | None
    error: str | None
    topic_count: int
    gap_topics: int
    gap_tickets: int
    unclustered_count: int


@dataclass(frozen=True)
class SavedTopic:
    id: UUID
    analysis_id: UUID
    name: str
    terms: Sequence[str]
    status: Coverage
    coverage: float
    similarity: float | None
    score: float
    ticket_count: int
    article_id: str | None
    article_title: str | None
    absent: Sequence[str]
    state: WorkState
    state_by: str | None
    drafting: bool
    run: int
    outline: CheckedOutline | None
    outline_by: str | None
    outline_error: str | None


@dataclass(frozen=True)
class PlacedTicket:
    id: str
    title: str
    body: str
    position: int


@dataclass(frozen=True)
class Search:
    id: UUID
    analysis_id: UUID
    query: str
    status: Status
    notice: str | None
    results: Sequence[Hit]


class GapStore(Protocol):
    async def plan(self) -> str: ...

    # Analyses
    async def lock_storage(self) -> None: ...
    async def stored_items(self) -> int: ...
    async def add_analysis(self, name: str, actor: str, tickets: Sequence[Doc], articles: Sequence[Doc]) -> UUID: ...
    async def analyses(self, before: UUID | None, limit: int) -> list[AnalysisInfo]: ...
    async def analysis(self, analysis_id: UUID) -> Analysis | None: ...
    async def delete_analysis(self, analysis_id: UUID) -> bool: ...
    async def tickets(self, analysis_id: UUID) -> list[Doc]: ...
    async def articles(self, analysis_id: UUID) -> list[Doc]: ...
    async def finish(self, analysis_id: UUID, topics: Sequence[Topic], notice: str | None) -> bool:
        """Only if the analysis is still being worked on."""

    async def fail(self, analysis_id: UUID, error: str) -> bool: ...

    # Meaning
    async def articles_without_embedding(self, analysis_id: UUID, limit: int) -> list[Doc]: ...
    async def save_embeddings(self, analysis_id: UUID, ids: Sequence[str], vectors: Sequence[list[float]]) -> None: ...
    async def nearest_each(self, analysis_id: UUID, vectors: Sequence[list[float]]) -> list[tuple[str, float]]:
        """The closest article for every vector, in the same order."""

    async def nearest(self, analysis_id: UUID, vector: list[float], limit: int) -> dict[str, float]: ...

    # Topics
    async def topics(self, analysis_id: UUID, after: UUID | None, limit: int) -> list[SavedTopic]: ...
    async def topic(self, topic_id: UUID) -> SavedTopic | None: ...
    async def topic_tickets(self, topic_id: UUID, after: int, limit: int) -> list[PlacedTicket]: ...
    async def unclustered(self, analysis_id: UUID, after: int, limit: int) -> list[PlacedTicket]: ...
    async def article(self, analysis_id: UUID, article_id: str) -> Doc | None: ...
    async def change_state(self, topic_id: UUID, before: WorkState, after: WorkState, actor: str) -> bool:
        """Change the state only if it is still `before`."""

    async def start_outline(self, topic_id: UUID) -> int | None:
        """Return the new run number, or None while another draft is being written."""

    async def finish_outline(
        self, topic: SavedTopic, actor: str, outline: CheckedOutline | None, error: str | None
    ) -> bool:
        """Only if this run is still the current one. Without a new outline the earlier one stays, with its author."""

    # Searches
    async def add_search(self, analysis_id: UUID, query: str, keep: int) -> UUID:
        """Save a search and delete all but the newest `keep` of the analysis."""

    async def search(self, search_id: UUID) -> Search | None: ...
    async def finish_search(self, search_id: UUID, status: Status, hits: Sequence[Hit], notice: str | None) -> bool: ...


class GapUnit(Protocol):
    @property
    def store(self) -> GapStore: ...
    @property
    def jobs(self) -> JobQueue: ...


class GapUnits(Protocol):
    def __call__(self, org_id: UUID) -> AbstractAsyncContextManager[GapUnit]: ...
