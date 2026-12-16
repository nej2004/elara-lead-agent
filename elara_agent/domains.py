"""Turning websites, URLs and email addresses into one comparable domain."""

from __future__ import annotations

import re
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
