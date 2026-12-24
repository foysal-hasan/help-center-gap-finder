"""Reads and checks uploaded tickets and articles. Uploads are untrusted, so everything is bounded."""

from __future__ import annotations

from collections.abc import Sequence

from foundation.domain.errors import InvalidInput
from foundation.domain.files import read_table

from .text import Doc

MAX_DOCS = 2000
MAX_ID, MAX_TITLE, MAX_BODY = 100, 1000, 100_000
TITLE_COLUMNS = ("title", "subject")
BODY_COLUMNS = ("body", "description", "content")


def check_docs(docs: Sequence[Doc], kind: str) -> list[Doc]:
    """Drop documents without text. `kind` is "tickets" or "articles"."""
    kept = [d for d in docs if d.text.strip()]
    if not kept:
        raise InvalidInput(f"The {kind} have no rows with text.")
    if len(kept) > MAX_DOCS:
        raise InvalidInput(f"There are more than {MAX_DOCS:,} {kind}. Split them into smaller sets.")
    seen: set[str] = set()
    for doc in kept:
        if len(doc.id) > MAX_ID or len(doc.title) > MAX_TITLE or len(doc.body) > MAX_BODY:
            raise InvalidInput(f"In the {kind}, “{doc.id[:40]}” has an id, title or body that is too long.")
        if "\x00" in doc.id + doc.text:
            raise InvalidInput(f"In the {kind}, “{doc.id[:40]}” is not plain text.")
        if doc.id in seen:
            raise InvalidInput(f"The {kind} repeat the id {doc.id}.")
        seen.add(doc.id)
    return kept


def read_csv(data: bytes, kind: str) -> list[Doc]:
    """Read tickets (id, subject, body) or articles (id, title, body)."""
    columns, rows = read_table(data, f"The {kind} CSV")
    title = next((n for n in TITLE_COLUMNS if n in columns), "")
    body = next((n for n in BODY_COLUMNS if n in columns), "")
    if not title and not body:
        raise InvalidInput(f"The {kind} CSV needs a 'subject' or 'title' column, or a 'body' column.")
    return check_docs(
        [
            Doc(row.get("id") or f"{kind[0].upper()}{number}", row.get(title, ""), row.get(body, ""))
            for number, row in enumerate(rows, 1)
        ],
        kind,
    )
