"""Read list pages and the pages that follow them."""

from __future__ import annotations

import asyncio

from .common import Context, State

LISTS_PER_ROUND = 8
MAX_NEXT = 2  # further pages of one list
MAX_CHARS = 30_000  # per page


async def _read(ctx: Context, page: dict) -> list[dict]:
    out, url, seen = [], page["url"], set()
    while url and url not in seen and len(out) <= MAX_NEXT:
        seen.add(url)
        got = await ctx.crawler.fetch(url)
        if got.error:
            break
        out.append({"url": got.url, "text": got.text[:MAX_CHARS], "query": page["query"]})
        url = got.next_url
    return out


async def crawl_lists(ctx: Context, state: State) -> dict:
    todo = state.get("list_pages", [])[:LISTS_PER_ROUND]
    read = await asyncio.gather(*(_read(ctx, p) for p in todo))
    texts = [t for pages in read for t in pages]
    failed = sum(1 for pages in read if not pages)
    note = f"Read {len(texts)} pages from {len(todo) - failed} lists."
    if failed:
        note += f" Skipped {failed} that can't or mustn't be read."
    return {"list_pages": [], "page_texts": texts, "note": note}
