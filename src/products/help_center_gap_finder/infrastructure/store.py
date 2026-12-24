"""Gap finder storage in Postgres. Every query names `org_id`, and row-level security enforces it again."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from uuid import UUID

from pgvector import Vector
from psycopg.types.json import Jsonb

from foundation.infrastructure.database import Database, Row
from foundation.infrastructure.jobs import PostgresJobs
from foundation.infrastructure.organization_store import OrganizationStore
from products.help_center_gap_finder.application.ports import (
    Analysis,
    AnalysisInfo,
    PlacedTicket,
    SavedTopic,
    Search,
    Status,
)
from products.help_center_gap_finder.domain.gaps import Coverage, Topic, WorkState
from products.help_center_gap_finder.domain.outline import CheckedOutline
from products.help_center_gap_finder.domain.searching import Hit
from products.help_center_gap_finder.domain.text import Doc

INFO = "id, name, status, ticket_count, article_count, created_by, created_at"
TOPIC = """id, analysis_id, name, terms, status, coverage, similarity, score, ticket_count, article_id, article_title,
    absent, state, state_by, drafting, run, outline, outline_by, outline_error"""


class PostgresGaps(OrganizationStore):
    async def _new_id(self, sql: str, **values: object) -> UUID:
        row = await self._one(sql, **values)
        assert row is not None  # noqa: S101
        return row["id"]

    # Analyses

    async def lock_storage(self) -> None:
        await self._one("SELECT pg_advisory_xact_lock(hashtextextended('gap_finder:' || %(org)s::text, 0))")

    async def stored_items(self) -> int:
        row = await self._one(
            """SELECT coalesce(sum(ticket_count + article_count), 0)::int AS n
               FROM gap_finder_analyses WHERE org_id = %(org)s"""
        )
        return row["n"] if row else 0

    async def add_analysis(self, name: str, actor: str, tickets: Sequence[Doc], articles: Sequence[Doc]) -> UUID:
        analysis_id = await self._new_id(
            """INSERT INTO gap_finder_analyses (org_id, name, created_by, ticket_count, article_count)
               VALUES (%(org)s, %(name)s, %(actor)s, %(tickets)s, %(articles)s) RETURNING id""",
            name=name, actor=actor, tickets=len(tickets), articles=len(articles),
        )
        for table, docs in (("gap_finder_tickets", tickets), ("gap_finder_articles", articles)):
            await self._changed(
                f"""INSERT INTO {table} (org_id, analysis_id, position, id, title, body)
                    SELECT %(org)s, %(analysis)s, d.position, d.id, d.title, d.body
                    FROM unnest(%(ids)s::text[], %(titles)s::text[], %(bodies)s::text[])
                         WITH ORDINALITY AS d (id, title, body, position)""",  # noqa: S608
                analysis=analysis_id, ids=[d.id for d in docs], titles=[d.title for d in docs],
                bodies=[d.body for d in docs],
            )
        return analysis_id

    async def analyses(self, before: UUID | None, limit: int) -> list[AnalysisInfo]:
        rows = await self._all(
            f"""SELECT {INFO} FROM gap_finder_analyses WHERE org_id = %(org)s
                AND (%(before)s::uuid IS NULL OR id < %(before)s) ORDER BY id DESC LIMIT %(limit)s""",  # noqa: S608
            before=before, limit=limit,
        )
        return [AnalysisInfo(**_with_status(r)) for r in rows]

    async def analysis(self, analysis_id: UUID) -> Analysis | None:
        row = await self._one(
            f"""SELECT {INFO}, notice, error, t.topic_count, t.gap_topics, t.gap_tickets,
                       ticket_count - t.grouped AS unclustered_count
                FROM gap_finder_analyses, LATERAL (
                    SELECT count(*) AS topic_count, count(*) FILTER (WHERE status <> 'covered') AS gap_topics,
                           coalesce(sum(ticket_count) FILTER (WHERE status <> 'covered'), 0)::int AS gap_tickets,
                           coalesce(sum(ticket_count), 0)::int AS grouped
                    FROM gap_finder_topics WHERE org_id = %(org)s AND analysis_id = %(id)s) t
                WHERE org_id = %(org)s AND id = %(id)s""",  # noqa: S608
            id=analysis_id,
        )
        return Analysis(**_with_status(row)) if row else None

    async def delete_analysis(self, analysis_id: UUID) -> bool:
        return await self._changed(
            "DELETE FROM gap_finder_analyses WHERE org_id = %(org)s AND id = %(id)s", id=analysis_id
        )

    async def tickets(self, analysis_id: UUID) -> list[Doc]:
        return await self._docs("gap_finder_tickets", analysis_id)

    async def articles(self, analysis_id: UUID) -> list[Doc]:
        return await self._docs("gap_finder_articles", analysis_id)

    async def _docs(self, table: str, analysis_id: UUID) -> list[Doc]:
        rows = await self._all(
            f"""SELECT id, title, body FROM {table}
                WHERE org_id = %(org)s AND analysis_id = %(analysis)s ORDER BY position""",  # noqa: S608
            analysis=analysis_id,
        )
        return [Doc(**r) for r in rows]

    async def finish(self, analysis_id: UUID, topics: Sequence[Topic], notice: str | None) -> bool:
        if not await self._changed(
            """UPDATE gap_finder_analyses SET status = 'ready', notice = %(notice)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=analysis_id, notice=notice,
        ):
            return False
        for topic in topics:  # In this order, because the ids sort by time of insertion.
            await self._add_topic(analysis_id, topic)
        return True

    async def _add_topic(self, analysis_id: UUID, topic: Topic) -> None:
        topic_id = await self._new_id(
            """INSERT INTO gap_finder_topics (org_id, analysis_id, name, terms, status, coverage, similarity, score,
                                              ticket_count, article_id, article_title, absent)
               VALUES (%(org)s, %(analysis)s, %(name)s, %(terms)s, %(status)s, %(coverage)s, %(similarity)s, %(score)s,
                       %(tickets)s, %(article_id)s, %(article_title)s, %(absent)s) RETURNING id""",
            analysis=analysis_id, name=topic.name, terms=topic.terms, status=topic.status.value,
            coverage=round(topic.share, 2), similarity=topic.similarity, score=topic.score,
            tickets=len(topic.tickets), article_id=topic.article.id if topic.article else None,
            article_title=topic.article.title if topic.article else None, absent=topic.absent,
        )
        await self._changed(
            """UPDATE gap_finder_tickets t SET topic_id = %(topic)s, position = v.position
               FROM unnest(%(ids)s::text[]) WITH ORDINALITY AS v (id, position)
               WHERE t.org_id = %(org)s AND t.analysis_id = %(analysis)s AND t.id = v.id""",
            topic=topic_id, analysis=analysis_id, ids=[t.id for t in topic.tickets],
        )

    async def fail(self, analysis_id: UUID, error: str) -> bool:
        return await self._changed(
            """UPDATE gap_finder_analyses SET status = 'failed', error = %(error)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=analysis_id, error=error,
        )

    # Meaning. An analysis has at most a few thousand articles, so an exact scan is fast.

    async def articles_without_embedding(self, analysis_id: UUID, limit: int) -> list[Doc]:
        rows = await self._all(
            """SELECT id, title, body FROM gap_finder_articles WHERE org_id = %(org)s AND analysis_id = %(analysis)s
               AND embedding IS NULL ORDER BY position LIMIT %(limit)s""",
            analysis=analysis_id, limit=limit,
        )
        return [Doc(**r) for r in rows]

    async def save_embeddings(self, analysis_id: UUID, ids: Sequence[str], vectors: Sequence[list[float]]) -> None:
        async with self._db.cursor() as cursor:
            await cursor.executemany(
                "UPDATE gap_finder_articles SET embedding = %s WHERE org_id = %s AND analysis_id = %s AND id = %s",
                [(Vector(v), self._org, analysis_id, key) for key, v in zip(ids, vectors, strict=True)],
            )

    async def nearest_each(self, analysis_id: UUID, vectors: Sequence[list[float]]) -> list[tuple[str, float]]:
        rows = await self._all(
            """SELECT a.id, a.similarity
               FROM unnest(%(vectors)s::text[]) WITH ORDINALITY AS q (vector, number)
               CROSS JOIN LATERAL (
                   SELECT id, 1 - (embedding <=> q.vector::vector) AS similarity FROM gap_finder_articles
                   WHERE org_id = %(org)s AND analysis_id = %(analysis)s AND embedding IS NOT NULL
                   ORDER BY embedding <=> q.vector::vector, id LIMIT 1) a
               ORDER BY q.number""",
            analysis=analysis_id, vectors=[Vector(v).to_text() for v in vectors],
        )
        return [(r["id"], r["similarity"]) for r in rows]

    async def nearest(self, analysis_id: UUID, vector: list[float], limit: int) -> dict[str, float]:
        rows = await self._all(
            """SELECT id, 1 - (embedding <=> %(vector)s) AS similarity FROM gap_finder_articles
               WHERE org_id = %(org)s AND analysis_id = %(analysis)s AND embedding IS NOT NULL
               ORDER BY embedding <=> %(vector)s, id LIMIT %(limit)s""",
            analysis=analysis_id, vector=Vector(vector), limit=limit,
        )
        return {r["id"]: r["similarity"] for r in rows}

    # Topics

    async def topics(self, analysis_id: UUID, after: UUID | None, limit: int) -> list[SavedTopic]:
        rows = await self._all(
            f"""SELECT {TOPIC} FROM gap_finder_topics WHERE org_id = %(org)s AND analysis_id = %(analysis)s
                AND (%(after)s::uuid IS NULL OR id > %(after)s) ORDER BY id LIMIT %(limit)s""",  # noqa: S608
            analysis=analysis_id, after=after, limit=limit,
        )
        return [_topic(r) for r in rows]

    async def topic(self, topic_id: UUID) -> SavedTopic | None:
        row = await self._one(
            f"SELECT {TOPIC} FROM gap_finder_topics WHERE org_id = %(org)s AND id = %(id)s",  # noqa: S608
            id=topic_id,
        )
        return _topic(row) if row else None

    async def topic_tickets(self, topic_id: UUID, after: int, limit: int) -> list[PlacedTicket]:
        rows = await self._all(
            """SELECT id, title, body, position FROM gap_finder_tickets WHERE org_id = %(org)s
               AND topic_id = %(topic)s AND position > %(after)s ORDER BY position LIMIT %(limit)s""",
            topic=topic_id, after=after, limit=limit,
        )
        return [PlacedTicket(**r) for r in rows]

    async def unclustered(self, analysis_id: UUID, after: int, limit: int) -> list[PlacedTicket]:
        rows = await self._all(
            """SELECT id, title, body, position FROM gap_finder_tickets WHERE org_id = %(org)s
               AND analysis_id = %(analysis)s AND topic_id IS NULL AND position > %(after)s
               ORDER BY position LIMIT %(limit)s""",
            analysis=analysis_id, after=after, limit=limit,
        )
        return [PlacedTicket(**r) for r in rows]

    async def article(self, analysis_id: UUID, article_id: str) -> Doc | None:
        row = await self._one(
            """SELECT id, title, body FROM gap_finder_articles
               WHERE org_id = %(org)s AND analysis_id = %(analysis)s AND id = %(id)s""",
            analysis=analysis_id, id=article_id,
        )
        return Doc(**row) if row else None

    async def change_state(self, topic_id: UUID, before: WorkState, after: WorkState, actor: str) -> bool:
        return await self._changed(
            """UPDATE gap_finder_topics SET state = %(after)s, state_by = %(actor)s
               WHERE org_id = %(org)s AND id = %(id)s AND state = %(before)s""",
            id=topic_id, before=before.value, after=after.value, actor=actor,
        )

    async def start_outline(self, topic_id: UUID) -> int | None:
        row = await self._one(
            """UPDATE gap_finder_topics SET drafting = true, run = run + 1, outline_error = NULL
               WHERE org_id = %(org)s AND id = %(id)s AND NOT drafting RETURNING run""",
            id=topic_id,
        )
        return row["run"] if row else None

    async def finish_outline(
        self, topic: SavedTopic, actor: str, outline: CheckedOutline | None, error: str | None
    ) -> bool:
        return await self._changed(
            """UPDATE gap_finder_topics SET drafting = false, outline = coalesce(%(outline)s::jsonb, outline),
               outline_by = CASE WHEN %(outline)s::jsonb IS NULL THEN outline_by ELSE %(actor)s END,
               outline_error = %(error)s WHERE org_id = %(org)s AND id = %(id)s AND run = %(run)s AND drafting""",
            id=topic.id, run=topic.run, actor=actor, error=error,
            outline=Jsonb(outline.model_dump()) if outline else None,
        )

    # Searches

    async def add_search(self, analysis_id: UUID, query: str, keep: int) -> UUID:
        await self._changed(
            """DELETE FROM gap_finder_searches WHERE org_id = %(org)s AND id IN (
                   SELECT id FROM gap_finder_searches WHERE org_id = %(org)s AND analysis_id = %(analysis)s
                   ORDER BY id DESC OFFSET %(keep)s)""",
            analysis=analysis_id, keep=keep - 1,
        )
        return await self._new_id(
            """INSERT INTO gap_finder_searches (org_id, analysis_id, query)
               VALUES (%(org)s, %(analysis)s, %(query)s) RETURNING id""",
            analysis=analysis_id, query=query,
        )

    async def search(self, search_id: UUID) -> Search | None:
        row = await self._one(
            """SELECT id, analysis_id, query, status, notice, results FROM gap_finder_searches
               WHERE org_id = %(org)s AND id = %(id)s""",
            id=search_id,
        )
        if row is None:
            return None
        values: Row = _with_status(row) | {"results": [Hit(**h) for h in row["results"]]}
        return Search(**values)

    async def finish_search(self, search_id: UUID, status: Status, hits: Sequence[Hit], notice: str | None) -> bool:
        return await self._changed(
            """UPDATE gap_finder_searches SET status = %(status)s, results = %(results)s, notice = %(notice)s
               WHERE org_id = %(org)s AND id = %(id)s AND status = 'working'""",
            id=search_id, status=status.value, results=Jsonb([asdict(h) for h in hits]), notice=notice,
        )


def _with_status(row: Row) -> Row:
    return row | {"status": Status(row["status"])}


def _topic(row: Row) -> SavedTopic:
    values: Row = row | {
        "status": Coverage(row["status"]),
        "state": WorkState(row["state"]),
        "outline": CheckedOutline.model_validate(row["outline"]) if row["outline"] else None,
    }
    return SavedTopic(**values)


@dataclass(frozen=True)
class GapSession:
    store: PostgresGaps
    jobs: PostgresJobs


class PostgresGapUnits:
    def __init__(self, database: Database):
        self._database = database

    @asynccontextmanager
    async def __call__(self, org_id: UUID) -> AsyncIterator[GapSession]:
        async with self._database.transaction(org_id) as connection:
            yield GapSession(PostgresGaps(connection, org_id), PostgresJobs(connection))
