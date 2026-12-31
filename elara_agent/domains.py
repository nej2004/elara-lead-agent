"""Turning websites, URLs and email addresses into one comparable domain."""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def normalize_domain(value: str | None) -> str:
    """Return a bare lowercase domain such as 'example.com', or '' if there is none.

    Accepts 'https://www.Example.com/about', 'www.example.com', 'example.com.',
    and 'jane@example.com'.
    """
    if not value:
        return ""
    v = value.strip().lower()
    if not v:
        return ""
    if "@" in v and "/" not in v:
        v = v.rsplit("@", 1)[1]
    if "://" not in v:
        v = "http://" + v
    host = urlparse(v).hostname or ""
    host = host.strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host if _DOMAIN_RE.match(host) else ""


# Social sites, shops for many brands, search engines: never crawled and never a lead.
BLOCKED = {
    "linkedin.com", "lnkd.in", "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "youtu.be",
    "tiktok.com", "pinterest.com", "reddit.com", "quora.com", "threads.net", "t.me", "whatsapp.com", "wa.me",
    "google.com", "bing.com", "duckduckgo.com", "yahoo.com", "apple.com", "linktr.ee", "goo.gl", "bit.ly",
    "ebay.com", "etsy.com", "aliexpress.com", "alibaba.com", "zoominfo.com", "rocketreach.co", "crunchbase.com",
}
_SUBDOMAINS = {"www", "www2", "shop", "store", "b2b", "eshop", "en", "it", "fr", "de", "es", "pt", "nl", "eu",
               "us", "uk", "int", "global", "corporate", "company", "world"}


def is_blocked_host(host: str) -> bool:
    host = host.lower().strip(".")
    labels = host.split(".")
    if "amazon" in labels[:-1] or "pinterest" in labels[:-1]:
        return True
    return any(".".join(labels[i:]) in BLOCKED for i in range(len(labels)))


def company_domain(value: str | None) -> str:
    """The domain that stands for a company: shop.example.com and en.example.com are example.com."""
    domain = normalize_domain(value)
    first, _, rest = domain.partition(".")
    return rest if first in _SUBDOMAINS and "." in rest and len(rest.split(".")[0]) > 3 else domain


def squash(text: str) -> str:
    """Letters and digits only, without accents, to compare names: 'Fratelli Rossetti S.p.A.' style noise goes."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = re.sub(r"\b(s\.?p\.?a|s\.?r\.?l|s\.?l|s\.?a|gmbh|ltd|inc|llc|co|company)\b\.?", " ", text)
    return "".join(c for c in text if c.isalnum())
