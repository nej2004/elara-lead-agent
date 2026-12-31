"""Sort search results: a page that lists many companies, one company's own site, or not useful."""

from __future__ import annotations

from ..domains import company_domain
from ..schemas import SortedPages
from .common import UNTRUSTED, Context, State, batches

SYSTEM = f"""You sort web search results for a sales-lead search. For each result choose:

- list: the page probably names several companies that could fit the brief (exhibitor or member list, directory,
  ranking, brand roundup, multi-brand article)
- company: the page belongs to one company that could itself be a buyer in the brief
- skip: anything else, such as news, jobs, courses, forums, market reports for sale, or companies that clearly
  don't fit

Judge from the address, title and snippet. Return every id once.
{UNTRUSTED}"""


async def sort_pages(ctx: Context, state: State) -> dict:
    lists, companies = [], list(state.get("candidates", []))
    skipped = 0
    results = state.get("results", [])
    for batch in batches(results, 40):
        listing = "\n".join(
            f'<result id="{i}">\n{r["url"]}\n{r["title"][:150]}\n{r["snippet"][:250]}\n</result>'
            for i, r in enumerate(batch)
        )
        out = await ctx.ask(SortedPages, SYSTEM, f"{ctx.brief_text()}\n\n{listing}", "sort_pages")
        types = {p.id: p for p in out.pages} if out else {}
        for i, r in enumerate(batch):
            kind = types[i].page_type if i in types else "skip"
            if kind == "list":
                lists.append({"url": r["url"], "query": r["query"]})
            elif kind == "company":
                companies.append({"name": types[i].company_name or r["title"], "domain": company_domain(r["url"]),
                                  "country": "", "source_url": r["url"], "query": r["query"]})
            else:
                skipped += 1
            ctx.conn.execute("INSERT INTO sources (run, query, url, page_type) VALUES (?, ?, ?, ?)",
                             (ctx.run, r["query"], r["url"], kind))
        ctx.conn.commit()
    return {
        "results": [],
        "list_pages": lists,
        "candidates": companies,
        "note": f"{len(lists)} pages list companies, {len(results) - len(lists) - skipped} are company sites, "
                f"{skipped} are not useful.",
    }
