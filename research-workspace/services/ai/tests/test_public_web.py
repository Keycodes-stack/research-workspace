"""Public-web provider: catalog gating, text extraction, robots, fetch behaviour."""
import asyncio

import httpx
import pytest

from app.retrieval import public_web
from app.retrieval.pipeline import normalize_providers
from app.research_settings import DEFAULT_PROVIDER_IDS, ResearchSettings

TOPIC = ("Can non-metallic composite pipes provide a technically and commercially "
         "viable alternative to carbon steel for corrosive upstream flowline "
         "services, and can they be manufactured competitively within the UAE?")


def test_catalog_covers_four_categories_for_adnoc_topic():
    entries = public_web.catalog_for(TOPIC)
    by_cat = {}
    for e in entries:
        by_cat[e[0]] = by_cat.get(e[0], 0) + 1
    assert by_cat["manufacturer"] >= 5
    assert by_cat["standards"] >= 5
    assert by_cat["industry"] >= 3
    assert by_cat["commercial"] >= 2
    # UAE makers are in the manufacturer set.
    assert any("UAE" in e[2] for e in entries if e[0] == "manufacturer")


def test_catalog_gated_off_for_unrelated_topic():
    assert public_web.catalog_for("solid state batteries for electric vehicles") == []
    assert public_web.catalog_for("waste heat recovery textile dyeing") == []


def test_category_filter():
    entries = public_web.catalog_for(TOPIC, ["standards"])
    assert entries and all(e[0] == "standards" for e in entries)
    assert all("full text is paid" in e[1] for e in entries)


def test_extract_text_strips_nav_and_scripts():
    html = """<html><head><title>T</title><script>var x=1</script></head><body>
    <nav>Home Products Contact navigation menu items here</nav>
    <p>Glass reinforced epoxy pipe withstands corrosive produced water service.</p>
    <p>Short</p><footer>Copyright footer text that is long enough to keep</footer>
    </body></html>"""
    text = public_web.extract_text(html)
    assert "Glass reinforced epoxy" in text
    assert "navigation" not in text
    assert "Copyright" not in text


def test_provider_defaults_include_public_web():
    assert "public_web" in DEFAULT_PROVIDER_IDS
    assert "public_web" in normalize_providers(None)
    assert "public_web" in normalize_providers(["public_web"])
    assert ResearchSettings(providers=["public_web"]).providers == ["public_web"]


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_fetch_public_sources_html_and_pdf_and_failure():
    public_web._cache.clear()
    public_web._robots.clear()

    def handler(request):
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(404, text="no")
        if "smithlinecomposites" in url:
            body = "<html><body>" + "".join(
                f"<p>GRP GRE composite pipe manufactured in Ras Al Khaimah UAE, line {i} with enough detail.</p>"
                for i in range(10)) + "</body></html>"
            return httpx.Response(200, text=body,
                                  headers={"content-type": "text/html"})
        return httpx.Response(500, text="boom")

    async def run():
        async with _client(handler) as client:
            return await public_web.fetch_public_sources(
                TOPIC, ["manufacturer"], client=client)

    papers, errors = asyncio.run(run())
    cats = {p.category for p in papers}
    assert cats == {"manufacturer"}
    assert all(p.provider == "public_web" and p.origin == "public_web" for p in papers)
    # PDF brochures become pdf sources without a fetch; failed HTML is an error, not a crash.
    assert any(p.pdf_url and p.pdf_url.endswith(".pdf") for p in papers)
    assert errors


def test_robots_disallow_skips_page():
    public_web._cache.clear()
    public_web._robots.clear()

    def handler(request):
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n",
                                  headers={"content-type": "text/plain"})
        return httpx.Response(200, text="<p>should not be fetched at all here</p>")

    entry = [e for e in public_web.CATALOG if "smithlinecomposites.com/" == e[3].split("//")[1]][0]

    async def run():
        async with _client(handler) as client:
            return await public_web._fetch_one(client, entry)

    paper, error = asyncio.run(run())
    assert paper is None
    assert error.startswith("public_web:robots:")


def test_truncate_keeps_public_pages_beyond_the_cut():
    """Monitoring checks cut to the top papers by score; public pages score low
    and were dropped, so manufacturer/standards signals never appeared."""
    from app.retrieval.models import Paper
    from app.retrieval.pipeline import _truncate
    papers = [Paper(title=f"Paper {i}", origin="openalex", provider="openalex")
              for i in range(60)]
    public = [Paper(title="Maker page", origin="public_web", provider="public_web",
                    category="manufacturer"),
              Paper(title="Standard scope", origin="public_web", provider="public_web",
                    category="standards")]
    kept = _truncate(papers + public, 50)
    assert len(kept) == 52
    assert {p.title for p in kept[-2:]} == {"Maker page", "Standard scope"}
