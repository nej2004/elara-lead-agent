"""Cleaning a found list, and which earlier companies count as already found."""

import asyncio

import pytest
from test_brief import make_brief

from elara_agent import memory, runs
from elara_agent.domains import company_domain, is_blocked_host, squash
from elara_agent.nodes.clean import clean, is_excluded, matches_site
from elara_agent.nodes.common import Context
from elara_agent.tools.search import Result


class FakeSearch:
    def __init__(self, answers=None):
        self.answers = answers or {}
        self.asked = []

    async def search(self, query, max_results=10):
        self.asked.append(query)
        return [Result(u, "", "") for name, urls in self.answers.items() if name in query for u in urls]


def make_ctx(conn, client="Pakkar", search=None, **brief):
    cid = memory.get_or_create_client(conn, client)
    b = make_brief(client_name=client, **brief)
    run = runs.start(conn, cid, memory.save_brief(conn, cid, b, True))
    return Context(conn=conn, client=cid, run=run, brief=b, target=10, search=search or FakeSearch(), crawler=None)


def found(name, domain=""):
    return {"name": name, "domain": domain, "country": "", "source_url": "https://list.example", "query": None}


def run_clean(ctx, *companies, **state):
    return asyncio.run(clean(ctx, {"candidates": list(companies), **state}))


def names(out):
    return [c["name"] for c in out["candidates"]]


def test_removes_duplicates_excluded_and_known(conn):
    ctx = make_ctx(conn, exclude=["Gucci", "retailers"])
    memory.add_known_companies(conn, ctx.client, [{"name": "Known One", "domain": "known.example"},
                                                  {"name": "Name Only", "domain": "name:name only"}], "upload")
    out = run_clean(ctx, found("Alpha", "alpha.com"), found("Alpha S.r.l.", "alpha.it"), found("Beta", "alpha.com"),
                    found("GUCCI", "gucci.com"), found("Known One", "known.example"), found("Name Only", "nameonly.com"))
    assert names(out) == ["Alpha"]
    assert len(out["known_found"]) == 2


def test_missing_website_is_looked_up_and_must_match_the_name(conn):
    search = FakeSearch({"Fratelli Rossetti": ["https://www.linkedin.com/x", "https://news.example/a",
                                               "https://www.fratellirossetti.com/en"], "Ghost": ["https://other.com"]})
    out = run_clean(make_ctx(conn, search=search), found("Fratelli Rossetti"), found("Ghost Shoes"))
    assert [c["domain"] for c in out["candidates"]] == ["fratellirossetti.com"]


def test_companies_from_earlier_searches_are_not_offered_again(conn):
    first = make_ctx(conn)
    runs.save_company(conn, first.client, first.run, found("Kept", "kept.com"), True, "")
    runs.save_company(conn, first.client, first.run, found("Dropped", "dropped.com"), False, "")
    again = [found("Kept", "kept.com"), found("Dropped", "dropped.com"), found("New", "new.com")]
    assert names(run_clean(make_ctx(conn), *again)) == ["New"]
    # Under a different brief, a dropped company gets a second look.
    assert names(run_clean(make_ctx(conn, products=["bags"]), *again)) == ["Dropped", "New"]


def test_requests_without_a_client_do_not_hide_each_others_leads(conn):
    first = make_ctx(conn, client=memory.NO_CLIENT)
    runs.save_company(conn, first.client, first.run, found("Kept", "kept.com"), True, "")
    assert names(run_clean(make_ctx(conn, client=memory.NO_CLIENT), found("Kept", "kept.com"))) == ["Kept"]


def test_a_verdict_never_overwrites_an_uploaded_lead(conn):
    ctx = make_ctx(conn)
    memory.add_known_companies(conn, ctx.client, [{"name": "K", "domain": "k.com"}], "upload")
    runs.save_company(conn, ctx.client, ctx.run, found("K", "k.com"), True, "")
    assert runs.kept(conn, ctx.run) == []


@pytest.mark.parametrize("value, expected", [("https://shop.velasca.com/x", "velasca.com"), ("https://en.co.uk", "en.co.uk"),
                                             ("https://brand.co.uk", "brand.co.uk"), ("", "")])
def test_company_domain(value, expected):
    assert company_domain(value) == expected


def test_name_helpers():
    assert squash("Hermès S.A.") == "hermes"
    assert matches_site("Tod's", "tods.com") and not matches_site("Ghost Shoes", "other.com")
    assert is_excluded("Gucci", "gucci.com", ["Gucci"]) and not is_excluded("Retail Co", "retail.com", ["retailers"])
    assert is_blocked_host("it.linkedin.com") and is_blocked_host("www.amazon.co.uk")
    assert not is_blocked_host("notlinkedin.com")
