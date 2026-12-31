"""The search as a LangGraph graph that loops until it has enough leads or hits a limit (R7).

plan_queries -> search -> sort_pages -> crawl_lists -> extract_companies -> clean -> quick_fit -> decide
decide -> quick_fit while enough found companies wait to be checked, -> search while planned searches are left,
          -> plan_queries when they run out, -> enrich when the search is over
enrich -> enrich until every kept company is read, -> score_fit -> end

After each step LangGraph saves the state, so a stopped or paused run continues from its last finished step.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from . import runs
from .nodes.clean import clean
from .nodes.common import Context, PauseRun, State, StopRun
from .nodes.crawl_lists import crawl_lists
from .nodes.enrich import MAX_PAGES, enrich
from .nodes.extract_companies import extract_companies
from .nodes.plan_queries import plan_queries
from .nodes.quick_fit import quick_fit
from .nodes.score_fit import score_fit
from .nodes.search import search
from .nodes.sort_pages import sort_pages

log = logging.getLogger("elara")

STEPS = {
    "plan_queries": (plan_queries, "Planning searches"),
    "search": (search, "Searching the web"),
    "sort_pages": (sort_pages, "Sorting the results"),
    "crawl_lists": (crawl_lists, "Reading company lists"),
    "extract_companies": (extract_companies, "Pulling out companies"),
    "clean": (clean, "Cleaning the list"),
    "quick_fit": (quick_fit, "Checking homepages"),
}
AFTER = {
    "enrich": (enrich, "Reading about the leads"),
    "score_fit": (score_fit, "Scoring the leads"),
}
MAX_PLANS = 6
OnStep = Callable[[str, str | None], Awaitable[None]]  # (label, note); note is None when the step starts


@dataclass
class Outcome:
    reason: str
    finished: bool  # False: it can be continued
    known_found: int


def _enough_waiting(ctx: Context, state: State) -> bool:
    return sum(1 for c in state.get("candidates", []) if c["domain"]) >= max(1, ctx.missing)


def _next(ctx: Context, state: State) -> str:
    if _enough_waiting(ctx, state):
        return "quick_fit"
    return "search" if state.get("queries") else "plan_queries"


async def decide(ctx: Context, state: State) -> dict:
    """Go on, or stop and say why."""
    if ctx.missing == 0:
        return {"stop": "it has the number of leads wanted"}
    limit = ctx.crawler.page_limit
    if ctx.crawler.pages >= limit - min(limit // 2, MAX_PAGES * ctx.kept):  # keep enough pages to read about them
        return {"stop": f"the run's page limit was reached ({limit} pages, part of them kept for reading about the leads)"}
    if not state.get("queries") and not _enough_waiting(ctx, state):
        history = state.get("kept_at_plan", [])
        if len(history) >= 2 and history[-2] == ctx.kept:  # two whole plans without one new lead
            return {"stop": "two rounds of new searches found no more companies that fit"}
        if state.get("plans", 0) >= MAX_PLANS:
            return {"stop": f"{MAX_PLANS} rounds of planning were used up"}
    return {"stop": ""}


def build(ctx: Context, saver, on_step: OnStep):
    def step(fn, label):
        async def run(state: State) -> dict:
            ctx.crawler.pages = max(ctx.crawler.pages, state.get("pages", 0))
            await on_step(label, None)
            out = await fn(ctx, state)
            await on_step(label, out["note"])
            return {**out, "pages": ctx.crawler.pages}

        return run

    g = StateGraph(State)
    names = list(STEPS)
    for name, (fn, label) in {**STEPS, **AFTER}.items():
        g.add_node(name, step(fn, label))

    async def decide_node(state: State) -> dict:
        # Chosen here, not in the edge: LangGraph runs edges in another thread, where the database can't be used.
        out = await decide(ctx, state)
        after = "enrich" if ctx.kept else END
        return {**out, "go": after if out["stop"] else _next(ctx, state)}

    g.add_node("decide", decide_node)
    g.add_edge(START, names[0])
    for a, b in zip(names, [*names[1:], "decide"]):
        g.add_edge(a, b)
    g.add_conditional_edges("decide", lambda state: state["go"], [END, "quick_fit", "search", "plan_queries", "enrich"])
    g.add_conditional_edges("enrich", lambda state: state["go"], ["enrich", "score_fit"])
    g.add_edge("score_fit", END)
    return g.compile(checkpointer=saver)


async def run_search(ctx: Context, on_step: OnStep, checkpoints: Path, resume: bool = False) -> Outcome:
    """Run, or continue, a search. Kept companies are in the database as soon as they are judged."""
    config = {"configurable": {"thread_id": f"run-{ctx.run}"}, "recursion_limit": 1000}
    checkpoints.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(checkpoints)) as saver:
        graph = build(ctx, saver, on_step)
        resume = resume and bool((await graph.aget_state(config)).next)
        finished = True
        try:
            reason = (await graph.ainvoke(None if resume else {"stop": ""}, config))["stop"]
        except StopRun as exc:
            reason = str(exc)
        except PauseRun as exc:
            reason, finished = str(exc), False
        except asyncio.CancelledError:
            runs.note_progress(ctx.conn, ctx.run, "stopped by the person", finished=False)
            raise
        except Exception as exc:
            log.exception("Search run %s failed", ctx.run)
            reason, finished = f"something went wrong ({type(exc).__name__}: {str(exc)[:200]})", False
        known = len((await graph.aget_state(config)).values.get("known_found", []))
        runs.note_progress(ctx.conn, ctx.run, reason, finished)
        if finished:
            await saver.adelete_thread(config["configurable"]["thread_id"])
    return Outcome(reason, finished, known)
