"""Web search. Uses ddgs, which needs no key. Another engine, such as SearXNG, only
has to offer the same `search(query, max_results)` coroutine."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

log = logging.getLogger("elara")


@dataclass
class Result:
    url: str
    title: str
    snippet: str


class DdgsSearch:
    def __init__(self, gap: float = 1.5):
        self.gap = gap  # seconds between searches
        self._last = 0.0

    async def search(self, query: str, max_results: int = 10) -> list[Result]:
        """Results for one query. A failed search is logged and gives none (R14).

        ddgs asks a few engines at a time and raises when none has results, so an empty search gets one more go.
        """
        rows: list[dict] = []
        for wait in (self.gap, 2 * self.gap):
            await asyncio.sleep(max(0.0, self._last + wait - time.monotonic()))
            try:
                rows = await asyncio.to_thread(self._run, query, max_results)
            except Exception as exc:
                log.warning("Search failed for %r: %s", query, exc)
            self._last = time.monotonic()
            if rows:
                break
        return [
            Result(r["href"], r.get("title") or "", r.get("body") or "")
            for r in rows
            if str(r.get("href", "")).startswith(("http://", "https://"))
        ]

    @staticmethod
    def _run(query: str, max_results: int) -> list[dict]:
        from ddgs import DDGS

        return DDGS(timeout=10).text(query, max_results=max_results)
