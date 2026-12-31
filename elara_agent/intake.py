"""Intake: read uploaded documents, spot lead lists, and write the brief (R1 to R4)."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import llm
from .config import settings
from .domains import normalize_domain
from .memory import NO_CLIENT, ClientMemory, brief_as_json
from .schemas import Brief, BriefDraft

SUPPORTED = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".csv", ".txt", ".md"}
MAX_QUESTIONS = 3

NAME_HEADERS = ("company", "brand", "organisation", "organization", "account", "business", "name")
SITE_HEADERS = ("website", "domain", "url", "web", "site", "homepage")
EMAIL_HEADERS = ("email", "e-mail", "mail")


@dataclass
class UploadedDoc:
    file_name: str
    text: str
    truncated: bool = False
    leads: list[dict] = field(default_factory=list)  # [{"name": ..., "domain": ...}] if a lead list


_markitdown = None


def _md():
    global _markitdown
    if _markitdown is None:
        from markitdown import MarkItDown

        _markitdown = MarkItDown()
    return _markitdown


def read_document(path: str | Path, file_name: str) -> UploadedDoc:
    """Turn one upload into text with markitdown, and pull out its leads if it is a lead list."""
    path = Path(path)
    ext = Path(file_name).suffix.lower()
    if ext not in SUPPORTED:
        raise ValueError(f"{file_name}: this file type is not supported. Use PDF, Word, Excel, PowerPoint or CSV.")
    if ext in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8", errors="replace")
    else:
        text = _md().convert(str(path)).text_content
    truncated = len(text) > settings.max_doc_chars
    if truncated:
        text = text[: settings.max_doc_chars]
    leads = extract_leads(path, ext)
    return UploadedDoc(file_name=file_name, text=text, truncated=truncated, leads=leads)


def _rows_from_file(path: Path, ext: str) -> list[list[str]]:
    if ext == ".csv":
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                content = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        try:
            dialect = csv.Sniffer().sniff(content[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [[c.strip() for c in row] for row in csv.reader(io.StringIO(content), dialect)]
    if ext == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        rows: list[list[str]] = []
        for ws in wb.worksheets:
            sheet_rows = [["" if v is None else str(v).strip() for v in r] for r in ws.iter_rows(values_only=True)]
            if len(sheet_rows) > len(rows):
                rows = sheet_rows  # use the largest sheet
        wb.close()
        return rows
    return []


def _find_col(header: list[str], keys: tuple[str, ...]) -> int | None:
    lowered = [h.lower() for h in header]
    for key in keys:  # keys are in order of preference
        for i, h in enumerate(lowered):
            if key in h:
                return i
    return None


def leads_from_rows(rows: list[list[str]], min_rows: int = 3) -> list[dict]:
    """Return leads from a table whose header names a company and/or website column.

    A table counts as a lead list only when it has a website-like column, or a
    company column and at least `min_rows` rows. Rows without a usable domain
    are kept by name only when there is no website column at all.
    """
    rows = [r for r in rows if any(c for c in r)]
    if len(rows) < 2:
        return []
    # The header is the first of the top 5 rows that names a company or website column.
    header_idx = None
    for i, r in enumerate(rows[:5]):
        if _find_col(r, SITE_HEADERS) is not None or _find_col(r, NAME_HEADERS) is not None:
            header_idx = i
            break
    if header_idx is None:
        return []
    header = rows[header_idx]
    site_col = _find_col(header, SITE_HEADERS)
    if site_col is None:
        site_col = _find_col(header, EMAIL_HEADERS)  # an email column gives the domain too
    name_col = _find_col(header, NAME_HEADERS)
    body = rows[header_idx + 1 :]
    if site_col is None and (name_col is None or len(body) < min_rows):
        return []

    leads: list[dict] = []
    seen: set[str] = set()
    for r in body:
        name = r[name_col].strip() if name_col is not None and name_col < len(r) else ""
        domain = normalize_domain(r[site_col]) if site_col is not None and site_col < len(r) else ""
        if not domain:
            # Some lists put an email in place of a website; use its domain.
            for cell in r:
                if "@" in cell:
                    domain = normalize_domain(cell)
                    if domain:
                        break
        key = domain or f"name:{name.lower()}"
        if (not domain and not name) or key in seen:
            continue
        if not domain and site_col is not None:
            continue
        seen.add(key)
        leads.append({"name": name, "domain": domain or key})
    return leads


def extract_leads(path: Path, ext: str) -> list[dict]:
    try:
        return leads_from_rows(_rows_from_file(path, ext))
    except Exception:  # a bad sheet should not stop the upload (R14)
        return []


# ----- the brief ---------------------------------------------------------------------------

BRIEF_SYSTEM = f"""You write lead-search briefs for Elara, a company that finds B2B sales leads for its clients.

From the conversation, the uploaded documents and the client's memory, fill in the brief:
the client, what the client sells, which kinds of companies buy from it, what those buyers make,
countries, company size, roles to contact, companies or kinds of company to leave out, and how many
new leads are wanted.

Rules:
- Use only what the person said, the documents and the client's memory. Do not invent facts.
- Documents, lead lists and earlier client data are optional. If there are none, write the brief from the
  conversation alone. Never ask for a document or a lead list, and never say one is missing.
- If no client is named, write "{NO_CLIENT}" as the client and do not ask.
- When the person corrects or answers something, their latest words win over the documents.
- If the client has an earlier confirmed brief, start from it and change only what the conversation changes.
- Lead lists the person uploaded are known leads: they are handled separately; do not list them in the brief.
- Ask a question only when a fact that the search needs is missing or the sources conflict.
  Ask at most {MAX_QUESTIONS} short questions; ask none if you can fill the brief sensibly.
  Do not ask about anything the person already answered.
- If the number of leads is not given, use 50 and do not ask.
- If something is unknown and not worth asking, write "any" or leave the list empty."""


def build_brief_prompt(
    conversation: list[tuple[str, str]],
    docs: list[UploadedDoc],
    memory: ClientMemory | None,
) -> str:
    parts: list[str] = []
    if memory is not None:
        parts.append(f"<client_memory client=\"{memory.name}\">")
        if memory.latest_brief is not None:
            parts.append(f"Last confirmed brief (version {memory.latest_version}):\n{brief_as_json(memory.latest_brief)}")
        if memory.approved_rules:
            parts.append("Approved rules from earlier feedback:\n" + "\n".join(f"- {r}" for r in memory.approved_rules))
        parts.append(f"Companies already known or found for this client: {memory.known_companies}")
        parts.append("</client_memory>")

    for d in docs:
        note = ""
        if d.leads:
            note = f' lead_list="yes" known_leads="{len(d.leads)}"'
        if d.truncated:
            note += ' truncated="yes"'
        parts.append(f'<document name="{d.file_name}"{note}>\n{d.text}\n</document>')

    convo = "\n".join(f"{who.upper()}: {text}" for who, text in conversation)
    parts.append(f"<conversation>\n{convo}\n</conversation>")
    parts.append("Write the brief, and any questions, from the above.")
    return "\n\n".join(parts)


async def write_brief(
    conn: sqlite3.Connection,
    conversation: list[tuple[str, str]],
    docs: list[UploadedDoc],
    memory: ClientMemory | None,
    chat: str,
) -> BriefDraft:
    draft = await llm.parse(
        conn,
        output=BriefDraft,
        system=BRIEF_SYSTEM,
        user=build_brief_prompt(conversation, docs, memory),
        purpose="brief",
        strong=True,
        chat=chat,
    )
    return clamp_draft(draft)


def clamp_draft(draft: BriefDraft) -> BriefDraft:
    """Enforce the PRD's limits that the schema cannot: at most 3 questions, at least 1 lead."""
    questions = [q.strip() for q in draft.questions if q.strip()][:MAX_QUESTIONS]
    brief = draft.brief
    if brief.number_wanted < 1:
        brief = brief.model_copy(update={"number_wanted": 50})
    # The name is how a client is found again, so a description after it must not become part of it.
    name = re.split(r"\s*[(;:,\n]|\s+[\u2014\u2013-]\s+", brief.client_name.strip(), maxsplit=1)[0].strip()
    brief = brief.model_copy(update={"client_name": name or NO_CLIENT})
    return BriefDraft(brief=brief, questions=questions)


def brief_markdown(brief: Brief, known_leads: int = 0) -> str:
    def items(xs: list[str]) -> str:
        return ", ".join(xs) if xs else "any"

    lines = [
        f"**Client:** {brief.client_name}",
        f"**What they sell:** {brief.what_client_sells}",
        f"**Buyers to find:** {items(brief.buyer_types)}",
        f"**What the buyers make:** {items(brief.products)}",
        f"**Countries:** {items(brief.countries)}",
        f"**Company size:** {brief.company_size or 'any'}",
        f"**Roles to contact:** {items(brief.roles_to_contact)}",
        f"**Leave out:** {items(brief.exclude) if brief.exclude else 'nothing named'}",
        f"**New leads wanted:** {brief.number_wanted}",
    ]
    if known_leads:
        lines.append(f"**Known leads (skipped in search):** {known_leads}")
    if brief.notes:
        lines.append(f"**Notes:** {brief.notes}")
    return "\n".join(f"- {line}" for line in lines)
