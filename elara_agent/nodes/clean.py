"""Remove duplicates, excluded, known and already found companies, and find missing websites."""

from __future__ import annotations

from urllib.parse import urlparse

from .. import runs
from ..domains import company_domain, is_blocked_host, squash
from .common import Context, State

LOOKUPS_PER_ROUND = 10  # searches for the website of a company a list named without one


def matches_site(name: str, domain: str) -> bool:
    """Does this domain look like this company's own? 'Fratelli Rossetti' and fratellirossetti.com do."""
    label, wanted = squash(domain.split(".")[0]), squash(name)
    if len(label) < 3 or len(wanted) < 3:
        return False
    return label == wanted or (len(label) >= 5 and label in wanted) or (len(wanted) >= 5 and wanted in label)


def is_excluded(name: str, domain: str, exclude: list[str]) -> bool:
    """Named companies only; kinds of company, such as 'retailers', are judged in the quick fit check."""
    names = {squash(name), squash(domain.split(".")[0])}
    return any(squash(x) in names for x in exclude if squash(x))


async def _find_site(ctx: Context, name: str, country: str) -> str:
    for r in await ctx.search.search(f"{name} {country} official website".replace("  ", " "), 6):
        domain = company_domain(r.url)
        if domain and not is_blocked_host(urlparse(r.url).hostname or "") and matches_site(name, domain):
            return domain
    return ""


async def clean(ctx: Context, state: State) -> dict:
    known, settled = runs.already_have(ctx.conn, ctx.client, ctx.run)
    seen = set(state.get("seen_companies", []))
    known_found = set(state.get("known_found", []))
    good, waiting = [], []
    count = {"repeats": 0, "left out by the brief": 0, "already known": 0, "found in earlier searches": 0,
             "without a website": 0}
    lookups = 0

    # Companies that came with a website first, so lookups are spent only on what is still needed.
    for c in sorted(state.get("candidates", []), key=lambda c: not c["domain"]):
        key = "name:" + (squash(c["name"]) or c["domain"])
        if c["domain"] in seen or key in seen:
            count["repeats"] += 1
            continue
        if is_excluded(c["name"], c["domain"], ctx.brief.exclude):
            count["left out by the brief"] += 1
            seen.update({key, c["domain"]} - {""})
            continue
        if key in known or c["domain"] in known:
            count["already known"] += 1
            known_found.add(c["domain"] if c["domain"] in known else key)
            seen.update({key, c["domain"]} - {""})
            continue
        if not c["domain"]:
            if lookups >= LOOKUPS_PER_ROUND or len(good) >= 3 * ctx.missing:
                waiting.append(c)  # try next round
                continue
            lookups += 1
            seen.add(key)
            c = {**c, "domain": await _find_site(ctx, c["name"], c["country"])}
            if not c["domain"]:
                count["without a website"] += 1
                continue
            if c["domain"] in seen:
                count["repeats"] += 1
                continue
            if c["domain"] in known:
                count["already known"] += 1
                known_found.add(c["domain"])
                seen.add(c["domain"])
                continue
        seen.update({key, c["domain"]})
        if is_blocked_host(c["domain"]):
            continue
        if c["domain"] in settled:
            count["found in earlier searches"] += 1
            continue
        good.append(c)

    removed = ", ".join(f"{n} {what}" for what, n in count.items() if n)
    return {
        "candidates": good + waiting,
        "seen_companies": sorted(seen),
        "known_found": sorted(known_found),
        "note": f"{len(good)} companies to check." + (f" Removed: {removed}." if removed else ""),
    }
