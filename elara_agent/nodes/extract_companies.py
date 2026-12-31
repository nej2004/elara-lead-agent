"""Pull company names and websites out of list pages (R6)."""

from __future__ import annotations

from ..domains import company_domain, squash
from ..schemas import FoundCompanies
from .common import UNTRUSTED, Context, State

MAX_CHARS = 60_000  # page text per model call
MAX_PER_CALL = 60

SYSTEM = f"""You read web pages and list the companies on them that could be buyers in the brief.

- Only companies the page itself names. Never add one from memory.
- website: the company's own site if the page shows or links to it. Never guess it, and never give the address of
  the page you are reading or of a profile page on the same site. Leave it empty if you don't see it.
- Leave out companies that clearly don't fit, the site's own publisher, sponsors, and anything the brief excludes.
- At most {MAX_PER_CALL} companies in total, best matches first.
{UNTRUSTED}"""


def _pack(pages: list[dict]) -> list[list[dict]]:
    packs, size = [[]], 0
    for p in pages:
        if packs[-1] and size + len(p["text"]) > MAX_CHARS:
            packs.append([])
            size = 0
        packs[-1].append(p)
        size += len(p["text"])
    return [p for p in packs if p]


async def extract_companies(ctx: Context, state: State) -> dict:
    found = list(state.get("candidates", []))
    before = len(found)
    for pack in _pack(state.get("page_texts", [])):
        body = "\n\n".join(f'<page id="{i}" url="{p["url"]}">\n{p["text"]}\n</page>' for i, p in enumerate(pack))
        out = await ctx.ask(FoundCompanies, SYSTEM, f"{ctx.brief_text()}\n\n{body}", "extract_companies")
        for c in out.companies[:MAX_PER_CALL] if out else []:
            if not 0 <= c.page_id < len(pack):
                continue
            page = pack[c.page_id]
            # The page must really name the company, and really show the website.
            if not squash(c.name) or squash(c.name) not in squash(page["text"]):
                continue
            domain = company_domain(c.website)
            if domain and (domain not in page["text"].lower() or domain == company_domain(page["url"])):
                domain = ""
            found.append({"name": c.name.strip(), "domain": domain, "country": c.country,
                          "source_url": page["url"], "query": page["query"]})
    return {"page_texts": [], "candidates": found, "note": f"Found {len(found) - before} company names on the lists."}
