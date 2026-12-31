"""The crawler's rules, against a pretend web. No test uses the network."""

import asyncio

import httpx
import pytest

from elara_agent.tools import crawler as cr

LONG = "<p>" + "We make shoes in Italy. " * 40 + "</p>"
HTML = {"content-type": "text/html"}


def crawl(routes, *urls, limit=50, monkeypatch=None):
    """Fetch urls from {url: Response}. Returns (pages, addresses asked for)."""
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return routes.get(str(request.url), httpx.Response(404))

    async def public(host):
        if host.startswith("10."):
            raise cr.Skip("a private network address")

    monkeypatch.setattr(cr, "check_public", public)

    async def go():
        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        async with cr.Crawler(limit, gap=0, client=client) as c:
            return [await c.fetch(u) for u in urls]

    return asyncio.run(go()), asked


def test_reads_text_links_and_next_page(monkeypatch):
    html = f"<title>Members</title>{LONG}<a href='https://alpha.com'>Alpha</a><a href='/m?p=2'>Next</a><script>x()</script>"
    (page,), _ = crawl({"https://a.org/m": httpx.Response(200, html=html)}, "https://a.org/m", monkeypatch=monkeypatch)
    assert page.title == "Members" and "make shoes" in page.text and "alpha.com" in page.text and "x()" not in page.text
    assert page.next_url == "https://a.org/m?p=2"
    assert "alpha.com" not in cr.plain(page.text)


def test_obeys_robots(monkeypatch):
    robots = httpx.Response(200, text="User-agent: *\nDisallow: /private")
    routes = {"https://a.org/robots.txt": robots, "https://a.org/ok": httpx.Response(200, html=LONG),
              "https://a.org/private/x": httpx.Response(200, html=LONG)}
    (ok, no), asked = crawl(routes, "https://a.org/ok", "https://a.org/private/x", monkeypatch=monkeypatch)
    assert not ok.error and "robots" in no.error
    assert "https://a.org/private/x" not in asked


def test_failing_robots_means_no_crawling(monkeypatch):
    routes = {"https://a.org/robots.txt": httpx.Response(503), "https://a.org/": httpx.Response(200, html=LONG)}
    (page,), asked = crawl(routes, "https://a.org/", monkeypatch=monkeypatch)
    assert "robots" in page.error and "https://a.org/" not in asked


@pytest.mark.parametrize("target", ["https://www.linkedin.com/company/a", "https://a.org/login?next=x", "http://10.0.0.1/"])
def test_redirects_get_the_same_checks(monkeypatch, target):
    routes = {"https://a.org/": httpx.Response(302, headers={"location": target}), target: httpx.Response(200, html=LONG)}
    (page,), asked = crawl(routes, "https://a.org/", monkeypatch=monkeypatch)
    assert page.error and target not in asked


@pytest.mark.parametrize("url", ["https://linkedin.com/in/x", "https://a.org/signin", "https://a.org/list.pdf", "file:///c:/x"])
def test_forbidden_addresses_are_never_requested(monkeypatch, url):
    (page,), asked = crawl({}, url, monkeypatch=monkeypatch)
    assert page.error and asked == []


def test_a_refusal_is_final_and_files_are_not_kept(monkeypatch):
    routes = {"https://a.org/": httpx.Response(403), "https://b.org/": httpx.Response(200, content=b"x", headers={"content-type": "application/pdf"})}
    (a, b), asked = crawl(routes, "https://a.org/", "https://b.org/", monkeypatch=monkeypatch)
    assert "403" in a.error and "not a web page" in b.error
    assert asked.count("https://a.org/") == 1


def test_finds_published_contacts():
    html = """<a href="tel:+39%20055%20123456">Call</a><a href="/pages/contatti">Contatti</a><p>P.IVA 01234567890</p>
    <p>Telefono: 0733 865 111</p><p>Write to Info@Brand.it</p><img src="logo@2x.png"><a href="mailto:privacy@brand.it?x=1">p</a>"""
    page = cr.read_html("https://brand.it/", html)
    assert page.phones == ["+39 055 123456", "0733 865 111"]
    assert page.emails == ["privacy@brand.it", "info@brand.it"]
    assert page.contact_url == "https://brand.it/pages/contatti"


def test_page_limit(monkeypatch):
    (one, two), _ = crawl({"https://a.org/": httpx.Response(200, html=LONG)}, "https://a.org/", "https://a.org/", limit=1, monkeypatch=monkeypatch)
    assert not one.error and "page limit" in two.error


def test_private_addresses_are_refused():
    with pytest.raises(cr.Skip):
        asyncio.run(cr.check_public("127.0.0.1"))
