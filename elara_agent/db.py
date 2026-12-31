"""SQLite tables from the PRD's data model, plus llm_calls for cost logging (R13)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES clients(id),
    file_name TEXT NOT NULL,
    text TEXT NOT NULL,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS briefs (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES clients(id),
    version INTEGER NOT NULL,
    brief_json TEXT NOT NULL,
    confirmed_at TEXT,
    UNIQUE (client, version)
);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES clients(id),
    rule TEXT NOT NULL,
    reason TEXT NOT NULL,
    leads_behind_it TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected'))
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES clients(id),
    brief_version INTEGER NOT NULL,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT,
    stop_reason TEXT,
    leads_kept INTEGER NOT NULL DEFAULT 0,
    claude_cost REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER PRIMARY KEY,
    run INTEGER NOT NULL REFERENCES runs(id),
    text TEXT NOT NULL,
    style TEXT NOT NULL DEFAULT '',
    leads_kept INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    run INTEGER NOT NULL REFERENCES runs(id),
    query INTEGER REFERENCES queries(id),
    url TEXT NOT NULL,
    page_type TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES clients(id),
    domain TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    first_source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'found',  -- known (from an upload), kept, dropped
    reason TEXT NOT NULL DEFAULT '',
    run INTEGER REFERENCES runs(id),  -- the run that kept or dropped it
    UNIQUE (client, domain)
);
CREATE TABLE IF NOT EXISTS facts (
    company INTEGER NOT NULL REFERENCES companies(id),
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    source_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scores (
    company INTEGER NOT NULL REFERENCES companies(id),
    run INTEGER NOT NULL REFERENCES runs(id),
    score INTEGER NOT NULL,
    reasons TEXT NOT NULL,
    evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    company INTEGER NOT NULL REFERENCES companies(id),
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    source_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY,
    person INTEGER REFERENCES people(id),
    company INTEGER REFERENCES companies(id),
    address TEXT NOT NULL,
    how_found TEXT NOT NULL,
    check_result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    company INTEGER NOT NULL REFERENCES companies(id),
    verdict TEXT NOT NULL CHECK (verdict IN ('good', 'bad')),
    reason TEXT NOT NULL DEFAULT '',
    given_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT (datetime('now')),
    chat TEXT NOT NULL DEFAULT '',
    run INTEGER REFERENCES runs(id),
    purpose TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or settings.db_path
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    if "run" not in {r["name"] for r in conn.execute("PRAGMA table_info(companies)")}:  # made before stage 2
        conn.execute("ALTER TABLE companies ADD COLUMN run INTEGER REFERENCES runs(id)")
    return conn
