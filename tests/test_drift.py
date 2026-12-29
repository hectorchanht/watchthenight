#!/usr/bin/env python3
"""Drift guards: what the README, page copy and CI claim against what is shipped.

Findings of the 2026-12-29 drift sweep. Tests marked expectedFailure document
drift that is still there: once it is fixed they report "unexpected success",
and the marker must then be removed.

Usage: python3 -m unittest discover -s tests   (stdlib only)
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT)
import build  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Readme(unittest.TestCase):
    def test_both_languages_list_the_same_commands(self):
        def commands(name):
            return re.findall(r"^(?:cd|python3|AMAZON_TAG=\S+ python3)[^#\n]*", read(name), re.M)
        self.assertTrue(commands("README.md"))
        self.assertEqual([c.strip() for c in commands("README.md")],
                         [c.strip() for c in commands("README.en.md")])

    @unittest.expectedFailure
    def test_page_counts_match_the_data(self):
        # DRIFT: the README says 4 category and 6 product pages.
        cats, gear = re.search(r"(\d+) category pages, (\d+) product pages", read("README.en.md")).groups()
        self.assertEqual((int(cats), int(gear)), (len(build.CATS), len(build.PRODUCTS)))

    @unittest.expectedFailure
    def test_does_not_say_the_live_site_is_unpublished(self):
        # DRIFT: watchthenight.com is live and the daily job deploys to it.
        self.assertNotIn("NOT published", read("README.en.md"))

    @unittest.expectedFailure
    def test_does_not_promise_link_coming_soon_buttons(self):
        # DRIFT: buy_box() hides TODO retailers; no such button exists.
        self.assertNotIn("Link coming soon", read("README.en.md"))


class PageCopy(unittest.TestCase):
    @unittest.expectedFailure
    def test_no_page_announces_upcoming_features(self):
        # DRIFT: build.py's own rule is "never show upcoming links", but the
        # footer of every page says "Email alerts are coming soon".
        self.assertNotIn("coming soon", build.index_page())

    @unittest.expectedFailure
    def test_mars_opposition_is_not_in_december_2026(self):
        # DRIFT: 8 December was the 2022 opposition. The next is 19 Feb 2027.
        self.assertNotIn("Mars at opposition (Dec 8)", build.tonight_page())

    @unittest.expectedFailure
    def test_orionids_moon_is_waxing(self):
        # DRIFT: on 21-22 Oct 2026 the Moon is about 11 days old, so waxing.
        self.assertNotIn("waning gibbous", build.tonight_page())


class Deploy(unittest.TestCase):
    @unittest.expectedFailure
    def test_unknown_urls_have_a_404_page(self):
        # DRIFT: without dist/404.html Cloudflare Pages answers any unknown
        # URL with the home page and status 200 (a soft 404).
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "dist", "404.html")))

    @unittest.expectedFailure
    def test_ci_runs_every_test_file(self):
        # DRIFT: the workflow runs test_structure.py only.
        flows = os.path.join(ROOT, ".github", "workflows")
        text = "".join(read(".github", "workflows", f) for f in sorted(os.listdir(flows)))
        if "unittest discover -s tests" in text:
            return
        missing = [f for f in sorted(os.listdir(os.path.join(ROOT, "tests")))
                   if f.startswith("test_") and f.endswith(".py") and f"tests/{f}" not in text]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
