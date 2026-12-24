import pytest

from foundation.domain.errors import InvalidInput
from products.help_center_gap_finder.domain.gaps import Coverage, Profile, Topic, by_gap, find_topics
from products.help_center_gap_finder.domain.grouping import cluster, vectors
from products.help_center_gap_finder.domain.intake import MAX_DOCS, read_csv
from products.help_center_gap_finder.domain.outline import CheckedOutline, Outline, build_prompt, check, to_markdown
from products.help_center_gap_finder.domain.searching import search_articles
from products.help_center_gap_finder.domain.text import Doc, stem
from products.help_center_gap_finder.module import DATA

TICKETS = read_csv((DATA / "sample_tickets.csv").read_bytes(), "tickets")
ARTICLES = read_csv((DATA / "sample_articles.csv").read_bytes(), "articles")


@pytest.fixture(scope="module")
def sample() -> tuple[list[Topic], list[Doc]]:
    topics, loose = find_topics(TICKETS, ARTICLES)
    return by_gap(topics), loose


def test_the_largest_missing_topic_comes_first(sample: tuple[list[Topic], list[Doc]]) -> None:
    top = sample[0][0]
    assert "sign-on" in top.terms and top.status is Coverage.MISSING and len(top.tickets) == 7


def test_existing_articles_count_as_covered(sample: tuple[list[Topic], list[Doc]]) -> None:
    covered = {t.article.id for t in sample[0] if t.article and t.status is Coverage.COVERED}
    assert covered == {"A-1", "A-2"}


def test_every_ticket_appears_once(sample: tuple[list[Topic], list[Doc]]) -> None:
    ids = [k.id for t in sample[0] for k in t.tickets] + [k.id for k in sample[1]]
    assert sorted(ids) == sorted(d.id for d in TICKETS)


def test_unrelated_tickets_stay_apart() -> None:
    docs = [Doc("1", "printer jam", ""), Doc("2", "refund invoice", ""), Doc("3", "printer jam again", "")]
    assert cluster(vectors(docs)) == [[0, 2], [1]]
    assert cluster([]) == []


def test_large_sets_of_alike_tickets_are_grouped_in_reasonable_time() -> None:
    words = [f"word{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(300)]
    docs = [Doc(str(i), "", " ".join(words[i % 7 :])) for i in range(MAX_DOCS)]
    assert [len(g) for g in cluster(vectors([*docs, Doc("x", "bicycle", "")]))] == [MAX_DOCS, 1]


def test_a_passing_mention_is_half_credit() -> None:
    assert Profile.of(Doc("a", "Contacts", "Use a csv.")).coverage({"csv": 1.0})[0] == 0.5
    assert Profile.of(Doc("a", "CSV files", "")).coverage({"csv": 1.0})[0] == 1.0
    assert Profile.of(Doc("a", "Contacts", "")).coverage({"csv": 1.0}) == (0.0, ["csv"])


def test_similar_meaning_turns_missing_into_weak_only(sample: tuple[list[Topic], list[Doc]]) -> None:
    top, plan = sample[0][0], ARTICLES[-1]
    far, near = top.compared_with(plan, 0.5), top.compared_with(plan, 0.9)
    assert (far.status, far.similarity, far.article) == (Coverage.MISSING, 0.5, top.article)
    assert near.status is Coverage.WEAK and near.article == plan and near.score < top.score
    assert near.share == Profile.of(plan).coverage(top.weights)[0] < 0.35  # The measured share, not the limit.
    covered = next(t for t in sample[0] if t.status is Coverage.COVERED)
    assert covered.compared_with(plan, 0.9).article == covered.article


def test_stems_join_word_forms() -> None:
    assert stem("imports") == stem("importing") == stem("import")


def test_tickets_of_common_words_only_do_not_crash() -> None:
    topics, loose = find_topics([Doc("1", "help", "please"), Doc("2", "help", "please")], [Doc("a", "x", "y")])
    assert topics == [] and len(loose) == 2


@pytest.mark.parametrize("data", [
    b"a,b\n1,2\n", b"id,subject\n", b"id,subject\n1,x\n1,y\n", b"\xff\xfe\x00", b"", b"id,subject\n1,a\x00b\n",
    b"id,subject\n1," + b"x" * 1001, b"id,subject\n1," + b"x" * 200_000,
    b"subject\n" + b"x\n" * (MAX_DOCS + 1),
])
def test_bad_csv(data: bytes) -> None:
    with pytest.raises(InvalidInput):
        read_csv(data, "tickets")


def test_csv_ids_come_only_from_the_id_column() -> None:
    """Spreadsheet exports often start with an unnamed row number."""
    assert [d.id for d in read_csv(b",Subject\n7,printer\n7,paper\n", "tickets")] == ["T1", "T2"]


def outline() -> Outline:
    return Outline.model_validate({
        "title": "Set up single sign-on",
        "questions": [
            {"question": "Okta?", "ticket_id": "H-001", "quote": "single sign-on with Okta"},
            {"question": "Invented", "ticket_id": "H-001", "quote": "we pay for LDAP support"},
            {"question": "Wrong ticket", "ticket_id": "H-999", "quote": "single sign-on with Okta"},
        ],
        "sections": [{"heading": "Limits", "points": ["Explain the 250 user limit", "Explain metadata"]}],
        "facts_to_confirm": ["Which providers work"],
    })


def test_outline_quotes_and_numbers_are_checked(sample: tuple[list[Topic], list[Doc]]) -> None:
    result = check(outline(), sample[0][0].tickets, None)
    assert [q.question for q in result.questions] == ["Okta?"]
    assert len(result.rejected) == 2 and len(result.warnings) == 1 and "250" in result.warnings[0]
    assert "## Failed checks" in to_markdown(result) and isinstance(result, CheckedOutline)


def test_a_ticket_id_does_not_vouch_for_a_number() -> None:
    tickets = [Doc("250", "single sign-on with Okta", "")]
    assert check(outline(), tickets, None).warnings
    assert not check(outline(), [Doc("1", "250 users need single sign-on", "")], None).warnings


def test_the_prompt_is_bounded() -> None:
    assert len(build_prompt([Doc("1", "", "x" * 90_000)] * 25, Doc("a", "", "y" * 90_000))) < 70_000


def test_search_merges_words_and_meaning() -> None:
    hits = search_articles("reset password", ARTICLES, {"A-7": 0.8, "A-1": 0.7, "gone": 0.6})
    assert hits[0].article_id == "A-1" and {h.article_id for h in hits} >= {"A-7"}
    assert search_articles("reset password", ARTICLES, {})[0].similarity is None
