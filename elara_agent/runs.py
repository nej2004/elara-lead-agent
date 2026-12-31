"""What a search run saves and reads: companies kept and dropped, query results, cost, how it ended."""

from __future__ import annotations

import json
import sqlite3

from .domains import squash
from .memory import NO_CLIENT


def start(conn: sqlite3.Connection, client: int, brief_version: int) -> int:
    run = conn.execute("INSERT INTO runs (client, brief_version) VALUES (?, ?)", (client, brief_version)).lastrowid
    conn.commit()
    return run


def cost(conn: sqlite3.Connection, run: int) -> float:
    return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM llm_calls WHERE run = ?", (run,)).fetchone()["c"]


def note_progress(conn: sqlite3.Connection, run: int, stop_reason: str, finished: bool) -> None:
    """Record where a run stands. An unfinished run can be continued."""
    conn.execute(
        "UPDATE runs SET stop_reason = ?, leads_kept = ?, claude_cost = ?, "
        "finished_at = CASE WHEN ? THEN datetime('now') END WHERE id = ?",
        (stop_reason, len(kept(conn, run)), cost(conn, run), finished, run),
    )
    conn.commit()


def unfinished(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The newest run, if it was stopped or paused before it finished."""
    row = conn.execute(
        "SELECT runs.*, clients.name AS client_name, briefs.brief_json FROM runs "
        "JOIN clients ON clients.id = runs.client "
        "JOIN briefs ON briefs.client = runs.client AND briefs.version = runs.brief_version "
        "ORDER BY runs.id DESC LIMIT 1"
    ).fetchone()
    return row if row and row["finished_at"] is None else None


def recent_finished(conn: sqlite3.Connection, limit: int = 3) -> list[int]:
    """The newest finished searches that found leads."""
    return [r["id"] for r in conn.execute(
        "SELECT id FROM runs WHERE finished_at IS NOT NULL AND leads_kept > 0 ORDER BY id DESC LIMIT ?", (limit,)
    )]


def kept(conn: sqlite3.Connection, run: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT *, (SELECT value FROM facts WHERE company = companies.id AND field = 'phone') AS phone, "
        "(SELECT value FROM facts WHERE company = companies.id AND field = 'email') AS email, "
        "(SELECT value FROM facts WHERE company = companies.id AND field = 'contact_page') AS contact_page, "
        "(SELECT score FROM scores WHERE company = companies.id AND run = companies.run) AS score, "
        "(SELECT reasons FROM scores WHERE company = companies.id AND run = companies.run) AS score_reasons "
        "FROM companies WHERE run = ? AND status = 'kept' ORDER BY id", (run,)
    ).fetchall()


def best_first(conn: sqlite3.Connection, run: int) -> list[sqlite3.Row]:
    """Kept companies by score; ones without a score last."""
    return sorted(kept(conn, run), key=lambda r: -1 if r["score"] is None else r["score"], reverse=True)


CONTACT_FIELDS = ("phone", "email", "contact_page")  # saved with the lead; the rest are facts about the company


def facts(conn: sqlite3.Connection, company: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT field, value, source_url FROM facts WHERE company = ? AND field NOT IN (?, ?, ?) ORDER BY rowid",
        (company, *CONTACT_FIELDS),
    ).fetchall()


def save_facts(conn: sqlite3.Connection, company: int, found: list[tuple[str, str, str]]) -> None:
    """Replace what is known about a company with (field, value, source) facts."""
    conn.execute("DELETE FROM facts WHERE company = ? AND field NOT IN (?, ?, ?)", (company, *CONTACT_FIELDS))
    conn.executemany(
        "INSERT INTO facts (company, field, value, source_url) VALUES (?, ?, ?, ?)", [(company, *f) for f in found]
    )
    conn.commit()


def save_score(conn, company: int, run: int, score: int, reasons: list[str], sources: list[str]) -> None:
    conn.execute("DELETE FROM scores WHERE company = ? AND run = ?", (company, run))
    conn.execute(
        "INSERT INTO scores (company, run, score, reasons, evidence) VALUES (?, ?, ?, ?, ?)",
        (company, run, score, json.dumps(reasons), json.dumps(list(dict.fromkeys(sources)))),
    )
    conn.commit()


def judged(conn: sqlite3.Connection, run: int) -> set[str]:
    return {r["domain"] for r in conn.execute("SELECT domain FROM companies WHERE run = ?", (run,))}


def save_company(conn, client: int, run: int, found: dict, keep: bool, reason: str) -> None:
    """Save a verdict. An uploaded (known) lead is never overwritten."""
    conn.execute(
        "INSERT INTO companies (client, domain, name, country, first_source, status, reason, run) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (client, domain) DO UPDATE SET name = excluded.name, "
        "country = excluded.country, status = excluded.status, reason = excluded.reason, run = excluded.run "
        "WHERE companies.status != 'known'",
        (client, found["domain"], found["name"], found["country"], found["source_url"],
         "kept" if keep else "dropped", reason, run),
    )
    if keep and found.get("query"):
        conn.execute("UPDATE queries SET leads_kept = leads_kept + 1 WHERE id = ?", (found["query"],))
    conn.commit()


def _search_part(brief_json: str) -> str:
    """The parts of a brief that decide which companies fit."""
    b = json.loads(brief_json)
    return json.dumps([b.get(k) for k in ("what_client_sells", "buyer_types", "products", "countries",
                                          "company_size", "exclude", "notes")])


def already_have(conn: sqlite3.Connection, client: int, run: int) -> tuple[set[str], set[str]]:
    """(known leads, companies earlier runs settled), as domains and as 'name:...' for leads without a website.

    A company dropped under a different brief may fit this one, so it is judged again. Requests without a
    client are unrelated to each other, so only uploaded leads count for them.
    """
    unnamed = conn.execute("SELECT name FROM clients WHERE id = ?", (client,)).fetchone()["name"] == NO_CLIENT
    briefs = {
        r["id"]: _search_part(r["brief_json"])
        for r in conn.execute(
            "SELECT runs.id, brief_json FROM runs JOIN briefs ON briefs.client = runs.client "
            "AND briefs.version = runs.brief_version WHERE runs.client = ?", (client,)
        )
    }
    known: set[str] = set()
    settled: set[str] = set()
    for c in conn.execute("SELECT domain, name, status, run FROM companies WHERE client = ?", (client,)):
        if c["status"] == "known":
            known.add(c["domain"])
            if squash(c["name"]):
                known.add("name:" + squash(c["name"]))
        elif c["run"] != run and not unnamed:
            if c["status"] == "kept" or briefs.get(c["run"]) == briefs.get(run):
                settled.add(c["domain"])
    return known, settled


def style_record(conn: sqlite3.Connection, client: int) -> list[sqlite3.Row]:
    """How many kept leads each query style produced for this client, best first."""
    return conn.execute(
        "SELECT style, COUNT(*) AS queries, SUM(queries.leads_kept) AS leads FROM queries "
        "JOIN runs ON runs.id = queries.run WHERE runs.client = ? GROUP BY style ORDER BY leads * 1.0 / COUNT(*) DESC",
        (client,),
    ).fetchall()
