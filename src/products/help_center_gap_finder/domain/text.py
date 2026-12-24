"""Documents, words and quotes."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

STOP = set(
    """a about after again all also am an and any are as at be because been before being but by can cannot
could did do does doing done don down each else ever every for from get gets getting go goes got had has have
having he hello help her here hi him his how i if in into is isn it its just know let like ll make may me might
more most much my need needs no not now of off on once one only or other our out over own please possible re
really s same say says she should so some someone still such t than thank thanks that the their them then there
these they thing this those through to too try trying under until up us use used using ve very want wants was way
we well were what when where which while who why will with within without won work would yes you your yours
come came everyone instead stop stopped wrong find issue problem question support team user last today""".split()
)
WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclass(frozen=True)
class Doc:
    """A ticket or an article. `id` is the customer's own id."""

    id: str
    title: str
    body: str

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.body}"


def stem(word: str) -> str:
    """Light suffix stripping, enough to join import, imports and importing."""
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4 and not word.endswith("ss"):
            word = word[: -len(suffix)] + keep
            break
    return word[:-1] if word.endswith("e") and len(word) > 4 else word


def terms(text: str) -> list[str]:
    text = text.casefold().replace("\u2019", "'").replace("'", " ")
    return [stem(w) for w in WORD.findall(text) if len(w) > 1 and w not in STOP and not w.isdigit()]


def plain(text: str) -> str:
    for curly, straight in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"')):
        text = text.replace(curly, straight)
    return " ".join(text.split()).casefold()


def surface_forms(docs: Iterable[Doc]) -> dict[str, str]:
    """Map each stem back to the word people wrote most often."""
    seen: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for doc in docs:
        for word in WORD.findall(doc.text.casefold()):
            seen[stem(word)][word] += 1
    return {s: words.most_common(1)[0][0] for s, words in seen.items()}
