"""The whole search loop with a pretend web and a pretend model."""

import asyncio
import re

import pytest
from test_clean import FakeSearch, make_ctx

from elara_agent import llm, openrouter, runs
from elara_agent.graph import run_search
from elara_agent.schemas import FitScores, FoundCompanies, FoundFacts, QueryPlan, QuickFits, SortedPages
from elara_agent.tools.crawler import Page
from elara_agent.tools.search import Result


class Web(FakeSearch):
    """Each search finds one new list page naming three companies: shoe makers, except every third."""

    async def search(self, query, max_results=10):
        self.asked.append(query)
        n = len(self.asked)
        return [Result(f"https://list{n}.org/members", f"List {n}", "")]


class FakeCrawler:
    def __init__(self, limit=1000):
        self.pages, self.page_limit = 0, limit

    @property
    def spent(self):
        return self.pages >= self.page_limit

    async def fetch(self, url):
        if self.spent:
            return Page(url=url, error="limit")
        self.pages += 1
        if m := re.match(r"https://list(\d+)\.org", url):
            n = int(m[1])
            return Page(url=url, text=" ".join(f"Brand{n}x{i} brand{n}x{i}.com" for i in range(3)))
        if "/contact" in url:
            return Page(url=url, text="x", phones=["+39 1"], emails=["privacy@x.com", "info@" + url.split("/")[2]])
        return Page(url=url, text="Homepage of " + url, contact_url=url + "/contact", phones=["+39 2"])


class Model:
    """Answers each step. `fail` maps a purpose to an error raised the first time it is asked."""

    def __init__(self, fail=None, keep=True):
        self.fail, self.keep, self.calls, self.plans = fail or {}, keep, [], 0

    async def parse(self, conn, *, output, user, purpose, run, **kw):
        self.calls.append(purpose)
        llm._save_call(conn, "", run, purpose, "m", 1, 1, 0, 0, 0.01)
        if purpose in self.fail:
            raise self.fail.pop(purpose)
        if output is QueryPlan:
            self.plans += 1
            return QueryPlan(queries=[{"text": f"q{self.plans}-{i}", "style": "directory"} for i in range(6)])
        if output is SortedPages:
            return SortedPages(pages=[{"id": int(i), "page_type": "list", "company_name": ""} for i in re.findall(r'<result id="(\d+)"', user)])
        if output is FoundCompanies:
            out = [{"page_id": 0, "name": "Invented Brand", "website": "invented.com", "country": ""}]
            for pid, body in re.findall(r'<page id="(\d+)"[^>]*>\n(.*?)\n</page>', user, re.S):
                out += [{"page_id": int(pid), "name": n, "website": f"{n.lower()}.com", "country": "Italy"} for n in re.findall(r"Brand\w+", body)]
            return FoundCompanies(companies=out)
        if output is FoundFacts:
            ids = re.findall(r'<page id="(\d+)"', user)
            return FoundFacts(facts=[
                *({"page_id": int(i), "field": "products", "value": "Shoes", "quote": "Homepage of https"} for i in ids),
                {"page_id": 0, "field": "size", "value": "500 staff", "quote": "we employ 500 people in Italy"}])
        if output is FitScores:
            return FitScores(companies=[{"id": int(i), "score": 180, "reasons": ["Makes shoes."], "evidence": [0, 99]}
                                        for i in re.findall(r'<company id="(\d+)"', user)])
        return QuickFits(companies=[
            {"id": int(i), "keep": self.keep and not name.endswith("2"), "reason": "makes shoes", "name": name, "country": "Italy"}
            for i, name in re.findall(r'<homepage id="(\d+)" company="([^"]+)"', user)])


@pytest.fixture
def go(conn, tmp_path, monkeypatch):
    def run(model, target=10, limit=1000, ctx=None, resume=False):
        monkeypatch.setattr(llm, "parse", model.parse)
        ctx = ctx or make_ctx(conn, search=Web())
        ctx.target, ctx.crawler = target, FakeCrawler(limit)
        steps = []

        async def on_step(label, note):
            if note:
                steps.append(f"{label}: {note}")

        return ctx, asyncio.run(run_search(ctx, on_step, tmp_path / "cp.db", resume)), steps

    return run


def test_finds_exactly_the_number_wanted(go, conn):
    ctx, out, steps = go(Model())
    assert all(r["phone"] == "+39 1" and r["email"] == "info@" + r["domain"] for r in runs.kept(conn, ctx.run))
    for r in runs.kept(conn, ctx.run):
        assert r["score"] == 100  # held to 0 to 100
        assert [(f["field"], f["source_url"]) for f in runs.facts(conn, r["id"])] == [("products", "https://" + r["domain"])]
    kept = [r["name"] for r in runs.kept(conn, ctx.run)]
    assert out.finished and "number of leads" in out.reason and len(kept) == len(set(kept)) == 10
    assert not any(n.endswith("2") for n in kept) and "Invented Brand" not in kept
    row = conn.execute("SELECT * FROM runs").fetchone()
    assert row["leads_kept"] == 10 and row["finished_at"] and row["claude_cost"] > 0
    assert conn.execute("SELECT SUM(leads_kept) FROM queries").fetchone()[0] == 10
    assert runs.unfinished(conn) is None and steps


def test_plans_again_when_searches_run_out(go):
    model = Model()
    _, out, _ = go(model, target=20)
    assert out.finished and model.plans > 1


def test_stops_at_the_page_limit(go):
    _, out, _ = go(Model(), target=500, limit=30)
    assert out.finished and "page limit" in out.reason


def test_stops_at_the_cost_limit(go, monkeypatch):
    monkeypatch.setattr(llm.settings, "run_cost_limit_usd", 0.05)
    model = Model()
    _, out, _ = go(model, target=500)
    assert out.finished and "cost limit" in out.reason and len(model.calls) == 5


def test_gives_up_when_nothing_fits(go):
    model = Model(keep=False)
    _, out, _ = go(model)
    assert out.finished and "no more companies" in out.reason and model.plans == 2


def test_one_bad_answer_is_skipped(go):
    _, out, _ = go(Model(fail={"extract_companies": ValueError("bad json")}))
    assert out.finished and "number of leads" in out.reason


def test_a_daily_limit_pauses_and_the_run_continues_later(go, conn):
    model = Model(fail={"quick_fit": openrouter.AccountProblem("50 a day")})
    ctx, out, _ = go(model)
    assert not out.finished and "50 a day" in out.reason and runs.unfinished(conn)["id"] == ctx.run
    searches, plans = len(ctx.search.asked), model.plans
    _, out, steps = go(model, target=5, ctx=ctx, resume=True)
    assert out.finished and len(runs.kept(conn, ctx.run)) == 5
    assert steps[0].startswith("Checking homepages")  # carried on where it paused
    assert (len(ctx.search.asked), model.plans) == (searches, plans)


def test_a_pause_while_scoring_keeps_the_facts(go, conn):
    model = Model(fail={"score_fit": openrouter.AccountProblem("50 a day")})
    ctx, out, _ = go(model, target=4)
    assert not out.finished and all(r["score"] is None for r in runs.kept(conn, ctx.run))
    read = model.calls.count("enrich")
    _, out, steps = go(model, target=4, ctx=ctx, resume=True)
    assert out.finished and "number of leads" in out.reason
    assert all(r["score"] == 100 for r in runs.kept(conn, ctx.run))
    assert model.calls.count("enrich") == read == 2 and len(steps) == 1


def test_a_lost_answer_leaves_leads_unscored_not_lost(go, conn):
    ctx, out, _ = go(Model(fail={"score_fit": ValueError("bad json")}), target=3)
    assert out.finished and [r["score"] for r in runs.kept(conn, ctx.run)] == [None] * 3
