"""A PDF with everything found about the leads of one search."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import urlparse
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import CondPageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .. import runs

INK, GREY, LINE, LINK = (colors.HexColor(c) for c in ("#1f2328", "#656d76", "#d8dee4", "#0b57d0"))
# Fonts with accented, Greek and Cyrillic letters; the PDF built-in ones only cover western Europe.
_FONTS = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]


def _fonts() -> tuple[str, str]:
    for normal, bold in _FONTS:
        if Path(normal).exists() and Path(bold).exists():
            pdfmetrics.registerFont(TTFont("Lead", normal))
            pdfmetrics.registerFont(TTFont("Lead-Bold", bold))
            return "Lead", "Lead-Bold"
    return "Helvetica", "Helvetica-Bold"


def _link(url: str, label: str) -> str:
    if not url.startswith(("http://", "https://", "mailto:")):
        return escape(label)
    return f"<a href={quoteattr(url)} color='{LINK.hexval().replace('0x', '#')}'>{escape(label)}</a>"


def _site(url: str) -> str:
    """A short label for a source: its site and page."""
    parts = urlparse(url)
    label = (parts.hostname or url).removeprefix("www.") + parts.path.rstrip("/")
    return label if len(label) <= 60 else label[:57] + "..."


def file_name(client: str, run: int, date: str) -> str:
    return f"{re.sub(r'[^\w -]', '', client).strip() or 'Leads'} leads {date} search {run}.pdf"


def make_pdf(conn: sqlite3.Connection, run: int, folder: Path) -> Path:
    """Write the leads of a search, best first, and return the file."""
    info = conn.execute(
        "SELECT runs.*, clients.name AS client_name, briefs.brief_json FROM runs JOIN clients ON clients.id = runs.client "
        "JOIN briefs ON briefs.client = runs.client AND briefs.version = runs.brief_version WHERE runs.id = ?", (run,)
    ).fetchone()
    brief, leads = json.loads(info["brief_json"]), runs.best_first(conn, run)
    date = (info["finished_at"] or info["started_at"])[:10]
    client = info["client_name"]

    normal, bold = _fonts()

    def style(name: str, size: float, font: str = normal, color=INK, **kw) -> ParagraphStyle:
        return ParagraphStyle(name, fontName=font, fontSize=size, leading=size * 1.35, textColor=color, **kw)

    title, h1 = style("title", 20, bold), style("h1", 13, bold, spaceBefore=14, spaceAfter=5)
    h2 = style("h2", 13, bold)
    body, small, head = style("body", 9), style("small", 8, color=GREY), style("head", 8, bold, GREY)
    bullet = style("bullet", 9, leftIndent=10, bulletIndent=0, spaceAfter=1)

    def p(markup: str, st: ParagraphStyle = body) -> Paragraph:
        return Paragraph(markup, st)

    def grid(rows: list, widths: list[float], header: bool = False) -> Table:
        table = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        return table

    def contact(lead, kind: str) -> str:
        if lead[kind]:
            return _link(f"mailto:{lead[kind]}", lead[kind]) if kind == "email" else escape(lead[kind])
        return _link(lead["contact_page"], "contact page") if lead["contact_page"] else "not found"

    def score(lead) -> str:
        return "?" if lead["score"] is None else str(lead["score"])

    def listed(values) -> str:
        return escape(", ".join(values) if isinstance(values, list) else str(values or "")) or "any"

    story = [
        p(f"Leads for {escape(client)}", title), Spacer(1, 4),
        p(f"{len(leads)} companies, best fit first. Search {run}, {date}.", small),
        p("The brief", h1),
        grid([[p(label, head), p(listed(brief.get(key)))] for label, key in (
            ("Client sells", "what_client_sells"), ("Buyers wanted", "buyer_types"), ("They make", "products"),
            ("Countries", "countries"), ("Company size", "company_size"), ("Roles to contact", "roles_to_contact"),
        )], [32, 137]),
        p("Overview", h1),
        grid([[p(x, head) for x in ("Fit", "Company", "Country", "Phone", "Email")]] + [
            [p(score(r), body), p(_link(f"https://{r['domain']}", r["name"])), p(escape(r["country"]) or "?"),
             p(contact(r, "phone")), p(contact(r, "email"))] for r in leads
        ], [12, 40, 30, 35, 52], header=True),
        Spacer(1, 6),
        p("Fit is a score from 0 to 100 given by an AI model from the facts below. Phones and emails are the general ones each "
          "company publishes on its own site; they have not been tested. Check a fact at its source before relying on it.", small),
    ]
    for r in leads:
        sources = {
            f["field"]: f["source_url"]
            for f in conn.execute("SELECT field, source_url FROM facts WHERE company = ?", (r["id"],))
        }

        def with_source(kind: str) -> str:
            text = contact(r, kind)
            return f"{text} &nbsp; {_link(sources[kind], 'source')}" if r[kind] and kind in sources else text

        reasons = json.loads(r["score_reasons"] or "[]") or ([r["reason"]] if r["reason"] else [])
        rows = [
            ("Website", _link(f"https://{r['domain']}", r["domain"])), ("Country", escape(r["country"]) or "?"),
            ("Phone", with_source("phone")), ("Email", with_source("email")),
        ]
        rows += [
            (f["field"].replace("_", " ").capitalize(),
             f"{escape(f['value'])}<br/><font size='7.5'>{_link(f['source_url'], _site(f['source_url']))}</font>")
            for f in runs.facts(conn, r["id"])
        ]
        rows.append(("Found on", _link(r["first_source"], _site(r["first_source"]))))
        story += [
            CondPageBreak(70 * mm), Spacer(1, 16),
            p(f"{escape(r['name'])} &nbsp; <font color='#656d76'>{score(r)}/100</font>", h2), Spacer(1, 4),
            *(Paragraph(escape(x), bullet, bulletText="\u2022") for x in reasons), Spacer(1, 4),
            grid([[p(label, head), p(value)] for label, value in rows], [32, 137]),
        ]

    def footer(canvas, doc) -> None:
        canvas.setFont(normal, 8)
        canvas.setFillColor(GREY)
        canvas.drawString(18 * mm, 10 * mm, f"Leads for {client}, {date}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")

    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name(client, run, date)
    SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
        title=f"Leads for {client}", author="Elara lead agent",
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    return path
