"""Article search: keyword and meaning rankings merged by rank."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .text import Doc, terms

RRF = 60
RESULTS = 5


@dataclass(frozen=True)
class Hit:
    article_id: str
    title: str
    matched_terms: int
    similarity: float | None


def search_articles(query: str, articles: Sequence[Doc], meaning: Mapping[str, float]) -> list[Hit]:
    """`meaning` maps article ids to cosine similarity, best first."""
    wanted = set(terms(query))
    matched = {a.id: len(wanted & set(terms(a.text))) for a in articles}
    keyword = sorted((i for i, n in matched.items() if n), key=lambda i: (-matched[i], i))
    points: defaultdict[str, float] = defaultdict(float)
    for ranking in (keyword, list(meaning)):
        for rank, article_id in enumerate(ranking, 1):
            points[article_id] += 1 / (RRF + rank)
    titles = {a.id: a.title for a in articles}
    best = sorted((i for i in points if i in titles), key=lambda i: (-points[i], i))[:RESULTS]
    return [Hit(i, titles[i], matched[i], round(meaning[i], 3) if i in meaning else None) for i in best]
