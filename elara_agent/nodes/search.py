"""Run the next few planned searches."""

from __future__ import annotations

from urllib.parse import urlparse

from ..domains import is_blocked_host
from .common import Context, State

PER_ROUND = 5  # searches per round; the rest wait, so a run stops as soon as it has enough


async def search(ctx: Context, state: State) -> dict:
    now, later = state.get("queries", [])[:PER_ROUND], state.get("queries", [])[PER_ROUND:]
    seen = set(state.get("seen_urls", []))
    results = []
    for q in now:
        for r in await ctx.search.search(q["text"], 10):
            url = r.url.split("#")[0]
            if url in seen or is_blocked_host(urlparse(url).hostname or ""):
                continue
            seen.add(url)
            results.append({"url": url, "title": r.title, "snippet": r.snippet, "query": q["id"]})
    return {
        "queries": later,
        "asked": [*state.get("asked", []), *(q["text"] for q in now)],
        "results": results,
        "seen_urls": sorted(seen),
        "note": f"Ran {len(now)} searches and got {len(results)} new pages. Searches left: {len(later)}.",
    }
