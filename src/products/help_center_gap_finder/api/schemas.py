"""Request and response shapes."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from foundation.api.text import Text
from products.help_center_gap_finder.application.ports import SavedTopic, Status
from products.help_center_gap_finder.domain.gaps import Coverage, WorkState
from products.help_center_gap_finder.domain.intake import MAX_BODY, MAX_DOCS, MAX_ID, MAX_TITLE
from products.help_center_gap_finder.domain.outline import CheckedOutline, to_markdown
from products.help_center_gap_finder.domain.text import Doc


class DocIn(BaseModel):
    id: Text = Field(min_length=1, max_length=MAX_ID)
    title: Text = Field(default="", max_length=MAX_TITLE)
    body: Text = Field(default="", max_length=MAX_BODY)

    def doc(self) -> Doc:
        return Doc(self.id, self.title, self.body)


class AnalysisIn(BaseModel):
    name: Text = Field(default="Untitled", max_length=100)
    tickets: list[DocIn] = Field(min_length=1, max_length=MAX_DOCS)
    articles: list[DocIn] = Field(min_length=1, max_length=MAX_DOCS)


class AnalysisInfoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    status: Status
    ticket_count: int
    article_count: int
    created_by: str
    created_at: datetime


class AnalysisOut(AnalysisInfoOut):
    notice: str | None = Field(description="Set when articles were compared by keywords only")
    error: str | None
    topic_count: int
    gap_topics: int = Field(description="Topics the articles do not fully cover")
    gap_tickets: int
    unclustered_count: int = Field(description="Tickets that fit no topic")


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    body: str
    position: int = Field(description="Pass the last one as `after` to read the next page")


class ArticleRef(BaseModel):
    id: str
    title: str


class TopicInfo(BaseModel):
    id: UUID
    analysis_id: UUID
    name: str
    terms: list[str]
    status: Coverage
    coverage: float = Field(description="Share of the topic's key terms the closest article uses")
    similarity: float | None = Field(description="Cosine similarity of the article closest in meaning")
    score: float = Field(description="Tickets times the share that is not covered; the list is in this order")
    ticket_count: int
    article: ArticleRef | None
    absent: list[str] = Field(description="Key terms the closest article does not use")
    state: WorkState
    state_by: str | None

    @classmethod
    def of(cls, topic: SavedTopic) -> TopicInfo:
        return cls(**vars(topic), article=_article(topic))


class OutlineOut(CheckedOutline):
    markdown: str


class TopicOut(TopicInfo):
    drafting: bool = Field(description="True while the AI writes an outline")
    outline: OutlineOut | None
    outline_by: str | None = Field(description="Who asked for the outline that is shown")
    outline_error: str | None = Field(description="Why the last outline could not be written")

    @classmethod
    def of(cls, topic: SavedTopic) -> TopicOut:
        values: dict[str, Any] = vars(topic) | {"article": _article(topic)}
        if topic.outline:
            values["outline"] = OutlineOut(**topic.outline.model_dump(), markdown=to_markdown(topic.outline))
        return cls(**values)


def _article(topic: SavedTopic) -> ArticleRef | None:
    return ArticleRef(id=topic.article_id, title=topic.article_title or "") if topic.article_id else None


class StateChange(BaseModel):
    expected: WorkState = Field(description="The state you saw. If it has changed since, the answer is 409.")
    state: WorkState


class SearchIn(BaseModel):
    query: Text = Field(min_length=2, max_length=500)


class HitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    article_id: str
    title: str
    matched_terms: int
    similarity: float | None


class SearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    analysis_id: UUID
    query: str
    status: Status
    notice: str | None
    results: list[HitOut]
