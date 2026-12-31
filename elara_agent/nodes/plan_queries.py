"""Write 20 to 40 searches from the brief, the client's rules and what worked before."""

from __future__ import annotations

from .. import runs
from ..schemas import QueryPlan
from .common import Context, PauseRun, State

SYSTEM = """You plan web searches that find companies matching a sales-lead brief for Elara.

The best searches lead to pages that name many fitting companies at once: trade fair exhibitor lists, trade
association member lists, directories, and rankings or roundups of brands. Also write some that find single
company sites directly.

- Search for the BUYERS in the brief, not for companies that sell what the client sells.
- Cover every country in the brief. Write some searches in the local language.
- Use real trade fairs and associations of that industry by name where you know them.
- Keep each search short, as a person would type it. No quotes or site: operators.
- Never repeat or lightly reword an earlier search. If earlier ones found little, try a different angle.
- Put first the styles that produced the most leads before, if a record is given."""


def how_many(target: int) -> int:
    return min(40, max(20, target))


async def plan_queries(ctx: Context, state: State) -> dict:
    n = how_many(ctx.target)
    parts = [ctx.brief_text()]
    record = runs.style_record(ctx.conn, ctx.client)
    if record:
        parts.append("Leads kept per search style so far:\n" + "\n".join(
            f"- {r['style']}: {r['leads']} leads from {r['queries']} searches" for r in record))
    asked = state.get("asked", [])
    if asked:
        parts.append("Earlier searches:\n" + "\n".join(f"- {q}" for q in asked))
    parts.append(f"Write {n} searches, most promising first. {ctx.missing} more companies are needed.")
    plan = await ctx.ask(QueryPlan, SYSTEM, "\n\n".join(parts), "plan_queries", strong=True)
    if plan is None:
        raise PauseRun("the searches could not be planned")

    before = {q.lower() for q in asked}
    queries = []
    for q in plan.queries[:40]:
        text = " ".join(q.text.split())
        if not text or text.lower() in before:
            continue
        before.add(text.lower())
        row = ctx.conn.execute("INSERT INTO queries (run, text, style) VALUES (?, ?, ?)", (ctx.run, text, q.style))
        queries.append({"id": row.lastrowid, "text": text, "style": q.style})
    ctx.conn.commit()
    return {
        "queries": queries,
        "plans": state.get("plans", 0) + 1,
        "kept_at_plan": [*state.get("kept_at_plan", []), ctx.kept],
        "note": f"Planned {len(queries)} searches, such as: " + "; ".join(q["text"] for q in queries[:3]),
    }
