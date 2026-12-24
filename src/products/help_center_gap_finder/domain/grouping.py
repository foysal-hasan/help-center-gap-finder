"""Groups tickets by shared words: TF-IDF vectors joined by average-link clustering."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from itertools import batched

import numpy as np
from numpy.typing import NDArray

from .text import Doc, terms

MERGE_AT = 0.11  # average similarity needed to join two groups
GONE = -1.0  # marks pairs that cannot be joined; real similarities are never negative
BLOCK = 512

type Vector = dict[str, float]
type Matrix = NDArray[np.float64]


def vectors(docs: Sequence[Doc]) -> list[Vector]:
    """Unit-length TF-IDF vectors. Words in the title count twice."""
    counts = [Counter(terms(d.title) + terms(d.text)) for d in docs]
    frequency = Counter(term for c in counts for term in c)
    result = []
    for c in counts:
        # A word in only one ticket cannot link tickets, but keeps its share of the length.
        v = {t: (1 + math.log(n)) * math.log(1 + len(docs) / frequency[t]) for t, n in c.items()}
        length = math.sqrt(sum(x * x for x in v.values())) or 1
        result.append({t: x / length for t, x in v.items()})
    return result


def similarities(vecs: Sequence[Vector]) -> Matrix:
    """Cosine similarity of every pair, in blocks of terms so that memory stays small."""
    postings: defaultdict[str, list[tuple[int, float]]] = defaultdict(list)
    for row, v in enumerate(vecs):
        for term, weight in v.items():
            postings[term].append((row, weight))
    similar = np.zeros((len(vecs), len(vecs)))
    for block in batched((p for p in postings.values() if len(p) > 1), BLOCK, strict=False):
        dense = np.zeros((len(vecs), len(block)))
        for column, posting in enumerate(block):
            for row, weight in posting:
                dense[row, column] = weight
        similar += dense @ dense.T
    np.fill_diagonal(similar, GONE)
    return similar.round(12)  # Equal pairs stay equal, so the same input always gives the same groups.


def cluster(vecs: Sequence[Vector], threshold: float = MERGE_AT) -> list[list[int]]:
    """Join the two most similar groups until none are similar enough. Largest group first."""
    if not vecs:
        return []
    similar = similarities(vecs)
    members = {i: [i] for i in range(len(vecs))}
    order = np.arange(len(vecs))  # Age of each group: among equal pairs, the oldest is joined first.
    best = similar.max(axis=1)
    for age in range(len(vecs), 2 * len(vecs)):
        top = best.max()
        if top < threshold:
            break
        a = _oldest(np.flatnonzero(best == top), order)
        b = _oldest(np.flatnonzero(similar[a] == top), order)
        was_best = (best == similar[a]) | (best == similar[b])
        size_a, size_b = len(members[a]), len(members[b])
        joined = (size_a * similar[a] + size_b * similar[b]) / (size_a + size_b)
        joined[[a, b]] = GONE
        similar[b] = similar[:, b] = GONE
        similar[a] = similar[:, a] = joined
        # An average is never above both of its parts, so only these groups can have a new best partner.
        stale = np.flatnonzero(was_best & (joined < best))
        best[stale] = similar[stale].max(axis=1)
        best[a], best[b] = joined.max(), GONE
        members[a] += members.pop(b)
        order[a] = age
    return sorted((sorted(m) for m in members.values()), key=lambda m: (-len(m), m[0]))


def _oldest(groups: NDArray[np.intp], order: NDArray[np.intp]) -> int:
    return int(groups[order[groups].argmin()])
