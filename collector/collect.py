"""land.co.ls ad collector.

Runs on GitHub Actions (see .github/workflows/collect.yml). For each source in
sources.json:
  * mode "link"    -> added to feed.json as a property-site link (no ad content).
  * mode "collect" -> list pages are read politely, each ad page is checked
                      against robots.txt, and only facts are kept: type, deal,
                      price, size, place and the link back. No photos or
                      descriptions are copied; the short summary is written here.
Writes ../feed.json, which the widget reads.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse, urlencode, urlunparse, parse_qsl

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FEED = ROOT / "feed.json"
STATE = HERE / "state.json"          # first-seen dates per ad
GEOCACHE = HERE / "geocache.json"    # town -> [lat, lng]
BRAND = HERE / "brand.json"          # site -> detected brand colour (re-checked monthly)
STALE_DAYS = 3                        # keep a failed source's ads this long

# Known towns first, so OpenStreetMap is only asked about new places.
KNOWN_PLACES = {
    "ladybrand": [-29.195, 27.459], "ficksburg": [-28.875, 27.876], "clocolan": [-28.913, 27.566],
    "fouriesburg": [-28.620, 28.208], "wepener": [-29.731, 27.035], "zastron": [-30.302, 27.084],
    "matatiele": [-30.343, 28.806], "hobhouse": [-29.528, 27.142], "marquard": [-28.666, 27.429],
    "maseru": [-29.315, 27.486], "maputsoe": [-28.886, 27.900], "teyateyaneng": [-29.149, 27.749],
    "mafeteng": [-29.823, 27.237], "mohales hoek": [-30.151, 27.477], "leribe": [-28.872, 28.046],
    "hlotse": [-28.872, 28.046], "roma": [-29.448, 27.722], "morija": [-29.627, 27.509], "mazenod": [-29.405, 27.553],
    "quthing": [-30.400, 27.702], "qachas nek": [-30.115, 28.687], "butha-buthe": [-28.766, 28.250],
    "mokhotlong": [-29.290, 29.065], "thaba-tseka": [-29.522, 28.608], "semonkong": [-29.850, 28.050],
}
# Lesotho places as they appear in ads -> the town shown on the map (Maseru suburbs map to Maseru)
LS_PLACES = [
    ("maseru west", "Maseru"), ("thetsane", "Maseru"), ("ha thetsane", "Maseru"), ("ha abia", "Maseru"), ("ha pena-pena", "Maseru"),
    ("ha pena pena", "Maseru"), ("lithabaneng", "Maseru"), ("khubetsoana", "Maseru"), ("masowe", "Maseru"), ("ha foso", "Maseru"),
    ("ha tsolo", "Maseru"), ("thamae", "Maseru"), ("hillsview", "Maseru"), ("ha matala", "Maseru"), ("qoaling", "Maseru"),
    ("ha mabote", "Maseru"), ("motimposo", "Maseru"), ("ha hoohlo", "Maseru"), ("ha seoli", "Maseru"), ("sea point", "Maseru"),
    ("upper thamae", "Maseru"), ("lower thamae", "Maseru"), ("ha leqele", "Maseru"), ("ha tikoe", "Maseru"), ("borokhoaneng", "Maseru"),
    ("mikaeleng", "Roma"), ("roma", "Roma"), ("morija", "Morija"), ("mazenod", "Mazenod"), ("semonkong", "Semonkong"),
    ("teyateyaneng", "Teyateyaneng"), ("berea", "Teyateyaneng"), ("maputsoe", "Maputsoe"), ("hlotse", "Hlotse"), ("leribe", "Hlotse"),
    ("mafeteng", "Mafeteng"), ("mohale's hoek", "Mohales Hoek"), ("mohales hoek", "Mohales Hoek"), ("quthing", "Quthing"),
    ("qacha's nek", "Qachas Nek"), ("qachas nek", "Qachas Nek"), ("qs nek", "Qachas Nek"), ("butha-buthe", "Butha-Buthe"),
    ("butha buthe", "Butha-Buthe"), ("mokhotlong", "Mokhotlong"), ("thaba-tseka", "Thaba-Tseka"), ("thaba tseka", "Thaba-Tseka"),
    ("maseru", "Maseru"),
]


def log(*a):
    print(*a, flush=True)


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------------------------------------------------------------- fetching
class Fetcher:
    def __init__(self, user_agent: str, delay: float):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": user_agent, "Accept-Language": "en-ZA,en;q=0.8"})
        self.ua = user_agent
        self.delay = delay
        self.robots: dict[str, robotparser.RobotFileParser | None] = {}
        self.last = 0.0

    def allowed(self, url: str) -> bool:
        host = urlparse(url).scheme + "://" + urlparse(url).netloc
        if host not in self.robots:
            rp = robotparser.RobotFileParser()
            try:
                r = self.s.get(host + "/robots.txt", timeout=20)
                if r.status_code >= 400 and r.status_code != 404:
                    self.robots[host] = None      # can't read the rules: be safe, don't collect
                else:
                    rp.parse(r.text.splitlines() if r.status_code == 200 else [])
                    self.robots[host] = rp
            except requests.RequestException:
                self.robots[host] = None
        rp = self.robots[host]
        return bool(rp and rp.can_fetch(self.ua, url))

    def get(self, url: str) -> str | None:
        if not self.allowed(url):
            host = urlparse(url).scheme + "://" + urlparse(url).netloc
            log("  robots.txt could not be read:" if self.robots.get(host) is None else "  robots.txt disallows:", url)
            return None
        wait = self.delay - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        try:
            r = self.s.get(url, timeout=30)
        except requests.RequestException as e:
            log("  request failed:", url, e)
            return None
        if r.status_code == 429 or r.status_code >= 500:
            log("  site busy/refused", r.status_code, url)
            return None
        if r.status_code != 200:
            log("  status", r.status_code, url)
            return None
        return r.text


# ---------------------------------------------------------------- parsing
TYPE_MAP = [
    (("vacant-land", "vacant land", "plot", "stand", "erf"), ("Residential", "Vacant land")),
    (("farm", "smallholding", "agricultural"), ("Agricultural", "Not stated")),
    (("industrial", "warehouse", "factory"), ("Industrial", "Not stated")),
    (("commercial", "business", "retail", "office", "shop"), ("Commercial", "Not stated")),
    (("guest-house", "guesthouse", "lodge", "hotel"), ("Hospitality", "Not stated")),
    (("house", "apartment", "flat", "townhouse", "cluster", "duplex", "residential"), ("Residential", "Not stated")),
]
TYPE_WORDS = {"vacant-land": "Vacant land", "farm": "Farm", "smallholding": "Smallholding", "house": "House",
              "apartment": "Apartment", "flat": "Flat", "townhouse": "Townhouse", "commercial": "Commercial property",
              "industrial": "Industrial property", "business": "Business property", "guest-house": "Guest house",
              "retail": "Retail property", "office": "Office", "cluster": "Cluster home", "duplex": "Duplex"}


def classify(text: str):
    t = text.lower()
    for words, out in TYPE_MAP:
        if any(w in t for w in words):
            if out[0] == "Residential" and out[1] == "Vacant land" and ("commercial" in t or "business" in t):
                return ("Commercial", "Vacant land")
            return out
    return ("Residential", "Not stated")


def num(s: str) -> float | None:
    s = re.sub(r"[^\d.,]", "", s or "")
    if not s:
        return None
    if s.count(",") and s.count("."):
        s = s.replace(",", "")
    elif s.count(",") == 1 and len(s.split(",")[1]) <= 2:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def json_ld(soup: BeautifulSoup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                out.append(d)
                for v in d.values():
                    if isinstance(v, (dict, list)):
                        stack.extend(v if isinstance(v, list) else [v])
    return out


def path_parts(url: str):
    """MyProperty-style detail URL: /en-za/for-sale/{type}/{province}/{town}/{suburb}/.../{id}"""
    parts = [p for p in urlparse(url).path.split("/") if p and p != "en-za"]
    deal = "Rent" if "to-rent" in parts else "Sale"
    try:
        i = parts.index("for-sale" if deal == "Sale" else "to-rent")
        ptype, province, town = parts[i + 1], parts[i + 2], parts[i + 3]
        suburb = parts[i + 4] if len(parts) > i + 5 else ""
    except (ValueError, IndexError):
        ptype, province, town, suburb = "", "", "", ""
    return deal, ptype, province, town, suburb


def titled(slug: str) -> str:
    return " ".join(w.capitalize() for w in slug.replace("-", " ").split())


def parse_detail(html: str, url: str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.get_text(" ").split())
    deal, ptype, province, town, suburb = path_parts(url)

    price = cur = None
    for d in json_ld(soup):
        offers = d.get("offers")
        offers = offers[0] if isinstance(offers, list) and offers else offers
        if isinstance(offers, dict) and offers.get("price"):
            price = num(str(offers.get("price")))
            cur = offers.get("priceCurrency") or "ZAR"
            break
    poa = bool(re.search(r"\bPOA\b|price on application", text, re.I))
    if price is None and not poa:
        m = re.search(r"\bR\s?(\d{1,3}(?:[ ,\u00a0]\d{3})+|\d{4,})", text)
        if m:
            price, cur = num(m.group(1)), "ZAR"

    size = None
    m = re.search(r"([\d][\d.,\s]*)\s*(m²|m2|sqm|ha)\s*(?:land|erf|stand)", text, re.I) \
        or re.search(r"(?:land|erf|stand)\s*(?:size)?\s*:?\s*([\d][\d.,\s]*)\s*(m²|m2|sqm|ha)", text, re.I) \
        or re.search(r"([\d][\d.,]*)\s*(m²|m2|sqm|ha)\b", text, re.I)
    if m:
        v = num(m.group(1))
        if v:
            size = v * 10000 if m.group(2).lower() == "ha" else v

    use, cond = classify(f"{ptype} {soup.title.string if soup.title else ''}")
    if not town:
        return None
    place = titled(suburb) if suburb and titled(town).lower() not in titled(suburb).lower() else titled(town)
    kind = TYPE_WORDS.get(ptype, titled(ptype) or "Property")
    title = f"{kind} {'to rent' if deal == 'Rent' else 'for sale'} in {place}"
    loc = f"{titled(suburb)}, {titled(town)}" if suburb and titled(town).lower() not in titled(suburb).lower() else titled(town)
    size_txt = f"{round(size):,}".replace(",", " ") if size else ""
    summary = f"{kind} {'to rent' if deal == 'Rent' else 'for sale'} in {loc}" + (f", about {size_txt} m²." if size else ".")
    return {
        "title": title, "loc": loc, "town": titled(town), "deal": deal, "use": use, "cond": cond,
        "size": round(size) if size else None, "price": price, "cur": (cur or "ZAR") if price else "ZAR",
        "per": "month" if deal == "Rent" and price else None, "desc": summary, "url": url,
    }


def find_links(html: str, base: str, pattern: re.Pattern, domain: str):
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"].strip()).split("#")[0]
        pu = urlparse(u)
        if not pu.netloc.endswith(domain):
            continue
        tail = pu.path + (("?" + pu.query) if pu.query else "")
        if pattern.search(tail):
            yield u


PRICE_RE = re.compile(r"(?<![A-Za-z])(LSL|ZAR|M|R)\s?(\d{1,3}(?:[ ,\u00a0]\d{3})+(?:\.\d{2})?|\d{4,}(?:\.\d{2})?)")
SIZE_RE = [
    (re.compile(r"([\d][\d,.\s]*)\s*(?:m²|m2|sqm|sq\.?\s?m\b|square\s+met(?:er|re)s?)", re.I), 1.0),
    (re.compile(r"([\d][\d,.]*)\s*(?:acres?|ac\b)", re.I), 4046.86),
    (re.compile(r"([\d][\d,.]*)\s*(?:ha|hectares?)\b", re.I), 10000.0),
]
KIND_WORDS = [("tsimo", "Field (tsimo)", "Agricultural", "Vacant land"), ("farm", "Farm", "Agricultural", "Not stated"),
              ("plot", "Site", "Residential", "Vacant land"), ("site", "Site", "Residential", "Vacant land"), ("stand", "Site", "Residential", "Vacant land"),
              ("land", "Land", "Residential", "Vacant land"), ("apartment", "Apartment", "Residential", "Not stated"),
              ("flat", "Flat", "Residential", "Not stated"), ("townhouse", "Townhouse", "Residential", "Not stated"),
              ("office", "Office", "Commercial", "Not stated"), ("shop", "Shop", "Commercial", "Not stated"), ("retail", "Retail space", "Commercial", "Not stated"),
              ("warehouse", "Warehouse", "Industrial", "Not stated"), ("industrial", "Industrial property", "Industrial", "Not stated"),
              ("commercial", "Commercial property", "Commercial", "Not stated"), ("guest house", "Guest house", "Hospitality", "Not stated"),
              ("lodge", "Lodge", "Hospitality", "Not stated"), ("house", "House", "Residential", "Not stated"), ("home", "House", "Residential", "Not stated")]


def parse_generic(html: str, url: str, list_deal: str | None, cut_similar: bool = True) -> dict | None:
    """For agency sites without a fixed URL layout: reads the ad's heading area for facts only."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        t.decompose()
    h1 = soup.find("h1")
    heading = " ".join((h1.get_text(" ") if h1 else (soup.title.string if soup.title else "")).replace("_", " ").split())
    body = " ".join(soup.get_text(" ").replace("_", " ").split())
    i = body.find(heading) if heading else -1
    window = body[i:i + 1800] if i >= 0 else body[:2500]
    # stop before other properties shown under the ad (similar / related / latest listings)
    cut = re.search(r"\b(similar (?:listings|properties)|related (?:listings|properties)|other properties|you may also like|"
                    r"featured (?:listings|properties)|recent (?:listings|properties)|latest (?:listings|properties)|more properties)\b", window, re.I)
    full_window = window
    if cut_similar and cut and cut.start() > len(heading):
        window = window[:cut.start()]
    low = (heading + " " + window).lower()

    if re.search(r"\bsold\b", low) and not re.search(r"now selling|for sale", low):
        log("  skipped (sold):", url); return None
    rent_cue = re.search(r"\bto (?:let|rent)\b|for rent|\brental\b|per month|/month|p/m\b|monthly", low)
    sale_cue = re.search(r"\bfor sale\b|now selling", heading.lower())
    rent_head = re.search(r"\bto (?:let|rent)\b|for rent|\brental\b", heading.lower())
    if sale_cue: deal = "Sale"                       # the ad's own title wins
    elif rent_head: deal = "Rent"
    elif list_deal: deal = list_deal                  # then the list it came from (for-sale / to-rent page)
    else: deal = "Rent" if rent_cue else "Sale"       # then words in the ad
    kind, use, cond = "Property", "Residential", "Not stated"
    hit = next(((k, u, c) for w, k, u, c in KIND_WORDS if re.search(r"\b" + re.escape(w) + r"s?\b", heading.lower())), None)
    if not hit:   # otherwise the type word that comes first in the ad's text
        pos = [(m.start(), (k, u, c)) for w, k, u, c in KIND_WORDS for m in [re.search(r"\b" + re.escape(w) + r"s?\b", low[:500])] if m]
        hit = min(pos)[1] if pos else None
    if hit:
        kind, use, cond = hit
    if cond == "Vacant land" and kind != "Field (tsimo)" and re.search(r"\bbed(?:room)?s?\b", low[:600]):
        kind, use, cond = "House", "Residential", "Not stated"   # bedrooms mean it's a home, not an empty site

    price = cur = None
    if not re.search(r"\bPOA\b|price on (?:application|request)", window, re.I):
        m = PRICE_RE.search(window)
        if m:
            price = num(m.group(2)); cur = "LSL" if m.group(1) in ("M", "LSL") else "ZAR"
    size = None
    plot = re.search(r"\b(?:site|stand|plot|erf|land)\b[^0-9]{0,25}([\d][\d,.]*)\s*(m²|m2|sqm|square\s+met(?:er|re)s?|acres?|ha|hectares?)", window, re.I)
    if plot and num(plot.group(1)):   # prefer the plot size over a building's floor area
        unit = plot.group(2).lower()
        size = num(plot.group(1)) * (4046.86 if unit.startswith("acre") else 10000.0 if unit in ("ha", "hectare", "hectares") else 1.0)
    for rx, mult in ([] if size else SIZE_RE):
        m = rx.search(window)
        if m and num(m.group(1)):
            size = num(m.group(1)) * mult
            break

    place, town = None, None
    # labelled fields first (Area:, Suburb:, Location:, City:), then the heading, then the earliest place in the ad text
    labelled = " ".join(m.group(1) for m in re.finditer(r"\b(?:area|suburb|location|neighbourhood|neighborhood|address|city|town|district)\s*:\s*([^:]{2,40}?)(?=\s+[A-Z][a-z]+\s*:|$)", window))
    for scope in (labelled.lower(), heading.lower(), low, full_window.lower()):
        hits = [(m.start(), -len(name), name, t) for name, t in LS_PLACES for m in [re.search(r"\b" + re.escape(name) + r"\b", scope)] if m]
        specific = [h for h in hits if h[2] not in ("maseru",)] or hits
        if specific:
            _, _, name, t = min(specific)
            place, town = " ".join("-".join(x.capitalize() for x in w.split("-")) for w in name.replace("'", "").split()), t
            break
    if not town:
        log("  skipped (no Lesotho place found):", url, "| heading:", heading[:60]); return None
    loc = place if place.lower() == town.lower() else f"{place}, {town}"
    what = f"{kind} {'to rent' if deal == 'Rent' else 'for sale'}"
    size_txt = f"{round(size):,}".replace(",", " ") if size else ""
    return {
        "title": f"{what} in {loc}", "loc": loc, "town": town, "deal": deal, "use": use, "cond": cond,
        "size": round(size) if size else None, "price": price, "cur": cur or "LSL",
        "per": "month" if deal == "Rent" and price else None,
        "desc": f"{what} in {loc}" + (f", about {size_txt} m²." if size else "."), "url": url,
    }


def _rgb(hexv: str):
    h = hexv.lstrip("#")
    if len(h) == 3: h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def brand_colour(html: str, base: str, fetch: "Fetcher") -> str | None:
    """The site's dominant brand colour: its theme-color, else the most used saturated colour in its CSS."""
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", attrs={"name": "theme-color"})
    if meta and re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", (meta.get("content") or "").strip()):
        return meta["content"].strip().lower()
    css = " ".join(t.get_text() for t in soup.find_all("style")) + " " + " ".join(t.get("style", "") for t in soup.find_all(style=True))
    host = urlparse(base).netloc
    sheets = [urljoin(base, l["href"]) for l in soup.find_all("link", href=True) if "stylesheet" in (l.get("rel") or [])]
    for href in [h for h in sheets if urlparse(h).netloc == host and not re.search(r"font|icon|bootstrap|wp-includes|plugins", h)][:2]:
        css += " " + (fetch.get(href) or "")
    counts = {}
    for m in re.finditer(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b|rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", css):
        rgb = _rgb(m.group(1)) if m.group(1) else tuple(int(m.group(i)) for i in (2, 3, 4))
        mx, mn = max(rgb), min(rgb)
        if mx < 40 or mn > 215 or (mx - mn) < 60:      # skip black, white and greys
            continue
        key = "#%02x%02x%02x" % rgb
        counts[key] = counts.get(key, 0) + 1
    return max(counts, key=counts.get) if counts else None


def with_page(url: str, param: str, n: int) -> str:
    if n <= 1:
        return url
    u = urlparse(url)
    q = dict(parse_qsl(u.query))
    q[param] = str(n)
    return urlunparse(u._replace(query=urlencode(q)))


# ---------------------------------------------------------------- geocoding
def geocode(town: str, country: str, cache: dict, fetch: Fetcher) -> list | None:
    key = f"{town.lower()}|{country.lower()}"
    if town.lower() in KNOWN_PLACES:
        return KNOWN_PLACES[town.lower()]
    if town.lower().replace("-", " ") in KNOWN_PLACES:
        return KNOWN_PLACES[town.lower().replace("-", " ")]
    if key in cache:
        return cache[key]
    # OpenStreetMap Nominatim: max 1 request a second, results cached in geocache.json
    time.sleep(1.2)
    try:
        r = fetch.s.get("https://nominatim.openstreetmap.org/search",
                        params={"q": f"{town}, {country}", "format": "json", "limit": 1}, timeout=20)
        res = r.json() if r.status_code == 200 else []
        cache[key] = [round(float(res[0]["lat"]), 4), round(float(res[0]["lon"]), 4)] if res else None
    except Exception:
        cache[key] = None
    return cache[key]


# ---------------------------------------------------------------- main
def run() -> int:
    cfg = load_json(HERE / "sources.json", {})
    fetch = Fetcher(cfg.get("user_agent", "landcolsBot/1.0"), float(cfg.get("request_delay_seconds", 4)))
    state = load_json(STATE, {})
    brand = load_json(BRAND, {})
    cache = load_json(GEOCACHE, {})
    old = load_json(FEED, {})
    old_ads = old.get("ads", []) if isinstance(old, dict) else []
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()

    ads, sites, report = [], [], []
    only = {x.strip() for x in os.environ.get("COLLECT_ONLY", "").split(",") if x.strip()}
    dry = os.environ.get("DRY_RUN") == "1"
    for src in cfg.get("sources", []):
        if only and src["id"] not in only:
            continue
        if src.get("mode") == "link":
            s = dict(src["link"]); s.update({"id": "site-" + src["id"], "source": src["domain"]})
            s.setdefault("country", ""); s.setdefault("region", "WORLD")
            sites.append(s)
            report.append(f"{src['name']}: link only ({src['rules']['terms']})")
            continue
        if src.get("mode") != "collect":
            continue
        log(f"Collecting {src['name']}")
        pattern = re.compile(src["detail_link_pattern"])
        links, deals, list_ok = [], {}, False
        for lp in src.get("list_pages", []):
            base, list_deal = (lp, None) if isinstance(lp, str) else (lp["url"], lp.get("deal"))
            for n in range(1, int(src.get("max_list_pages", 1)) + 1):
                html = fetch.get(with_page(base, src.get("page_param", "page"), n))
                if not html:
                    break
                list_ok = True
                b = brand.get(src["domain"], {})
                if not b.get("color") or (now.date() - datetime.fromisoformat(b.get("checked", "1970-01-01")).date()).days > 30:
                    col = brand_colour(html, base, fetch)
                    if col: brand[src["domain"]] = {"color": col, "checked": today}
                found = list(dict.fromkeys(find_links(html, base, pattern, src["domain"])))
                t = BeautifulSoup(html, "html.parser").title
                log(f"  list page {n}: {len(html)} bytes, {len(found)} ad links, title: {(t.string or '').strip()[:70] if t else '-'}")
                new = [u for u in found if u not in links]
                if not new:
                    break
                links.extend(new)
                for u in new:
                    deals[u] = list_deal
                if len(links) >= int(cfg.get("max_ads_per_source", 80)):
                    break
        got = 0
        for url in links[: int(cfg.get("max_ads_per_source", 80))]:
            html = fetch.get(url)
            if not html:
                continue
            ad = parse_detail(html, url) if src.get("parser") == "myproperty_za" else parse_generic(html, url, deals.get(url), src.get("cut_similar", True))
            if not ad:
                continue
            ll = geocode(ad["town"], src.get("country", ""), cache, fetch)
            first = state.setdefault(url, today)
            ad.update({
                "id": src["id"] + "-" + (re.findall(r"\d{5,}", url) or [hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]])[-1],
                "country": src.get("country", ""), "region": src.get("region", "WORLD"),
                "source": src["domain"], "permitted": True, "last_seen": today,
                "days": max(0, (now.date() - datetime.fromisoformat(first).date()).days),
                "lat": ll[0] if ll else None, "lng": ll[1] if ll else None,
            })
            ads.append(ad); got += 1
        if not list_ok:
            # site unreachable or now blocked: keep its recent ads for a few days, then drop them
            keep = [a for a in old_ads if a.get("source") == src["domain"]
                    and (now.date() - datetime.fromisoformat(a.get("last_seen", "1970-01-01")).date()).days <= STALE_DAYS]
            ads.extend(keep)
            report.append(f"{src['name']}: could not read list pages; kept {len(keep)} recent ads")
        else:
            report.append(f"{src['name']}: {got} ads collected")

    if dry:
        log("\n".join(report)); log("Dry run: feed.json not changed"); return 0
    # forget first-seen dates of ads that are gone
    live = {a["url"] for a in ads}
    state = {u: d for u, d in state.items() if u in live}
    srcs = {x["domain"]: {"name": x["name"], "color": brand.get(x["domain"], {}).get("color")} for x in cfg.get("sources", []) if x.get("mode") == "collect"}
    for x in cfg.get("sources", []):  # property-site links: brand colour from sources.json (no visit to the site)
        if x.get("mode") == "link" and x["domain"] not in srcs:
            srcs[x["domain"]] = {"name": x["name"].split(" — ")[0], "color": x.get("color"), "link": True}
    feed = {"generated": now.isoformat(timespec="seconds"), "ads": ads, "sites": sites, "sources": srcs, "report": report}
    FEED.write_text(json.dumps(feed, ensure_ascii=False, indent=1), encoding="utf-8")
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")
    GEOCACHE.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    BRAND.write_text(json.dumps(brand, indent=1), encoding="utf-8")
    log("\n".join(report))
    log(f"feed.json: {len(ads)} ads, {len(sites)} site links")
    return 0


if __name__ == "__main__":
    sys.exit(run())
