"""Fetching pages politely (R5).

Every request, including each redirect, first passes these checks:
- never LinkedIn or other social sites, never a login page, never a private network address
- robots.txt is obeyed. If it can't be read because the site is failing, the site is skipped.
- requests to one site are spaced out, using the site's own crawl delay if it sets one

A refusal (401, 403, 429, a captcha) is final: the page is skipped, never worked around.
crawl4ai turns HTML into text, and opens pages that need JavaScript in an installed browser.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from ..domains import is_blocked_host

log = logging.getLogger("elara")
os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")  # no advert in the log

USER_AGENT = "ElaraLeadAgent/0.1"
MAX_BYTES = 3_000_000
MIN_GAP = 1.5  # seconds between requests to one site
MAX_CRAWL_DELAY = 20  # a site that asks for longer waits is skipped
THIN_TEXT = 400  # a page with less text than this probably needs JavaScript

_LOGIN = re.compile(r"/(?:login|log-in|signin|sign-in|sign_in|account/login|sso|auth)(?:[/.?]|$)", re.I)
_FILE = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?|zip|rar|jpe?g|png|gif|svg|webp|mp[34]|avi|exe|dmg|csv|xml)$", re.I)
_NEXT = {"next", "next page", "next >", "next »", "›", "»", ">", "successivo", "successiva", "avanti",
         "suivant", "weiter", "nächste", "siguiente", "seguinte", "volgende"}

_CONTACT = re.compile(r"contact|contatt|contatto|kontakt|contacto|contato|impressum", re.I)
_HELP = re.compile(r"customer.?(?:care|service)|assistenza|servizio.clienti|\bfaqs?\b|about.?us|chi.siamo", re.I)
_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}", re.I)
# In plain text only a number written after a phone word counts, so VAT and order numbers don't.
_PHONE = re.compile(r"(?:tel|tél|telefono|teléfono|telefon|phone|call us|ph)\b[^\d+\n]{0,20}((?:\+|\(?0)\d?[\d\s().\-/]{6,20}\d)", re.I)


class Skip(Exception):
    """This page must not or cannot be read."""


@dataclass
class Page:
    url: str
    title: str = ""
    text: str = ""
    links: set[str] = field(default_factory=set)
    next_url: str = ""
    contact_url: str = ""
    phones: list[str] = field(default_factory=list)  # as published, best source first
    emails: list[str] = field(default_factory=list)
    error: str = ""


def check_url(url: str) -> None:
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise Skip("not a web address")
    if is_blocked_host(parts.hostname):
        raise Skip("a site this agent never reads")
    if _LOGIN.search(parts.path):
        raise Skip("a login page")
    if _FILE.search(parts.path):
        raise Skip("a file, not a page")


async def check_public(host: str) -> None:
    """Refuse hosts that point into a private network, so a web page can't steer the agent there."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise Skip("the site doesn't exist") from exc
    if any(not ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos):
        raise Skip("a private network address")


def _phone(raw: str) -> str:
    """A tidy phone number, or '' if this can't be one."""
    digits = re.sub(r"\D", "", raw)
    return " ".join(re.sub(r"[^\d+()./\- ]", " ", raw).split()) if 7 <= len(digits) <= 15 else ""


def find_contacts(root, text: str) -> tuple[list[str], list[str]]:
    """Phone numbers and email addresses a page shows: links first, then the text."""
    phones, emails = [], []
    for a in root.iter("a"):
        href = unquote((a.get("href") or "").strip())
        if href.lower().startswith("tel:"):
            phones.append(_phone(href[4:]))
        elif href.lower().startswith("mailto:"):
            emails += _EMAIL.findall(href[7:].split("?")[0])
    words = plain(text)
    phones += [_phone(m) for m in _PHONE.findall(words)]
    emails += _EMAIL.findall(words)
    emails = [e.lower() for e in emails if not e.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"))]
    return list(dict.fromkeys(p for p in phones if p)), list(dict.fromkeys(emails))


def read_html(url: str, html: str) -> Page:
    """Title, readable text with links, all links, and the next page of a list."""
    from crawl4ai import DefaultMarkdownGenerator
    from lxml import html as lx

    help_url = ""
    page = Page(url=url)
    try:
        root = lx.fromstring(html.encode("utf-8"), parser=lx.HTMLParser(encoding="utf-8"))
    except Exception:
        return page
    page.title = " ".join((root.findtext(".//title") or "").split())
    about = next((m.get("content") or "" for m in root.iter("meta") if (m.get("name") or "").lower() == "description"), "")
    host = urlparse(url).hostname
    for el in root.iter("a", "link"):
        href = (el.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        try:
            target = urljoin(url, href)
            same_host = urlparse(target).hostname == host
        except ValueError:
            continue
        if el.tag == "a":
            page.links.add(target)
        label = " ".join(el.text_content().split()).lower()
        is_next = "next" in (el.get("rel") or "").lower().split() or (el.tag == "a" and label in _NEXT)
        if el.tag == "a" and same_host:
            where = urlparse(target).path + " " + label
            if not page.contact_url and _CONTACT.search(where):
                page.contact_url = target
            elif not help_url and _HELP.search(where):
                help_url = target
        if is_next and same_host and target != url and not page.next_url:
            page.next_url = target
    made = DefaultMarkdownGenerator(options={"ignore_images": True, "body_width": 0}).generate_markdown(
        html, base_url=url, citations=False
    )
    body = re.sub(r"\n{3,}", "\n\n", made.raw_markdown or "").strip()
    page.text = f"{about}\n\n{body}".strip()
    page.phones, page.emails = find_contacts(root, body)
    page.contact_url = page.contact_url or help_url  # some sites give their contacts only there
    return page


def plain(text: str) -> str:
    """Markdown without link addresses, for judging a page by its words."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


class Crawler:
    def __init__(self, page_limit: int, browser: str = "", gap: float = MIN_GAP, client: httpx.AsyncClient | None = None):
        self.page_limit = page_limit
        self.pages = 0
        self.browser = browser  # installed browser to use for JavaScript pages: msedge, chrome; "" for none
        self.gap = gap
        self._client = client or httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            timeout=httpx.Timeout(20, connect=10),
        )
        self._robots: dict[str, RobotFileParser | None] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._web = None
        self._web_lock = asyncio.Lock()

    async def __aenter__(self) -> Crawler:
        return self

    async def __aexit__(self, *exc) -> None:
        await self._client.aclose()
        if self._web is not None:
            await self._web.close()

    @property
    def spent(self) -> bool:
        return self.pages >= self.page_limit

    async def fetch(self, url: str) -> Page:
        """Read one page. Problems come back in `error`; this never raises (R14)."""
        if self.spent:
            return Page(url=url, error="the run's page limit was reached")
        self.pages += 1
        try:
            final, html = await self._get(url)
            page = await asyncio.to_thread(read_html, final, html)
            if len(plain(page.text)) < THIN_TEXT and self.browser and not self.spent:
                self.pages += 1
                page = await self._render(final) or page
            if not page.text:
                raise Skip("no readable text")
            return page
        except Skip as exc:
            log.info("Skipped %s: %s", url, exc)
            return Page(url=url, error=str(exc))
        except Exception as exc:
            log.warning("Could not read %s: %s", url, exc)
            return Page(url=url, error=f"could not be read ({type(exc).__name__})")

    async def _get(self, url: str) -> tuple[str, str]:
        for _ in range(6):
            host = await self._allow(url)
            async with self._locks.setdefault(host, asyncio.Lock()):
                await self._wait(url, host)
                async with self._client.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers.get("location", ""))
                        continue
                    if r.status_code != 200:
                        raise Skip(f"the site answered {r.status_code}")
                    kind = r.headers.get("content-type", "text/html").split(";")[0].strip().lower()
                    if kind not in ("text/html", "application/xhtml+xml"):
                        raise Skip(f"not a web page ({kind})")
                    raw = b""
                    async for chunk in r.aiter_bytes():
                        raw += chunk
                        if len(raw) > MAX_BYTES:
                            break
                    return url, raw.decode(r.charset_encoding or "utf-8", errors="replace")
        raise Skip("too many redirects")

    async def _allow(self, url: str) -> str:
        """Raise Skip unless this address may be read. Returns its host."""
        check_url(url)
        parts = urlparse(url)
        await check_public(parts.hostname)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = await self._read_robots(origin)
        rules = self._robots[origin]
        if rules is None:
            raise Skip("robots.txt could not be read")
        if not rules.can_fetch(USER_AGENT, url):
            raise Skip("robots.txt says no")
        if float(rules.crawl_delay(USER_AGENT) or 0) > MAX_CRAWL_DELAY:
            raise Skip("the site asks for very slow crawling")
        return parts.hostname

    async def _read_robots(self, origin: str) -> RobotFileParser | None:
        """Rules for a site; None if the site is failing. No robots.txt (a 4xx) means no rules."""
        rules = RobotFileParser()
        url = origin + "/robots.txt"
        try:
            for _ in range(6):
                parts = urlparse(url)
                if parts.scheme not in ("http", "https") or not parts.hostname or is_blocked_host(parts.hostname):
                    return None
                await check_public(parts.hostname)
                r = await self._client.get(url)
                if not r.is_redirect:
                    break
                url = urljoin(url, r.headers.get("location", ""))
        except (httpx.HTTPError, Skip):
            return None
        if r.status_code >= 500 or r.status_code == 429 or r.is_redirect:
            return None
        rules.parse(r.text.splitlines() if r.status_code == 200 else [])
        return rules

    async def _wait(self, url: str, host: str) -> None:
        parts = urlparse(url)
        rules = self._robots.get(f"{parts.scheme}://{parts.netloc}")
        gap = max(self.gap, float((rules and rules.crawl_delay(USER_AGENT)) or 0))
        await asyncio.sleep(max(0.0, self._last.get(host, -1e9) + gap - time.monotonic()))
        self._last[host] = time.monotonic()

    async def _render(self, url: str) -> Page | None:
        """Open a page that needs JavaScript in the installed browser, without the person's profile."""
        host = await self._allow(url)
        try:
            async with self._web_lock:
                if self._web is None:
                    from crawl4ai import AsyncWebCrawler, BrowserConfig

                    web = AsyncWebCrawler(
                        config=BrowserConfig(
                            headless=True, chrome_channel=self.browser, channel=self.browser,
                            user_agent=USER_AGENT, verbose=False,
                        )
                    )
                    await web.start()
                    self._web = web
        except Exception as exc:
            log.warning("No browser for JavaScript pages (%s): %s", self.browser, str(exc)[:200])
            self.browser = ""
            return None
        from crawl4ai import CacheMode, CrawlerRunConfig

        async with self._locks.setdefault(host, asyncio.Lock()):
            await self._wait(url, host)
            result = await self._web.arun(
                url,
                config=CrawlerRunConfig(
                    cache_mode=CacheMode.BYPASS, page_timeout=25_000, delay_before_return_html=1.5, verbose=False
                ),
            )
        if not result.success or not result.html:
            return None
        final = result.redirected_url or url
        await self._allow(final)
        return await asyncio.to_thread(read_html, final, result.html)
