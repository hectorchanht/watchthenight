#!/usr/bin/env python3
"""build.py: the money links, escaping, SEO files, SQL seed and the full build.

Builds into a temp folder; never writes to the repo. Tests marked
expectedFailure document a known product bug: once the bug is fixed they report
"unexpected success", and the marker must then be removed.

Usage: python3 -m unittest discover -s tests   (stdlib only)
"""
import contextlib
import datetime
import email.utils
import html
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT)
import build  # noqa: E402

HOSTILE = '<img src=x onerror=alert(1)> "Q" & \'A\''


def product(**over):
    p = {
        "slug": "test-scope", "name": "Test Scope", "category": "telescopes",
        "tagline": "Tag", "blurb": "Blurb", "price_usd": 1234,
        "pros": ["pro"], "cons": ["con"], "specs": {"Aperture": "130 mm"},
        "amazon_query": "test scope",
        "retailers": [{"name": "Amazon", "url": "AMAZON", "note": "n"}],
    }
    p.update(over)
    return p


def json_ld(page):
    return re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)


class RetailerLinks(unittest.TestCase):
    def test_amazon_url_encodes_query_and_carries_tag(self):
        with mock.patch.object(build, "AMAZON_TAG", "mytag-20"):
            q = parse_qs(urlsplit(build.amazon_url('Tom & Jerry 10" f/5 +more')).query)
        self.assertEqual(q, {"k": ['Tom & Jerry 10" f/5 +more'], "tag": ["mytag-20"]})

    def test_retailer_url_kinds(self):
        p = product()
        self.assertEqual(build.retailer_url({"url": "AMAZON"}, p), build.amazon_url("test scope"))
        self.assertIsNone(build.retailer_url({"url": "TODO: deep link"}, p))
        self.assertEqual(build.retailer_url({"url": "https://shop.example/x"}, p), "https://shop.example/x")

    def test_buy_box_hides_todo_and_marks_links_sponsored(self):
        box = build.buy_box(product(retailers=[
            {"name": "Pending Shop", "url": "TODO: affiliate deep link"},
            {"name": "Real Shop", "url": "https://shop.example/?a=1&b=2"},
        ]))
        self.assertNotIn("Pending Shop", box)
        self.assertNotIn("TODO", box)
        self.assertIn('href="https://shop.example/?a=1&amp;b=2" rel="nofollow sponsored noopener"', box)

    def test_buy_box_is_empty_when_no_retailer_is_live(self):
        self.assertEqual(build.buy_box(product(retailers=[{"name": "X", "url": "TODO: x"}])), "")

    def test_amazon_tag_precedence(self):
        def tag(env_value):
            env = {k: v for k, v in os.environ.items() if k != "AMAZON_TAG"}
            if env_value is not None:
                env["AMAZON_TAG"] = env_value
            return subprocess.run(
                [sys.executable, "-B", "-c", "import build; print(build.AMAZON_TAG)"],
                cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(tag("fromenv-20"), "fromenv-20")
        self.assertEqual(tag(None), build.SITE["amazon_tag"])
        self.assertNotEqual(tag(None), "yourtag-20", "the placeholder tag earns nothing")


class Rendering(unittest.TestCase):
    def test_product_text_is_escaped(self):
        p = product(name=HOSTILE, tagline=HOSTILE, blurb=HOSTILE, pros=[HOSTILE], cons=[HOSTILE],
                    specs={HOSTILE: HOSTILE},
                    retailers=[{"name": HOSTILE, "url": "https://shop.example/", "note": HOSTILE}])
        page = build.product_page(p)
        visible = re.sub(r"<script.*?</script>", "", page, flags=re.S)
        self.assertNotIn("<img src=x", visible)
        self.assertIn(html.escape(HOSTILE, quote=True), visible)
        self.assertNotIn("<img src=x", build.card(p))

    @unittest.expectedFailure
    def test_json_ld_cannot_close_its_script_tag(self):
        # BUG (latent): page() dumps JSON-LD without escaping "<", unlike
        # compare_page()/finder_page(). A "</script>" in a name breaks the page.
        page = build.product_page(product(name="A</script><b>x"))
        self.assertEqual(json.loads(json_ld(page)[0])["name"], "A</script><b>x")

    def test_missing_price(self):
        page = build.product_page(product(price_usd=None))
        self.assertIn("Check price", page)
        self.assertNotIn("$None", page)
        self.assertNotIn("price", json.loads(json_ld(page)[0])["offers"])
        self.assertNotIn('class="price"', build.card(product(price_usd=None)))

    def test_price_has_thousands_separator(self):
        self.assertIn("around $1,234", build.product_page(product()))

    def test_spec_groups_keep_every_spec_exactly_once(self):
        for p in build.PRODUCTS + [product(specs={"Mount weight": "3 kg", "Odd thing": "x"})]:
            with self.subTest(p["slug"]):
                got = [kv for _t, items in build.spec_groups(p) for kv in items]
                self.assertCountEqual(got, list(p["specs"].items()))

    def test_newsletter_form_only_with_endpoint(self):
        with mock.patch.dict(build.SITE, {"newsletter_endpoint": ""}):
            self.assertNotIn("<form", build.newsletter_block())
        with mock.patch.dict(build.SITE, {"newsletter_endpoint": "https://nl.example/s"}):
            self.assertIn('action="https://nl.example/s"', build.newsletter_block())

    def test_pages_survive_missing_tonight_data(self):
        with mock.patch.object(build, "TONIGHT", None):
            self.assertNotIn('class="moon"', build.index_page())
            self.assertNotIn('class="moon"', build.tonight_page())

    def test_tonight_data_reaches_both_pages(self):
        t = {"date": "2031-02-03", "phase": "Waxing Test", "emoji": "M", "illumination_pct": 42, "tip": HOSTILE}
        with mock.patch.object(build, "TONIGHT", t):
            for page in (build.index_page(), build.tonight_page()):
                self.assertIn('<span class="date">2031-02-03</span>', page)
                self.assertIn('M <strong>Waxing Test</strong> — 42% illuminated', page)
                self.assertIn(html.escape(HOSTILE, quote=True), page)

    @unittest.expectedFailure
    def test_tonight_highlights_cover_the_current_month(self):
        # BUG: the months are typed into build.py and end at December 2026.
        self.assertIn(f"<h2>{datetime.date.today():%B %Y}</h2>", build.tonight_page())


class SourceData(unittest.TestCase):
    def test_products_are_well_formed(self):
        slugs = [p["slug"] for p in build.PRODUCTS]
        self.assertEqual(len(slugs), len(set(slugs)), "duplicate slug overwrites a page")
        for p in build.PRODUCTS:
            with self.subTest(p["slug"]):
                self.assertRegex(p["slug"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
                self.assertIn(p["category"], build.CATS)
                # Whole dollars only: format(price, ",d") crashes on a float.
                self.assertIsInstance(p.get("price_usd"), (int, type(None)))
                names = [r["name"] for r in p["retailers"]]
                self.assertEqual(len(names), len(set(names)), "SQL upsert keeps one row per retailer")
                self.assertTrue(build.buy_box(p), "product page has no buy link")

    def test_roundup_picks_exist_and_respect_the_price_cap(self):
        for r in build.ROUNDUPS:
            for slug, _verdict in r["picks"]:
                with self.subTest(roundup=r["slug"], pick=slug):
                    price = build.product_by_slug(slug)["price_usd"]
                    if r["slug"].endswith("under-500"):
                        self.assertLess(price, 500)

    def prices(self, slug):
        r = next(r for r in build.ROUNDUPS if r["slug"] == slug)
        return [build.product_by_slug(s)["price_usd"] for s, _v in r["picks"]]

    def test_telescopes_and_trackers_are_ranked_cheapest_first(self):
        for slug in ("best-telescopes-under-500", "best-star-trackers-beginners"):
            self.assertEqual(self.prices(slug), sorted(self.prices(slug)), slug)

    @unittest.expectedFailure
    def test_binoculars_are_ranked_cheapest_first(self):
        # BUG: the intro says "Ranked cheapest to priciest", but the $150
        # Nature DX is listed before the $110 SkyMaster.
        prices = self.prices("best-binoculars-stargazing")
        self.assertEqual(prices, sorted(prices))


class SqlSeed(unittest.TestCase):
    def seed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            build.dump_sql()
        return out.getvalue()

    def database(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with open(os.path.join(ROOT, "db", "migrations", "0001_gear_picks.sql"), encoding="utf-8") as f:
            db.executescript(f.read())
        return db

    def test_seed_loads_and_can_be_applied_twice(self):
        db, seed = self.database(), self.seed()
        db.executescript(seed)
        db.executescript(seed)
        want = {(p["slug"], r["name"], build.retailer_url(r, p), p["price_usd"] * 100)
                for p in build.PRODUCTS for r in p["retailers"] if build.retailer_url(r, p)}
        rows = db.execute("SELECT slug, retailer, url, price_cents FROM gear_picks").fetchall()
        self.assertEqual(len(rows), len(want))
        self.assertEqual(set(rows), want)

    def test_command_line_prints_the_seed_and_does_not_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(os.path.join(ROOT, "build.py"), tmp)
            shutil.copytree(os.path.join(ROOT, "src"), os.path.join(tmp, "src"))
            res = subprocess.run([sys.executable, "-B", "build.py", "--dump-sql"], cwd=tmp,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(os.path.exists(os.path.join(tmp, "dist")))
        self.assertEqual(res.stdout, self.seed())

    def test_quotes_and_missing_price(self):
        name = "O'Brien'); DROP TABLE gear_picks;--"
        with mock.patch.object(build, "PRODUCTS", [product(name=name, price_usd=None)]):
            seed = self.seed()
        db = self.database()
        db.executescript(seed)
        self.assertEqual(db.execute("SELECT product_name, price_cents FROM gear_picks").fetchall(), [(name, None)])


class SiteChecks:
    """What any complete dist/ must satisfy; run on a fresh build and on the shipped one."""

    amazon_tag = build.AMAZON_TAG

    @classmethod
    def load_pages(cls, dist):
        cls.dist, cls.pages = dist, {}
        for d, _dirs, files in os.walk(dist):
            if "index.html" in files:
                rel = os.path.relpath(d, dist).replace(os.sep, "/")
                url = "/" if rel == "." else f"/{rel}/"
                cls.pages[url] = cls.read(os.path.join(d, "index.html"))

    @classmethod
    def read(cls, path):
        with open(os.path.join(cls.dist, path), encoding="utf-8") as f:
            return f.read()

    def test_sitemap_lists_exactly_the_built_pages(self):
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [e.text for e in ET.fromstring(self.read("sitemap.xml").encode()).findall(".//s:loc", ns)]
        self.assertEqual(len(locs), len(set(locs)))
        self.assertEqual({u.removeprefix(build.BASE) for u in locs}, set(self.pages))

    def test_every_page_has_its_own_canonical_title_and_description(self):
        titles = set()
        for url, page in self.pages.items():
            with self.subTest(url):
                self.assertEqual(re.findall(r'<link rel="canonical" href="([^"]+)"', page), [build.BASE + url])
                self.assertRegex(page, r'<meta name="description" content="[^"]+"')
                titles.add(re.search(r"<title>(.+?)</title>", page).group(1))
        self.assertEqual(len(titles), len(self.pages), "two pages share a title")

    def test_internal_links_and_assets_resolve(self):
        for url, page in self.pages.items():
            markup = re.sub(r"<script.*?</script>", "", page, flags=re.S)
            for link in set(re.findall(r'(?:href|src)="(/[^"]*)"', markup)):
                path = urlsplit(link).path
                target = path + "index.html" if path.endswith("/") else path
                with self.subTest(page=url, link=link):
                    self.assertTrue(os.path.isfile(self.dist + target))

    def test_no_placeholder_reaches_a_page(self):
        for url, page in self.pages.items():
            with self.subTest(url):
                self.assertNotIn("TODO:", page)
                self.assertNotIn("yourtag-20", page)
                self.assertNotRegex(page, r"__[A-Z]+_ICON__")

    def test_amazon_links_all_carry_the_configured_tag(self):
        found = 0
        for url, page in self.pages.items():
            for link in re.findall(r'href="(https://www\.amazon\.com/[^"]+)"', page):
                found += 1
                self.assertEqual(parse_qs(urlsplit(html.unescape(link)).query)["tag"], [self.amazon_tag], url)
        self.assertGreater(found, 0)

    def test_json_ld_matches_the_product(self):
        for p in build.PRODUCTS:
            with self.subTest(p["slug"]):
                ld = json.loads(json_ld(self.pages[f"/gear/{p['slug']}/"])[0])
                self.assertEqual((ld["@type"], ld["name"], ld["offers"]["price"]),
                                 ("Product", p["name"], p["price_usd"]))

    def test_compare_and_finder_embed_every_product(self):
        for url, el in (("/compare/", "cmp-data"), ("/finder/", "f-data")):
            raw = re.search(rf'id="{el}">(.*?)</script>', self.pages[url], re.S).group(1)
            self.assertEqual({p["slug"]: p["specs"] for p in json.loads(raw)},
                             {p["slug"]: p["specs"] for p in build.PRODUCTS})

    def test_feed_and_llms_list_every_product(self):
        links = {e.text for e in ET.fromstring(self.read("feed.xml").encode()).findall(".//item/link")}
        llms = self.read("llms.txt")
        for p in build.PRODUCTS:
            url = f"{build.BASE}/gear/{p['slug']}/"
            self.assertIn(url, links)
            self.assertIn(url, llms)

    def gear_links(self, url):
        return re.findall(r'href="/gear/([^/"]+)/"', self.pages[url])

    def test_category_pages_list_exactly_their_products(self):
        for cat in build.CATS:
            with self.subTest(cat):
                want = {p["slug"] for p in build.PRODUCTS if p["category"] == cat}
                self.assertTrue(want, "empty category page")
                self.assertEqual(set(self.gear_links(f"/category/{cat}/")), want)

    def test_home_page_links_every_product_category_and_guide(self):
        home = self.pages["/"]
        for url in ([f"/gear/{p['slug']}/" for p in build.PRODUCTS] + [f"/category/{c}/" for c in build.CATS]
                    + [f"/guides/{g['slug']}/" for g in build.GUIDES]):
            self.assertIn(f'href="{url}"', home)

    def test_roundup_rank_order_and_item_list_match_the_picks(self):
        for r in build.ROUNDUPS:
            with self.subTest(r["slug"]):
                url, want = f"/roundups/{r['slug']}/", [s for s, _v in r["picks"]]
                self.assertEqual(list(dict.fromkeys(self.gear_links(url))), want)
                items = json.loads(json_ld(self.pages[url])[0])["itemListElement"]
                self.assertEqual([(i["position"], i["url"]) for i in items],
                                 [(n, f"{build.BASE}/gear/{s}/") for n, s in enumerate(want, 1)])

    def test_guides_publish_their_full_text(self):
        for g in build.GUIDES:
            with self.subTest(g["slug"]):
                self.assertTrue(g["body_html"].strip())
                self.assertIn(g["body_html"], self.pages[f"/guides/{g['slug']}/"])

    def test_indexnow_key_file_and_robots(self):
        key = build.indexnow_key()
        self.assertEqual(self.read(f"{key}.txt"), key)
        self.assertIn(f"Sitemap: {build.BASE}/sitemap.xml", self.read("robots.txt"))


class FullBuild(SiteChecks, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-build-")
        cls.addClassCleanup(tmp.cleanup)
        dist = os.path.join(tmp.name, "dist")
        with mock.patch.object(build, "DIST", dist), contextlib.redirect_stdout(io.StringIO()):
            build.build()
        cls.load_pages(dist)

    @unittest.expectedFailure
    def test_feed_dates_are_valid_rss_dates(self):
        # BUG: RSS 2.0 requires RFC 822 dates; feed() writes "2026-12-28".
        for e in ET.fromstring(self.read("feed.xml").encode()).findall(".//pubDate"):
            email.utils.parsedate_to_datetime(e.text)

    def test_missing_indexnow_key_is_created_once_and_kept(self):
        with tempfile.TemporaryDirectory() as src, mock.patch.object(build, "SRC", src), \
                contextlib.redirect_stdout(io.StringIO()):
            key = build.indexnow_key()
            self.assertRegex(key, r"^[0-9a-f]{32}$")
            self.assertEqual(build.indexnow_key(), key)

    @unittest.expectedFailure
    def test_rebuild_keeps_the_maskable_icons(self):
        # BUG: the committed dist/site.webmanifest has two maskable icons that
        # build() does not know about, so the next full deploy drops them.
        with open(os.path.join(ROOT, "dist", "site.webmanifest"), encoding="utf-8") as f:
            shipped = {i["src"] for i in json.load(f)["icons"]}
        built = {i["src"] for i in json.loads(self.read("site.webmanifest"))["icons"]}
        self.assertLessEqual(shipped, built)


class ShippedDist(SiteChecks, unittest.TestCase):
    """The committed dist/ is what Cloudflare serves: an edit to src/ that was
    never rebuilt, or a page left out of a push, must show up here."""

    amazon_tag = build.SITE["amazon_tag"]

    @classmethod
    def setUpClass(cls):
        cls.load_pages(os.path.join(ROOT, "dist"))

    def shipped_pages_without(self, marker):
        return sorted(url for url, page in self.pages.items() if marker not in page)

    @unittest.expectedFailure
    def test_every_page_has_the_cloudflare_beacon(self):
        # BUG: only the home page lacks it. The daily job pushes a home page
        # rendered by an older build.py than the one in this repo.
        self.assertEqual(self.shipped_pages_without("static.cloudflareinsights.com/beacon.min.js"), [])

    @unittest.expectedFailure
    def test_every_page_has_dawn_analytics(self):
        # BUG: build.py emits Dawn Analytics, but dist/ was never rebuilt with
        # it, so no shipped page sends any event.
        self.assertIn("window.DA = {", build.ANALYTICS_SCRIPT)
        self.assertEqual(self.shipped_pages_without("window.DA = {"), [])

    @unittest.expectedFailure
    def test_tonight_page_shows_the_same_night_as_the_home_page(self):
        # BUG: bin/daily_update.sh never pushes dist/tonight/index.html.
        def date(path):
            return re.search(r'class="date">([^<]+)<', self.read(path)).group(1)
        self.assertEqual(date("tonight/index.html"), date("index.html"))


if __name__ == "__main__":
    unittest.main()
