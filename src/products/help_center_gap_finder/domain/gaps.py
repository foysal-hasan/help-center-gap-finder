"""Compares each topic with the help articles and ranks the gaps."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from .grouping import cluster, vectors
from .text import Doc, surface_forms, terms

MIN_TICKETS = 2
KEY_TERMS = 8
COVERED, WEAK = 0.75, 0.35
SIMILAR = 0.72  # cosine similarity at which an article probably shares the topic's meaning
EXAMPLES = 3


class Coverage(StrEnum):
    MISSING = "missing"
    WEAK = "weak"
    COVERED = "covered"


class WorkState(StrEnum):
    OPEN = "open"
    PLANNED = "planned"
    WRITTEN = "written"
    IGNORED = "ignored"


@dataclass(frozen=True)
class Profile:
    """The words of an article, counted once and compared with every topic."""

    article: Doc
    title: frozenset[str]
    counts: Counter[str]

    @classmethod
    def of(cls, article: Doc) -> Profile:
        return cls(article, frozenset(terms(article.title)), Counter(terms(article.text)))

    def coverage(self, weights: Mapping[str, float]) -> tuple[float, list[str]]:
        """Share of the key terms the article deals with, and the terms it lacks.
        One passing mention counts half."""
        got, absent = 0.0, []
        for term, weight in weights.items():
            credit = 1.0 if term in self.title or self.counts[term] >= 2 else 0.5 if self.counts[term] else 0.0
            got += weight * credit
            if not credit:
                absent.append(term)
        return got / sum(weights.values()), absent


@dataclass(frozen=True)
class Topic:
    name: str
    tickets: Sequence[Doc]  # most typical first
    weights: Mapping[str, float]  # key terms, as stems
    words: Mapping[str, str]  # the same terms as people write them
    share: float
    missing: Sequence[str]
    article: Doc | None
    similarity: float | None = None
    alike: bool = False  # Found by meaning: the article uses other words than the tickets.

    @property
    def terms(self) -> list[str]:
        return [self.words[t] for t in self.weights]

    @property
    def absent(self) -> list[str]:
        return [self.words[t] for t in self.missing]

    @property
    def status(self) -> Coverage:
        if self.alike:
            return Coverage.WEAK
        if self.share >= COVERED:
            return Coverage.COVERED
        return Coverage.WEAK if self.share >= WEAK else Coverage.MISSING

    @property
    def score(self) -> float:
        return round(len(self.tickets) * (1 - (WEAK if self.alike else self.share)), 2)

    @property
    def examples(self) -> str:
        return "\n".join(t.text for t in self.tickets[:EXAMPLES])

    def compared_with(self, nearest: Doc, similarity: float) -> Topic:
        """Different words but similar meaning is thin at best, so a person should look."""
        similarity = round(similarity, 2)
        if self.share >= WEAK or similarity < SIMILAR:
            return replace(self, similarity=similarity)
        share, missing = Profile.of(nearest).coverage(self.weights)
        return replace(self, similarity=similarity, share=share, missing=missing, article=nearest, alike=True)


def find_topics(tickets: Sequence[Doc], articles: Sequence[Doc]) -> tuple[list[Topic], list[Doc]]:
    """Topics of at least two tickets, and the tickets that fit none."""
    vecs, words = vectors(tickets), surface_forms(tickets)
    profiles = [Profile.of(a) for a in articles]
    topics, loose = [], []
    for group in cluster(vecs):
        if len(group) < MIN_TICKETS:
            loose += [tickets[i] for i in group]
            continue
        centre: Counter[str] = Counter()
        frequency: Counter[str] = Counter()
        for i in group:
            centre.update(vecs[i])
            frequency.update(vecs[i].keys())
        ordered = sorted(group, key=lambda i: -sum(w * centre[t] for t, w in vecs[i].items()))
        shared = {t: w for t, w in centre.items() if frequency[t] >= MIN_TICKETS} or centre
        weights = dict(sorted(shared.items(), key=lambda item: (-item[1], item[0]))[:KEY_TERMS])
        share, missing, best = min(
            ((*p.coverage(weights), p.article) for p in profiles), key=lambda found: (-found[0], found[2].id)
        )
        typical = tickets[ordered[0]]
        topics.append(
            Topic(
                name=typical.title or typical.body[:80],
                tickets=[tickets[i] for i in ordered],
                weights=weights,
                words={t: words.get(t, t) for t in weights},
                share=share,
                missing=missing,
                article=best if share else None,
            )
        )
    return topics, loose


def by_gap(topics: Sequence[Topic]) -> list[Topic]:
    return sorted(topics, key=lambda t: (-t.score, t.name))
