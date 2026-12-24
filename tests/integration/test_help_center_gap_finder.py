import asyncio
from typing import Any

import httpx
import pytest

from foundation.domain.errors import Unavailable
from foundation.infrastructure.jobs import MAX_ATTEMPTS
from products.help_center_gap_finder.application import analyses
from tests.conftest import World
from tests.people import add_colleague

pytestmark = [pytest.mark.anyio, pytest.mark.integration]
BASE = "/api/v1/help-center-gap-finder"
TABLES = ("analyses", "articles", "topics", "tickets", "searches")
OUTLINE = {
    "title": "Set up single sign-on",
    "questions": [
        {"question": "How do I use Okta?", "ticket_id": "H-001", "quote": "single sign-on with Okta"},
        {"question": "Invented", "ticket_id": "H-001", "quote": "we pay for LDAP support"},
    ],
    "sections": [{"heading": "Limits", "points": ["Explain the 250 user limit"]}],
    "facts_to_confirm": ["Which providers work"],
}


class BrokenEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise OSError("model file is missing")


def break_embeddings(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(world.services.embedder), "embed", BrokenEmbedder.embed)


async def analysed(world: World, client: httpx.AsyncClient) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    made = await client.post(f"{BASE}/analyses/sample")
    assert made.status_code == 202 and made.json()["status"] == "working"
    await world.work()
    url = f"{BASE}/analyses/{made.json()['id']}"
    return (await client.get(url)).json(), (await client.get(f"{url}/topics")).json()


async def test_from_files_to_a_planned_article(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    analysis, topics = await analysed(world, client)
    assert (analysis["status"], analysis["notice"]) == ("ready", None)
    assert analysis["topic_count"] == len(topics) == 6 and analysis["created_by"] == "sam@example.com"
    assert sum(t["ticket_count"] for t in topics) + analysis["unclustered_count"] == 32
    assert topics[0]["status"] == "missing" and topics[0]["similarity"] is not None
    assert [t["score"] for t in topics] == sorted((t["score"] for t in topics), reverse=True)
    url = f"{BASE}/topics/{topics[0]['id']}"
    tickets = (await client.get(f"{url}/tickets")).json()
    assert len(tickets) == 7 and tickets[0]["title"] == topics[0]["name"]
    loose = (await client.get(f"{BASE}/analyses/{analysis['id']}/unclustered")).json()
    assert "H-014" in {t["id"] for t in loose}

    world.model.answers = [OUTLINE]
    started = await client.post(f"{url}/outline")
    assert started.status_code == 202 and started.json()["drafting"]
    assert (await client.post(f"{url}/outline")).status_code == 409
    await world.work()
    topic = (await client.get(url)).json()
    assert not topic["drafting"] and topic["outline_by"] == "sam@example.com"
    assert [q["question"] for q in topic["outline"]["questions"]] == ["How do I use Okta?"]
    assert len(topic["outline"]["rejected"]) == 1 and "250" in topic["outline"]["warnings"][0]
    assert "## Failed checks" in topic["outline"]["markdown"]


async def test_only_one_person_can_take_a_topic(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    _, topics = await analysed(world, client)
    url = f"{BASE}/topics/{topics[0]['id']}"
    change = {"expected": "open", "state": "planned"}
    answers = await asyncio.gather(*(client.patch(url, json=change) for _ in range(5)))
    assert sorted(r.status_code for r in answers) == [200, 409, 409, 409, 409]
    assert (await client.get(url)).json()["state_by"] == "sam@example.com"


async def test_without_ai_the_gaps_still_work_and_an_earlier_outline_stays(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    _, topics = await analysed(world, client)
    url = f"{BASE}/topics/{topics[0]['id']}"
    await client.post(f"{url}/outline")
    await world.work()
    topic = (await client.get(url)).json()
    assert topic["outline"] is None and "not switched on" in topic["outline_error"]
    for answer in (OUTLINE, Unavailable("The AI service is busy.")):
        world.model.answers = [answer]
        await client.post(f"{url}/outline")
        await world.work()
    topic = (await client.get(url)).json()
    assert topic["outline"]["title"] == OUTLINE["title"] and topic["outline_error"] == "The AI service is busy."


async def test_search_and_its_history_limit(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    analysis, _ = await analysed(world, client)
    url = f"{BASE}/analyses/{analysis['id']}/searches"
    first = await client.post(url, json={"query": "reset password"})
    assert first.status_code == 202 and first.json()["status"] == "working"
    await world.work()
    found = (await client.get(f"{BASE}/searches/{first.json()['id']}")).json()
    assert found["status"] == "ready" and found["results"][0]["article_id"] == "A-1"
    assert found["results"][0]["similarity"] is not None
    for _ in range(20):
        await client.post(url, json={"query": "invoice"})
    assert (await client.get(f"{BASE}/searches/{first.json()['id']}")).status_code == 404
    await world.work()


async def test_keywords_still_work_when_embeddings_fail(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    break_embeddings(world, monkeypatch)
    analysis, topics = await analysed(world, client)
    assert analysis["status"] == "ready" and "keywords only" in analysis["notice"]
    assert topics[0]["similarity"] is None and len(topics) == 6
    search = await client.post(f"{BASE}/analyses/{analysis['id']}/searches", json={"query": "reset password"})
    await world.work()
    found = (await client.get(f"{BASE}/searches/{search.json()['id']}")).json()
    assert found["results"][0]["article_id"] == "A-1" and "keywords only" in found["notice"]


async def test_customers_cannot_reach_each_other(world: World) -> None:
    ann, bob = await world.sign_up("ann@example.com", "A"), await world.sign_up("bob@example.com", "B")
    analysis, topics = await analysed(world, ann)
    one, topic = f"{BASE}/analyses/{analysis['id']}", f"{BASE}/topics/{topics[0]['id']}"
    search = (await ann.post(f"{one}/searches", json={"query": "invoice"})).json()
    attempts = [
        bob.get(one), bob.delete(one), bob.get(f"{one}/topics"), bob.get(f"{one}/unclustered"),
        bob.post(f"{one}/searches", json={"query": "invoice"}), bob.get(f"{BASE}/searches/{search['id']}"),
        bob.get(topic), bob.get(f"{topic}/tickets"), bob.post(f"{topic}/outline"),
        bob.patch(topic, json={"expected": "open", "state": "planned"}),
    ]
    assert [r.status_code for r in await asyncio.gather(*attempts)] == [404] * len(attempts)
    assert (await bob.get(f"{BASE}/analyses")).json() == []


async def test_the_database_itself_separates_customers(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    analysis, _ = await analysed(world, client)
    await client.post(f"{BASE}/analyses/{analysis['id']}/searches", json={"query": "invoice"})
    async with world.services.database.transaction() as db:
        org = (await (await db.execute("SELECT id FROM organizations")).fetchone())["id"]
    for org_id, expected in ((None, False), (org, True)):
        async with world.services.database.transaction(org_id) as db:
            for table in TABLES:
                row = await (await db.execute(f"SELECT count(*) AS n FROM gap_finder_{table}")).fetchone()
                assert bool(row["n"]) is expected, table


async def test_plan_limits_stored_items_even_in_parallel(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    docs = [{"id": str(i), "title": f"printer jam {i}"} for i in range(200)]
    body = {"tickets": docs, "articles": docs[:1]}
    answers = await asyncio.gather(*(client.post(f"{BASE}/analyses", json=body) for _ in range(4)))
    assert sorted(r.status_code for r in answers) == [202, 202, 402, 402]
    first = (await client.get(f"{BASE}/analyses?limit=1")).json()
    second = (await client.get(f"{BASE}/analyses?limit=1&before={first[0]['id']}")).json()
    assert first[0]["id"] > second[0]["id"]
    assert (await client.delete(f"{BASE}/analyses/{first[0]['id']}")).status_code == 204
    assert (await client.post(f"{BASE}/analyses", json=body)).status_code == 202


async def test_bad_input(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    good = ("a.csv", b"id,title\n1,printer jam\n", "text/csv")
    for tickets in (b"a,b\n1,2\n", b"\xff\xfe\x00", b"id,subject\n1,a\n1,b\n"):
        files = {"tickets": ("t.csv", tickets, "text/csv"), "articles": good}
        assert (await client.post(f"{BASE}/analyses/csv", files=files)).status_code == 422
    doc = {"id": "1", "title": "printer jam"}
    for bad in ({**doc, "title": "a\x00b"}, {**doc, "title": " "}, {**doc, "id": "x" * 101}):
        body = {"tickets": [bad], "articles": [doc]}
        assert (await client.post(f"{BASE}/analyses", json=body)).status_code == 422
    made = await client.post(f"{BASE}/analyses/csv", data={"name": "May"}, files={"tickets": good, "articles": good})
    assert made.status_code == 202 and made.json()["name"] == "May"
    early = await client.post(f"{BASE}/analyses/{made.json()['id']}/searches", json={"query": "printer"})
    assert early.status_code == 409


async def test_a_job_that_keeps_failing_is_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    client = await world.sign_up("sam@example.com")
    _, topics = await analysed(world, client)
    url = f"{BASE}/topics/{topics[0]['id']}"
    world.model.answers = [RuntimeError("bug")] * MAX_ATTEMPTS
    await client.post(f"{url}/outline")

    def broken(*_: Any) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(analyses, "find_topics", broken)
    made = (await client.post(f"{BASE}/analyses/sample")).json()
    for _ in range(MAX_ATTEMPTS):
        await world.work()
        async with world.services.database.transaction() as db:
            await db.execute("UPDATE jobs SET run_at = now() WHERE failed_at IS NULL")
    topic = (await client.get(url)).json()
    assert not topic["drafting"] and "app failed" in topic["outline_error"]
    after = (await client.get(f"{BASE}/analyses/{made['id']}")).json()
    assert after["status"] == "failed" and "app failed" in after["error"]


async def test_a_failed_draft_does_not_change_whose_outline_is_shown(world: World) -> None:
    sam = await world.sign_up("sam@example.com")
    _, topics = await analysed(world, sam)
    url = f"{BASE}/topics/{topics[0]['id']}"
    ann = await add_colleague(world, sam, "ann@example.com")
    world.model.answers = [OUTLINE]
    await sam.post(f"{url}/outline")
    await world.work()
    await ann.post(f"{url}/outline")
    await world.work()
    topic = (await sam.get(url)).json()
    assert topic["outline_error"] and topic["outline_by"] == "sam@example.com"


async def test_a_search_without_a_match_says_so(world: World) -> None:
    client = await world.sign_up("sam@example.com")
    analysis, _ = await analysed(world, client)
    search = await client.post(f"{BASE}/analyses/{analysis['id']}/searches", json={"query": "canoe trips"})
    await world.work()
    found = (await client.get(f"{BASE}/searches/{search.json()['id']}")).json()
    assert found["results"] and "No article clearly matches" in found["notice"]
