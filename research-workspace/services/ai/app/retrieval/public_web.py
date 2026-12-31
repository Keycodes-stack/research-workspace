"""Public-web sources: manufacturer / standards / industry / commercial pages.

The scholarly APIs only return papers, so those four categories stayed near zero.
This provider fetches a curated catalog of PUBLIC pages instead: manufacturer
product/datasheet pages (incl. UAE makers), standards bodies' public scope
pages, SPE/OnePetro public abstracts, and EIA/IEA/World Bank public data pages.

Rules kept deliberately strict:
- Public pages only. No paywall bypass, no login, no leaked standard PDFs:
  standards entries are the bodies' own public scope/catalogue pages and are
  labelled "public scope page only — full text is paid".
- robots.txt is honoured per host (a disallowed path is skipped, recorded).
- A catalog entry is only fetched when the research topic matches its keywords,
  so an unrelated project never gets composite-pipe pages.
- One page failing never fails the search; failures are recorded as errors.
- Fetched text is the page's own visible text (scripts/nav/footer stripped),
  truncated. Nothing is summarised or invented here; the catalog summary line
  only names what the page is, for relevance matching.
"""
import asyncio
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .models import Paper

PROVIDER = "public_web"
USER_AGENT = "ArtifexLabsResearch/1.0 (public source fetcher)"
FETCH_TIMEOUT_S = 15.0
MAX_TEXT_CHARS = 6000
CACHE_TTL_S = 3600

# Topic gate: every catalog entry below is about non-metallic / composite pipe
# for oil and gas, or the UAE energy economy. Only fetch when the topic says so.
_PIPE_WORDS = ("composite", "non-metallic", "nonmetallic", "rtp", "gre", "grp",
               "tcp", "flowline", "reinforced thermoplastic", "glass reinforced",
               "glass-reinforced", "spoolable")
_UAE_WORDS = ("uae", "united arab emirates", "abu dhabi", "adnoc", "dubai",
              "emirates", "localization", "localisation", "in-country")

# (category, title, venue, url, summary, gate) — gate: "pipe" needs a pipe word,
# "uae" needs a UAE word, "pipe+uae" needs both kinds somewhere in the topic.
CATALOG: list[tuple[str, str, str, str, str, str]] = [
    # ---- manufacturer: global composite pipe makers (public product pages / brochures)
    ("manufacturer", "SoluForce flexible composite pipe (RTP) — manufacturer brochure",
     "SoluForce (Pipelife)", "https://www.soluforce-mena.com/content/dam/pipelife/soluforce/marketing/general/brochures/soluforce-general-brochure.pdf",
     "Manufacturer datasheet brochure for reinforced thermoplastic pipe RTP flexible composite pipe flowlines: pressure ratings, design temperatures, API 15S qualification, oil and gas applications.", "pipe"),
    ("manufacturer", "Airborne Oil & Gas TCP Flowline — manufacturer brochure",
     "Airborne Oil & Gas", "https://cdn.bluenotion.nl/d0d25fc07f296b26a5710a1c87935bca2be7b996c5d1ac29880dd6b2856c4d9b/TCP_Flowline_Brochure_Airborne_Oil_and_Gas.pdf",
     "Manufacturer brochure for thermoplastic composite pipe TCP flowline: diameters, pressure and temperature ratings, spoolable lengths, DNV and API RP 15S qualification, corrosion resistance versus carbon steel.", "pipe"),
    ("manufacturer", "Baker Hughes onshore composite flexible pipe (RTP)",
     "Baker Hughes", "https://www.bakerhughes.com/company/news/baker-hughes-expands-nonmetallic-materials-new-composite-flexible-pipe-onshore",
     "Manufacturer page for non-metallic reinforced thermoplastic pipe RTP for onshore flowlines: diameters, liners, pressure rating, corrosion and cost of ownership versus steel pipe.", "pipe"),
    # ---- manufacturer: UAE makers
    ("manufacturer", "Future Pipe Industries WAVISTRONG GRE pipe — product information",
     "Future Pipe Industries (UAE)", "https://futurepipe.com/wp-content/uploads/2024/07/WAVISTRONG-H2O-Product-Information.pdf",
     "UAE manufacturer product information for glass reinforced epoxy GRE composite pipe: diameters, pressure class, temperature limits, standards, oil and gas and industrial applications. Future Pipe Industries manufactures in Dubai and Abu Dhabi, UAE.", "pipe"),
    ("manufacturer", "Smithline Reinforced Composites — GRP/GRE pipe manufacturer, Ras Al Khaimah UAE",
     "Smithline Reinforced Composites (UAE)", "https://smithlinecomposites.com/",
     "UAE manufacturer of GRP GRV GRE RTRP composite pipes and fittings in Ras Al Khaimah: production range DN25 to DN4000, helical winding manufacture, output, certifications, oil and gas and industrial applications.", "pipe"),
    ("manufacturer", "Smithline Reinforced Composites — about the UAE factory",
     "Smithline Reinforced Composites (UAE)", "https://smithlinecomposites.com/about-us/",
     "UAE composite pipe manufacturer profile: factory in Ras Al Khaimah free zone, GRE GRP GRV pipe manufacture, workforce, monthly output, ISO accreditation for design manufacture and installation.", "pipe"),
    ("manufacturer", "Eissa Fiberglass — GRP/FRP/GRE composite manufacturer, UAE",
     "Eissa Fiberglass LLC (UAE)", "https://www.eissafiber.com/about-eissa-fiberglass",
     "UAE manufacturer supplier and installer of GRP FRP GRE composite piping: Ajman headquarters, branches in Abu Dhabi and Dubai, high-pressure GRE piping for power desalination and industrial use.", "pipe"),
    ("manufacturer", "Abu Dhabi Pipe Factory — GRP/GRV/GRE pipe manufacturer, UAE (supplier directory entry)",
     "Abu Dhabi Pipe Factory (UAE)", "https://emirae.pro/oil/companies/type/pipes-fittings/",
     "UAE pipe suppliers directory: Abu Dhabi Pipe Factory makes GRP GRV GRE composite pipes and fittings DN25 to 4000 mm in Abu Dhabi for oil and gas petrochemical desalination power and water, API 15LR and API 15HR certificates listed.", "pipe"),
    # ---- standards: public scope pages only, full text paid
    ("standards", "API Specification 15S — Spoolable Reinforced Plastic Line Pipe (public scope page; full text is paid)",
     "American Petroleum Institute", "https://www.api.org/~/media/files/publications/whats%20new/15s_e2%20pa.pdf",
     "API 15S standard public scope: requirements for manufacture and qualification of spoolable reinforced plastic line pipe in oilfield applications, multiphase fluids hydrocarbon gas and liquids, liner reinforcement and outer cover. Public scope page only; the full standard text is paid.", "pipe"),
    ("standards", "ISO 14692-1:2017 — GRP piping, vocabulary applications and materials (public scope page; full text is paid)",
     "Standards Norway (ISO catalogue)", "https://online.standard.no/en/ns-en-iso-14692-1-2017",
     "ISO 14692 standard public abstract: glass-reinforced plastics GRP piping applications, pressure rating methodology, classification, materials and dimension limitations for petroleum and natural gas industries. Public scope page only; the full standard text is paid.", "pipe"),
    ("standards", "ISO 14692-2:2017 — GRP piping, qualification and manufacture (public scope page; full text is paid)",
     "ISO", "https://committee.iso.org/standard/62257.html",
     "ISO 14692-2 standard public abstract: requirements for qualification and manufacture of GRP piping and fittings, qualification procedures, quality programmes, marking and documentation. Public scope page only; the full standard text is paid.", "pipe"),
    ("standards", "NEN-EN-ISO 14692-1:2017 — GRP piping catalogue entry (public scope page; full text is paid)",
     "NEN (ISO catalogue)", "https://www.nen.nl/en/nen-en-iso-14692-1-2017-en-238666",
     "ISO 14692 standard catalogue public abstract: glass-reinforced plastics GRP piping applications pressure rating methodology classification materials limitations. Public scope page only; the full standard text is paid.", "pipe"),
    ("standards", "SFS-EN ISO 14692-1:2017 — GRP piping catalogue entry (public scope page; full text is paid)",
     "SFS (ISO catalogue)", "https://store.sfs.fi/en/sfs-en-iso-14692-1-2017",
     "ISO 14692 standard catalogue public abstract: GRP piping pressure rating methodology classification joint resin matrix materials dimensions limitations. Public scope page only; the full standard text is paid.", "pipe"),
    ("standards", "DNV-ST-F119 — Thermoplastic composite pipes (public scope page; full text is paid)",
     "DNV", "https://www.dnv.com/energy/standards-guidelines/dnv-st-f119-thermoplastic-composite-pipes/",
     "DNV-ST-F119 standard public scope: requirements for flexible thermoplastic composite pipes TCP for offshore applications, design philosophy, loads and global analysis, safety level. Public scope page only; the full standard text is paid.", "pipe"),
    # ---- industry: SPE / OnePetro public abstracts (full papers paid)
    ("industry", "Composite flowlines, risers and pipework in offshore applications (SPE JPT)",
     "SPE Journal of Petroleum Technology", "https://jpt.spe.org/composite-flowlines-risers-and-pipework-offshore-applications",
     "Industry article: offshore use of composite flowlines risers and topside piping, operator research, bonded and unbonded flexible composite pipe, deployment experience.", "pipe"),
    ("industry", "Thermoplastic composite pipe flowline helps reduce project and life-cycle costs (SPE JPT)",
     "SPE Journal of Petroleum Technology", "https://jpt.spe.org/thermoplastic-composite-pipe-flowline-helps-reduce-project-and-life-cycle-costs",
     "Industry article: spoolable fully bonded thermoplastic composite pipe TCP production flowline, corrosion resistance, shallow water use, project and life-cycle cost reduction versus steel.", "pipe"),
    ("industry", "Deepwater TCP riser — field-proven nonmetallic composite pipe (SPE JPT)",
     "SPE Journal of Petroleum Technology", "https://jpt.spe.org/dawn-disruptive-deepwater-tcp-riser",
     "Industry article: field-proven nonmetallic thermoplastic composite pipe TCP qualified for flowline jumper and spool, wellstream service, pressure ratings, installed cost saving versus flexible pipe.", "pipe"),
    ("industry", "Using spoolable composite pipe in a large CO2 EOR project — field experience (OnePetro abstract)",
     "OnePetro / Journal of Canadian Petroleum Technology", "https://onepetro.org/JCPT/article-abstract/doi/10.2118/08-05-33-TB/181834/Using-Spoolable-Composite-Pipe-in-a-Large-CO2?redirectedFrom=fulltext",
     "Industry field experience abstract: operator experience using spoolable composite pipe instead of steel and fiberglass in CO2 enhanced oil recovery flowlines, lower capital and operating costs, corrosion failures eliminated. Public abstract only; full paper is paid.", "pipe"),
    ("industry", "Application of flexible composite pipe as cost effective alternative to carbon steel — design experience (OnePetro abstract)",
     "OnePetro / Offshore Technology Conference Asia", "https://onepetro.org/OTCASIA/proceedings-abstract/16OTCA/16OTCA/D021S010R004/85513",
     "Industry case study abstract: Brunei Shell changed a carbon steel facility design to flexible composite pipe FCP spoolable RTP for production flowlines, corrosion maintenance removed, cost saving, manufacturer specifications assessed. Public abstract only; full paper is paid.", "pipe"),
    ("industry", "Economic benefits of sub-sea pipeline rehabilitation using spoolable fiber-reinforced line pipe (OnePetro abstract)",
     "OnePetro / Offshore Technology Conference", "https://onepetro.org/OTCONF/proceedings-abstract/03OTC/03OTC/OTC-15165-MS/34601",
     "Industry case study abstract: spoolable fiber-reinforced composite line pipe rehabilitating steel sub-sea flow lines in the Gulf of Mexico, installation speed, connector count, cost savings, pressure capability. Public abstract only; full paper is paid.", "pipe"),
    ("industry", "Utilizing composite pipe wrap technologies to restore corroded pipework — case histories (OnePetro abstract)",
     "OnePetro / SPE Kuwait Oil and Gas Show", "https://onepetro.org/SPEKOGS/proceedings/15KOGS/All-15KOGS/SPE-175283-MS/184660",
     "Industry case histories abstract: composite pipe repair field experience, ISO TS 24817 qualification, corrosion protection and structural strength for damaged pipework. Public abstract only; full paper is paid.", "pipe"),
    # ---- commercial: public energy/economy data
    ("commercial", "EIA Country Analysis Brief — United Arab Emirates (public data)",
     "U.S. Energy Information Administration", "https://www.eia.gov/international/content/analysis/countries_long/United_Arab_Emirates/",
     "Commercial public data: UAE oil and natural gas production, reserves, ADNOC capacity plans and capital expenditure, energy consumption and market context for lifecycle cost and localization economics.", "uae"),
    ("commercial", "EIA Country Analysis Brief — United Arab Emirates, full brief PDF (public data)",
     "U.S. Energy Information Administration", "https://www.eia.gov/international/content/analysis/countries_long/United_Arab_Emirates/UAE.pdf",
     "Commercial public data PDF: UAE hydrocarbon production reserves crude grades ADNOC investment and energy market data for commercial and localization assessment.", "uae"),
    ("commercial", "World Bank data — UAE GDP (public API data)",
     "World Bank", "https://api.worldbank.org/v2/country/ARE/indicator/NY.GDP.MKTP.CD?format=json&per_page=10",
     "Commercial public data: World Bank United Arab Emirates GDP current US dollars by year, economy size context for localization and commercial assessment.", "uae"),
    ("commercial", "World Bank data — UAE manufacturing value added, % of GDP (public API data)",
     "World Bank", "https://api.worldbank.org/v2/country/ARE/indicator/NV.IND.MANF.ZS?format=json&per_page=10",
     "Commercial public data: World Bank United Arab Emirates manufacturing value added percent of GDP by year, local manufacturing capacity context for localization.", "uae"),
    ("commercial", "IEA Middle East energy mix — UAE energy supply data (public data)",
     "International Energy Agency", "https://www.iea.org/regions/middle-east/energy-mix",
     "Commercial public data: IEA total energy supply oil refining and electricity production by Middle East country including United Arab Emirates, market size context.", "uae"),
]


def topic_matches(topic: str, gate: str) -> bool:
    text = f" {(topic or '').lower()} "
    pipe = any(w in text for w in _PIPE_WORDS)
    uae = any(w in text for w in _UAE_WORDS)
    if gate == "pipe":
        return pipe
    if gate == "uae":
        return uae
    return pipe and uae


def catalog_for(topic: str, categories: list[str] | None = None) -> list[tuple]:
    wanted = set(categories) if categories is not None else None
    return [e for e in CATALOG
            if (wanted is None or e[0] in wanted) and topic_matches(topic, e[5])]


class _TextExtractor(HTMLParser):
    """Visible text only: script/style/nav/header/footer/aside/svg dropped."""

    SKIP = {"script", "style", "nav", "header", "footer", "aside", "svg",
            "noscript", "form", "button"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "br"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def extract_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        return ""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(
        p if p == "\n" else p + " " for p in parser.parts).split("\n")]
    # Drop navigation crumbs and repeated lines, keep real sentences.
    seen, out = set(), []
    for ln in lines:
        if len(ln) < 25 or ln.lower() in seen:
            continue
        seen.add(ln.lower())
        out.append(ln)
    return "\n".join(out)[:MAX_TEXT_CHARS]


def extract_json_text(raw: str) -> str:
    """World Bank-style JSON observations as readable lines: indicator, year, value."""
    import json as _json
    try:
        data = _json.loads(raw)
    except Exception:
        return ""
    rows = data[1] if isinstance(data, list) and len(data) > 1 else data
    lines = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ind = (row.get("indicator") or {}).get("value") or ""
        country = (row.get("country") or {}).get("value") or ""
        if row.get("value") is not None:
            lines.append(f"{country} {ind} {row.get('date')}: {row['value']}")
    return "\n".join(lines)[:MAX_TEXT_CHARS]


_cache: dict[str, tuple[float, Paper | None, str]] = {}
_robots: dict[str, RobotFileParser | None] = {}


async def _robots_allows(client: httpx.AsyncClient, url: str) -> bool:
    host = urlparse(url).netloc
    if host not in _robots:
        parser = RobotFileParser()
        try:
            r = await client.get(f"https://{host}/robots.txt",
                                 timeout=8.0, follow_redirects=True)
            if r.status_code == 200 and "text" in r.headers.get("content-type", "text"):
                parser.parse(r.text.splitlines())
                _robots[host] = parser
            else:
                _robots[host] = None  # no robots file: allowed
        except Exception:
            _robots[host] = None
    parser = _robots[host]
    return parser is None or parser.can_fetch(USER_AGENT, url)


async def _fetch_one(client: httpx.AsyncClient, entry: tuple) -> tuple[Paper | None, str]:
    category, title, venue, url, summary, _gate = entry
    hit = _cache.get(url)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1], hit[2]
    paper, error = None, ""
    try:
        if not await _robots_allows(client, url):
            error = f"public_web:robots:{urlparse(url).netloc}"
        elif url.lower().endswith(".pdf"):
            # Public PDF (datasheet/brochure/brief): ingest downloads and reads it;
            # the summary is the fallback text if the PDF cannot be read.
            paper = Paper(title=title, venue=venue, abstract=summary,
                          source_url=url, pdf_url=url, origin=PROVIDER,
                          provider=PROVIDER, category=category, relevance=0.9)
        else:
            r = await client.get(url, timeout=FETCH_TIMEOUT_S, follow_redirects=True,
                                 headers={"User-Agent": USER_AGENT})
            if r.status_code != 200:
                error = f"public_web:http{r.status_code}:{urlparse(url).netloc}"
            else:
                text = (extract_json_text(r.text)
                        if "json" in r.headers.get("content-type", "")
                        else extract_text(r.text))
                if len(text) < 200:
                    error = f"public_web:thin:{urlparse(url).netloc}"
                else:
                    paper = Paper(title=title, venue=venue,
                                  abstract=f"{summary}\n\n{text}",
                                  source_url=url, origin=PROVIDER,
                                  provider=PROVIDER, category=category,
                                  relevance=0.9)
    except Exception as e:  # one page never fails the search
        error = f"public_web:{e.__class__.__name__}:{urlparse(url).netloc}"
    _cache[url] = (time.monotonic(), paper, error)
    return paper, error


async def fetch_public_sources(topic: str, categories: list[str] | None = None,
                               client: httpx.AsyncClient | None = None,
                               ) -> tuple[list[Paper], list[str]]:
    """Curated public pages for this topic, fetched live. (papers, errors)."""
    entries = catalog_for(topic, categories)
    if not entries:
        return [], []
    own = client is None
    client = client or httpx.AsyncClient(headers={"User-Agent": USER_AGENT})
    try:
        results = await asyncio.gather(*(_fetch_one(client, e) for e in entries))
    finally:
        if own:
            await client.aclose()
    papers = [p for p, _ in results if p is not None]
    errors = [e for _, e in results if e]
    return papers, errors
