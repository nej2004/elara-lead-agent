"""Read up to 5 pages of each kept company's site and collect facts, each with its source (R8).

A fact is stored only if the words it rests on are really on the page it names. Fields are loosely based on
firecrawl/fire-enrich; no code is reused.
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import urlparse

from .. import runs
from ..domains import company_domain
from ..schemas import FoundFacts
from ..tools.crawler import Page, plain
from .common import UNTRUSTED, Context, State

PER_ROUND = 3  # companies per model call; progress is saved after each round
MAX_PAGES = 5
MAX_CHARS = 4_000  # per page

# Pages worth reading, best first. One of each kind, then more of the first kinds.
_KINDS = [
    re.compile(p, re.I)
    for p in (
        r"about|company|azienda|chi-siamo|storia|history|story|heritage|who-we-are|(?:ue|u)ber-uns|unternehmen|"
        r"empresa|quienes|qui-sommes|a-propos|sobre",
        r"production|produzione|craft|artigian|made-in|factory|manufactur|material|leather|pell[ei]|quality|qualita|"
        r"sustainab|sostenib",
        r"wholesale|b2b|stockist|retailer|distribut|private-label|dealer",
        r"collection|collezion|product|prodott|catalog|kollektion|coleccion",
    )
]
_SKIP = re.compile(r"privacy|cookie|terms|policy|policies|login|account|cart|checkout|/blog|/news|career|gift", re.I)

SYSTEM = f"""You collect facts about companies from pages of their own websites, for a salesperson.

Fields:
- what_they_do: what kind of company it is, in one sentence
- products: what it makes or sells
- production: whether it makes its products itself, and where
- materials: materials it uses or buys that matter for what the client sells
- size: staff, shops, turnover or volumes, only as stated
- location: head office or factory address
- markets: countries, customers or sales channels
- other: anything else that matters for the brief

Rules:
- Only what the page says. Leave a field out if no page states it. Never guess and never use memory.
- value: one short sentence in English.
- quote: 5 to 25 words copied exactly from the page, in its own language, that show the fact.
- At most 8 facts per company, and at most one per field except other.
{UNTRUSTED}"""


def pick_pages(home: Page, domain: str, limit: int = MAX_PAGES - 1) -> list[str]:
    """The pages of this site most likely to describe the company."""
    ranked: list[list[str]] = [[] for _ in _KINDS]
    for link in sorted({u.split("#")[0].split("?")[0] for u in home.links}, key=lambda u: (len(u), u)):
        path = urlparse(link).path
        if len(path) < 2 or _SKIP.search(path) or company_domain(link) not in (domain, company_domain(home.url)):
            continue
        shop = re.search(r"/(collections?|products?)/", path)  # "leather jackets" is no page about materials
        for kind, pattern in zip(ranked, _KINDS):
            if pattern.search(path) and (not shop or pattern is _KINDS[-1]):
                kind.append(link)
                break
    picked = [kind.pop(0) for kind in ranked if kind]
    for kind in ranked[:2]:
        picked += kind
    return picked[:limit]


def page_texts(pages: list[Page]) -> list[str]:
    """Each page's own text first. Menus and footers, shared by all pages, are kept once, at the end of the homepage."""
    lines = [plain(p.text).splitlines() for p in pages]
    if len(pages) < 2:
        return ["\n".join(x)[:MAX_CHARS] for x in lines]
    home, others = lines[0], lines[1:]
    elsewhere, at_home = {x for o in others for x in o}, set(home)
    own = [x for x in home if x not in elsewhere]
    shared = [x for x in home if x in elsewhere]
    footer = "\n".join(shared)[-1_000:]  # addresses and company details sit in footers
    return ["\n".join(own)[: MAX_CHARS - 1_000] + "\n" + footer] + [
        "\n".join(x for x in o if x not in at_home)[:MAX_CHARS] for o in others
    ]


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def is_on_page(quote: str, text: str) -> bool:
    words = _words(quote)
    return len(words) >= 8 and f" {words} " in f" {_words(text)} "


async def _read(ctx: Context, domain: str) -> list[Page]:
    home = await ctx.crawler.fetch(f"https://{domain}")
    if home.error:
        home = await ctx.crawler.fetch(f"https://www.{domain}")
    if home.error:
        return []
    others = await asyncio.gather(*(ctx.crawler.fetch(u) for u in pick_pages(home, domain)))
    pages, seen = [], set()
    for page in (home, *others):
        if not page.error and page.url not in seen:
            seen.add(page.url)
            pages.append(page)
    return pages


async def enrich(ctx: Context, state: State) -> dict:
    done = set(state.get("enriched", []))
    todo = [c for c in runs.kept(ctx.conn, ctx.run) if c["id"] not in done]
    now = todo[:PER_ROUND]
    sites = await asyncio.gather(*(_read(ctx, c["domain"]) for c in now))
    pages = [(c, p, t) for c, site in zip(now, sites) for p, t in zip(site, page_texts(site))]
    saved = 0
    if pages:
        body = "\n\n".join(
            f'<page id="{i}" company="{c["name"]}" url="{p.url}">\n{p.title}\n{t}\n</page>'
            for i, (c, p, t) in enumerate(pages)
        )
        out = await ctx.ask(FoundFacts, SYSTEM, f"{ctx.brief_text()}\n\n{body}", "enrich")
        facts: dict[int, list[tuple[str, str, str]]] = {}
        for f in out.facts if out else []:
            if not 0 <= f.page_id < len(pages) or not f.value.strip():
                continue
            company, page, text = pages[f.page_id]
            # Checked against the text the model was shown.
            if is_on_page(f.quote, f"{page.title}\n{text}"):
                facts.setdefault(company["id"], []).append((f.field, f.value.strip(), page.url))
        for company_id, found in facts.items():
            runs.save_facts(ctx.conn, company_id, found)
            saved += len(found)
    unread = sum(1 for site in sites if not site)
    note = f"Found {saved} facts about {', '.join(c['name'] for c in now)}." if now else "No leads to read about."
    if unread:
        note += f" Could not read {unread} of their sites."
    return {
        "enriched": sorted(done | {c["id"] for c in now}),
        "go": "enrich" if len(todo) > len(now) else "score_fit",
        "note": note,
    }
