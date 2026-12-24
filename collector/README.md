# land.co.ls ad collector

Runs twice a day on GitHub Actions and writes `feed.json`, which the widget reads.

* `sources.json` — every property site and the decision for it:
  * `"mode": "collect"` — ads are gathered (only facts: type, deal, price, size, place and the link).
  * `"mode": "link"` — the site's terms or robots.txt forbid automated collection, so it is shown only as a property-site link.
* Before switching a site to `collect`, read its robots.txt **and** its terms of use. If either forbids automated access or copying, keep it as `link`.
* The collector re-checks robots.txt on every run and skips any page it disallows.
* Run it by hand: **Actions → Collect property ads → Run workflow**.
