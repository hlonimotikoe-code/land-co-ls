"""Offline tests: sample pages stand in for the live sites (shaped like what each site showed)."""
import json, sys, shutil, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect

def page(h1, body, nav="Home Maseru Leribe Mafeteng Contact"):
    return f"<html><head><title>{h1}</title></head><body><nav>{nav}</nav><h1>{h1}</h1><div>{body}</div><footer>All rights reserved</footer></body></html>"

LISTS = {
 "myproperty.co.za/properties/free-state/ladybrand/for-sale": '<a href="/en-za/for-sale/farm/free-state/ladybrand/ladybrand-central/483-sqm/2428015">x</a><a href="/en-za/for-sale/vacant-land/free-state/ladybrand/ladybrand-central/1250-sqm/2400001">x</a>',
 "myproperty.co.za/properties/free-state/ficksburg/to-rent": '<a href="/en-za/to-rent/house/free-state/ficksburg/ficksburg-central/3-bedroom/2500002">x</a>',
 "propmarket.co.ls/?c=property&t=sale": '<a href="/properties/SkyxV2_9I9fUz2QhHYH-P">Tsimo</a><a href="/?c=agencies">Agencies</a>',
 "landmarkproperties.estate/listings": '<style>.btn{background:#1f6f43}.nav{color:#1f6f43}.x{color:#222}</style><a href="/listings/double-storey">House</a><a href="/listings/flat-to-let-maseru">Flat</a><a href="/listings">All</a>',
 "sotholandproperties.co.ls/properties_sale": '<a href="property-details?id=89fded66c98b">Ground Floor</a>',
 "creativeproperties.co.ls/property_action_category/for-sale/": '<a href="https://creativeproperties.co.ls/properties/new-housing-development-now-selling_under-construction/">New</a><a href="https://creativeproperties.co.ls/properties/7275/">7275</a><a href="https://creativeproperties.co.ls/properties/rental-home_ha-thetsane/">Rental</a>',
 "lesothohousing.org.ls/": '<a href="https://lesothohousing.org.ls/property/manobo/">Manobo</a><a href="https://lesothohousing.org.ls/property/police-post-qs-nek/">Police Post</a>',
}
DETAILS = {
 "2428015": '<html><head><title>Farm for sale</title><script type="application/ld+json">{"offers":{"price":"15000000","priceCurrency":"ZAR"}}</script></head><body>R 15,000,000 Farm 483.1139m² Land Home Loan Repayment R 137,056</body></html>',
 "2400001": "<html><head><title>Vacant land for sale</title></head><body>POA Vacant land parcel. 1,250m² Land</body></html>",
 "2500002": "<html><head><title>House to rent</title></head><body>R 9 500 per month 3 bedroom house 990 m² erf</body></html>",
 "SkyxV2_9I9fUz2QhHYH-P": page("Tsimo for Sale", "Mikaeleng, Roma Ts'imo Roma, Maseru 5.3 Acres (21,448 sqm) M300,000.00 Negotiable. Lovely views over the valley."),
 "double-storey": page("House for sale", "For Sale House Lesotho, Maseru, Thetsane West 4 bedrooms R 6 100 000 Spacious family home."),
 "flat-to-let-maseru": page("Flat to let", "To Let Flat Maseru West M 4 500 per month 2 bedrooms"),
 "89fded66c98b": page("Ground Floor", "LSL 1,300,000.00 Sale See also our rentals. Three bedrooms in the serene Ha Pena-Pena neighborhood. House 188 square meters, site 566 square meters."),
 "new-housing-development-now-selling_under-construction": page("New Housing Development Now Selling_Under Construction", "M 1,700,000 Per House Maseru 3 2"),
 "7275": page("Beautiful, Highly Finished House for Sale_Serious Potential Buyers ONLY", ", Maseru. Up-Market Property For Sale. City: Maseru Area: Lower Thetsane Country: Lesotho Bedrooms: 4 Similar Listings Rental Home_Lower Thetsane M 8 000 per month Office to let Maseru West M 15 000"),
 "rental-home_ha-thetsane": page("Rental Home_Ha Thetsane", "City: Maseru Area: Ha Thetsane M 8 000 Bedrooms: 2 Similar Listings House for Sale M 2 000 000"),
 "manobo": page("Manobo", "Now Selling Latest Properties Sites Manobo, Masowe, Maseru district residential sites 450 m²"),
 "police-post-qs-nek": page("Police Post Qs Nek", "Sold Houses"),
}

def fake_get(self, url):
    for k, v in LISTS.items():
        if url.endswith(k) or url.split("//", 1)[-1].replace("www.", "") == k: return v
    for k, v in DETAILS.items():
        if url.rstrip("/").endswith(k): return v
    return None

def test_run(tmp=None):
    tmp = tmp or Path(tempfile.mkdtemp())
    root = tmp / "repo"; (root / "collector").mkdir(parents=True)
    shutil.copy(collect.HERE / "sources.json", root / "collector" / "sources.json")
    collect.HERE, collect.ROOT = root / "collector", root
    collect.FEED, collect.STATE, collect.GEOCACHE = root / "feed.json", root / "collector/state.json", root / "collector/geocache.json"
    collect.BRAND = root / "collector/brand.json"
    collect.Fetcher.get = fake_get
    collect.Fetcher.allowed = lambda self, url: True
    collect.time.sleep = lambda s: None
    assert collect.run() == 0
    feed = json.loads((root / "feed.json").read_text())
    ads = {a["url"].rstrip("/").rsplit("/", 1)[-1].split("=")[-1]: a for a in feed["ads"]}
    def chk(k, **want):
        a = ads[k]
        for f, v in want.items(): assert a[f] == v, (k, f, a[f], v)
        return a
    assert not any(a["source"] == "myproperty.co.za" for a in feed["ads"]), "MyProperty SA is link-only now"
    chk("7275", price=None, deal="Sale", loc="Thetsane, Maseru")
    chk("rental-home_ha-thetsane", price=8000, deal="Rent", per="month")
    chk("SkyxV2_9I9fUz2QhHYH-P", price=300000, cur="LSL", use="Agricultural", town="Roma", size=21448, deal="Sale")
    chk("double-storey", price=6100000, cur="ZAR", town="Maseru", deal="Sale", size=None, loc="Thetsane, Maseru")
    chk("flat-to-let-maseru", deal="Rent", price=4500, per="month", cur="LSL")
    chk("89fded66c98b", deal="Sale", price=1300000, cur="LSL", loc="Ha Pena-Pena, Maseru", size=566, cond="Not stated")
    chk("new-housing-development-now-selling_under-construction", price=1700000, town="Maseru")
    chk("manobo", price=None, town="Maseru", cond="Vacant land", size=450, loc="Masowe, Maseru")
    assert "police-post-qs-nek" not in ads, "sold developments are skipped"
    assert all(a["lat"] and a["permitted"] for a in feed["ads"])
    assert not any("views" in a["desc"] or "Spacious" in a["desc"] for a in feed["ads"]), "descriptions must not be copied"
    assert feed["sources"]["landmarkproperties.estate"]["color"] == "#1f6f43", feed["sources"]
    srcs = {s["source"] for s in feed["sites"]}
    assert {"property24.com", "wropo.com", "agentiz.com", "myproperty.co.ls", "zillow.com", "myproperty.co.za"} <= srcs and "propmarket.co.ls" not in srcs
    print(len(feed["ads"]), "ads;", len(feed["sites"]), "site links"); print("\n".join(feed["report"][:7]))
    for a in feed["ads"]: print(" -", a["title"], "|", a["price"], a["cur"], "|", a["size"], "|", a["source"])

def test_robots_blocks():
    f = collect.Fetcher("landcolsBot/1.0", 0)
    rp = collect.robotparser.RobotFileParser(); rp.parse(["User-agent: *", "Disallow: /"])
    f.robots["https://example.com"] = rp
    assert f.allowed("https://example.com/x") is False

if __name__ == "__main__":
    test_robots_blocks(); test_run(); print("ALL TESTS PASSED")
