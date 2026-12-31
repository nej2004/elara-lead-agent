"""Client memory: briefs and their versions, documents, known companies, rules."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from .schemas import Brief

NO_CLIENT = "General"  # used when the person names no client


@dataclass
class ClientMemory:
    client_id: int
    name: str
    latest_brief: Brief | None
    latest_version: int
    approved_rules: list[str]
    known_companies: int
    document_names: list[str]


def find_client_in_text(conn: sqlite3.Connection, text: str) -> tuple[int, str] | None:
    """Find a saved client named in the text, longest name first, without calling Claude.

    Never returns NO_CLIENT: unnamed requests are unrelated, so none should start from another's brief.
    """
    lowered = text.lower()
    rows = conn.execute("SELECT id, name FROM clients ORDER BY length(name) DESC").fetchall()
    for row in rows:
        if row["name"] != NO_CLIENT and row["name"].lower() in lowered:
            return row["id"], row["name"]
    return None


def get_or_create_client(conn: sqlite3.Connection, name: str) -> int:
    name = name.strip()
    row = conn.execute("SELECT id FROM clients WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO clients (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def load_memory(conn: sqlite3.Connection, client_id: int) -> ClientMemory:
    name = conn.execute("SELECT name FROM clients WHERE id = ?", (client_id,)).fetchone()["name"]
    b = conn.execute(
        "SELECT version, brief_json FROM briefs WHERE client = ? AND confirmed_at IS NOT NULL "
        "ORDER BY version DESC LIMIT 1",
        (client_id,),
    ).fetchone()
    latest_version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM briefs WHERE client = ?", (client_id,)
    ).fetchone()["v"]
    rules = [
        r["rule"]
        for r in conn.execute(
            "SELECT rule FROM rules WHERE client = ? AND status = 'approved' ORDER BY id", (client_id,)
        )
    ]
    known = conn.execute("SELECT COUNT(*) AS n FROM companies WHERE client = ?", (client_id,)).fetchone()["n"]
    docs = [r["file_name"] for r in conn.execute("SELECT file_name FROM documents WHERE client = ? ORDER BY id", (client_id,))]
    return ClientMemory(
        client_id=client_id,
        name=name,
        latest_brief=Brief.model_validate_json(b["brief_json"]) if b else None,
        latest_version=latest_version,
        approved_rules=rules,
        known_companies=known,
        document_names=docs,
    )


def save_brief(conn: sqlite3.Connection, client_id: int, brief: Brief, confirmed: bool) -> int:
    """Save a new brief version and return its number."""
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM briefs WHERE client = ?", (client_id,)
    ).fetchone()["v"]
    conn.execute(
        "INSERT INTO briefs (client, version, brief_json, confirmed_at) "
        "VALUES (?, ?, ?, CASE WHEN ? THEN datetime('now') END)",
        (client_id, version, brief.model_dump_json(), confirmed),
    )
    conn.commit()
    return version


def save_document(conn: sqlite3.Connection, client_id: int, file_name: str, text: str) -> None:
    conn.execute(
        "INSERT INTO documents (client, file_name, text) VALUES (?, ?, ?)", (client_id, file_name, text)
    )
    conn.commit()


def add_known_companies(
    conn: sqlite3.Connection, client_id: int, leads: list[dict], source: str
) -> int:
    """Store companies from an uploaded lead list as known (R4). Returns how many were new."""
    added = 0
    for lead in leads:
        cur = conn.execute(
            "INSERT OR IGNORE INTO companies (client, domain, name, first_source, status) "
            "VALUES (?, ?, ?, ?, 'known')",
            (client_id, lead["domain"], lead.get("name", ""), source),
        )
        added += cur.rowcount
    conn.commit()
    return added


def brief_as_json(brief: Brief) -> str:
    return json.dumps(brief.model_dump(), indent=2, ensure_ascii=False)
