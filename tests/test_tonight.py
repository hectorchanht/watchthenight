#!/usr/bin/env python3
"""tonight.py: moon phase against real eclipses, and the JSON build.py reads.

An eclipse fixes the phase exactly: solar = new moon, lunar = full moon.
Runs a temp copy, so src/tonight.json in the repo is never touched.
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True


class Tonight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-tonight-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = tmp.name
        os.mkdir(os.path.join(cls.root, "src"))
        path = shutil.copy(os.path.join(ROOT, "tonight.py"), cls.root)
        spec = importlib.util.spec_from_file_location("tonight_under_test", path)
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def run_at(self, *when, tz=None):
        moment = dt.datetime(*when, tzinfo=tz or self.mod.TZ)

        class Frozen(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz)

        with mock.patch.object(self.mod, "datetime", Frozen), contextlib.redirect_stdout(io.StringIO()):
            self.mod.main()
        with open(os.path.join(self.root, "src", "tonight.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_solar_eclipses_are_new_moons(self):
        for day in ((2024, 4, 8), (2026, 8, 12), (2027, 8, 2)):
            with self.subTest(day):
                d = self.run_at(*day, 12)
                self.assertEqual((d["phase"], d["emoji"]), ("New Moon", "🌑"))
                self.assertLessEqual(d["illumination_pct"], 3)

    def test_lunar_eclipses_are_full_moons(self):
        for day in ((2025, 3, 14), (2025, 9, 7), (2026, 3, 3)):
            with self.subTest(day):
                d = self.run_at(*day, 12)
                self.assertEqual((d["phase"], d["emoji"]), ("Full Moon", "🌕"))
                self.assertGreaterEqual(d["illumination_pct"], 97)

    def test_a_lunation_passes_every_phase_in_order(self):
        seen = []
        start = dt.date(2026, 8, 12)
        for n in range(30):
            day = start + dt.timedelta(days=n)
            d = self.run_at(day.year, day.month, day.day, 12)
            self.assertTrue(0 <= d["illumination_pct"] <= 100)
            self.assertTrue(0 <= d["moon_age_days"] <= 29.6)
            if not seen or seen[-1] != d["phase"]:
                seen.append(d["phase"])
        names = [name for name, _emoji in self.mod.PHASES]
        self.assertEqual(seen, names + ["New Moon"])

    def test_date_is_the_denver_date_not_utc(self):
        # 03:00 UTC on the 2nd is still the evening of the 1st in Denver.
        self.assertEqual(self.run_at(2026, 7, 2, 3, tz=dt.timezone.utc)["date"], "2026-07-01")

    def test_tip_changes_daily_and_output_has_the_keys_build_reads(self):
        a, b = self.run_at(2026, 5, 1, 12), self.run_at(2026, 5, 2, 12)
        self.assertNotEqual(a["tip"], b["tip"])
        self.assertEqual(set(a), {"date", "moon_age_days", "illumination_pct", "phase", "emoji", "tip"})


if __name__ == "__main__":
    unittest.main()
