"""The phone number and general email a kept company publishes on its own site.

Reads the homepage, then its contact page. Only what the company itself shows is used; nothing is guessed.
Named people and checked addresses come in stage 4.
"""

from __future__ import annotations

import re

from ..domains import normalize_domain
from ..tools.crawler import Page
from .common import Context

# Mailboxes that reach a person who can pass a sales message on, best first.
_GOOD = ("purchas", "buy", "acquisti", "sourcing", "production", "produzione", "info", "contact", "office", "hello", "sales")
_USELESS = ("noreply", "no-reply", "privacy", "gdpr", "dpo", "legal", "jobs", "career", "press", "webmaster", "abuse")

# Italian certified mailboxes, for legal notices only.
_LEGAL_HOST = re.compile(r"(^|[.-])pec[.-]|legalmail|postacert|certificat", re.I)


def best_email(emails: list[str], domain: str) -> str:
    """The most useful address: on the company's own domain if there is one, never a no-reply or privacy box."""

    def rank(email: str) -> tuple:
        box, _, host = email.partition("@")
        good = next((i for i, g in enumerate(_GOOD) if g in box), len(_GOOD))
        return (not normalize_domain(host).endswith(domain), good)

    usable = [
        e for e in emails
        if not any(u in e.partition("@")[0] for u in _USELESS) and not _LEGAL_HOST.search(e.partition("@")[2])
    ]
    return min(usable, key=rank, default="")


async def save_contacts(ctx: Context, domain: str, home: Page) -> None:
    pages = [home]
    found: dict[str, tuple[str, str]] = {}
    if home.contact_url and home.contact_url != home.url:
        contact = await ctx.crawler.fetch(home.contact_url)
        if not contact.error:
            pages.insert(0, contact)  # a contact page is the better source
            found["contact_page"] = (contact.url, home.url)  # many sites only offer a form there
    row = ctx.conn.execute("SELECT id FROM companies WHERE client = ? AND domain = ?", (ctx.client, domain)).fetchone()
    for page in pages:
        for name, value in (("phone", page.phones[0] if page.phones else ""), ("email", best_email(page.emails, domain))):
            if value and name not in found:
                found[name] = (value, page.url)
    ctx.conn.execute("DELETE FROM facts WHERE company = ? AND field IN ('phone', 'email', 'contact_page')", (row["id"],))
    ctx.conn.executemany(
        "INSERT INTO facts (company, field, value, source_url) VALUES (?, ?, ?, ?)",
        [(row["id"], name, value, url) for name, (value, url) in found.items()],
    )
    ctx.conn.commit()
