"""Read each homepage and keep or drop the company, with one reason (R7)."""

from __future__ import annotations

import asyncio

from .. import runs
from ..schemas import QuickFits
from ..tools.crawler import Page, plain
from .common import UNTRUSTED, Context, State, batches
from .contacts import save_contacts

PER_CALL = 8
MAX_PER_ROUND = 24
MAX_CHARS = 3_000  # of each homepage

SYSTEM = f"""You decide from a company's homepage whether it is worth keeping as a sales lead for the brief.

Keep it if the homepage shows it is the kind of buyer the brief wants: right products, right kind of company, and in
a wanted country. Homepages rarely say what a company buys or how big it is, so don't drop a company only because
that is not stated. Drop it if:
- it is another kind of company, such as a shop selling other companies' brands, a publisher or a supplier, unless
  the brief wants that kind
- it clearly breaks something in the brief, such as country, size or what to leave out
- the page isn't a real company site, for example a parked or for-sale domain

Give one short, specific reason from the page. Return every id once.
{UNTRUSTED}"""


async def _homepage(ctx: Context, domain: str) -> Page:
    page = await ctx.crawler.fetch(f"https://{domain}")
    if page.error.startswith(("the site doesn't exist", "could not be read")):
        page = await ctx.crawler.fetch(f"https://www.{domain}")
    return page


async def quick_fit(ctx: Context, state: State) -> dict:
    done = runs.judged(ctx.conn, ctx.run)  # judged before a pause
    ready = [c for c in state.get("candidates", []) if c["domain"] and c["domain"] not in done]
    size = min(MAX_PER_ROUND, max(PER_CALL, 2 * ctx.missing))
    now, later = ready[:size], ready[size:] + [c for c in state.get("candidates", []) if not c["domain"]]
    kept_names, dropped, dead = [], 0, 0

    for batch in batches(now, PER_CALL):
        if ctx.missing == 0:
            break
        pages = await asyncio.gather(*(_homepage(ctx, c["domain"]) for c in batch))
        alive = [(c, p) for c, p in zip(batch, pages) if not p.error]
        dead += len(batch) - len(alive)
        if not alive:
            continue
        body = "\n\n".join(
            f'<homepage id="{i}" company="{c["name"]}" url="{p.url}">\n{p.title}\n{plain(p.text)[:MAX_CHARS]}\n</homepage>'
            for i, (c, p) in enumerate(alive)
        )
        out = await ctx.ask(QuickFits, SYSTEM, f"{ctx.brief_text()}\n\n{body}", "quick_fit")
        keepers = []
        for v in out.companies if out else []:
            if not 0 <= v.id < len(alive) or ctx.missing == 0:
                continue
            c = alive[v.id][0]
            if c["domain"] in done:
                continue
            done.add(c["domain"])
            found = {**c, "name": v.name.strip() or c["name"], "country": v.country.strip() or c["country"]}
            runs.save_company(ctx.conn, ctx.client, ctx.run, found, v.keep, v.reason.strip())
            if v.keep:
                kept_names.append(found["name"])
                keepers.append((c["domain"], alive[v.id][1]))
            else:
                dropped += 1
        await asyncio.gather(*(save_contacts(ctx, domain, home) for domain, home in keepers))

    note = f"Kept {len(kept_names)}" + (f" ({', '.join(kept_names)})" if kept_names else "") + f", dropped {dropped}"
    if dead:
        note += f", could not read {dead}"
    return {"candidates": later, "note": f"{note}. {ctx.kept} of {ctx.target} leads so far."}
