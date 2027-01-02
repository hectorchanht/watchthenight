#!/usr/bin/env python3
"""The inline page scripts: they parse, Finder / Compare give right answers, and
theme, comments and analytics behave.

Runs the real scripts with the real product data in Node's vm module against a
minimal fake DOM. Skipped when Node is not installed.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT)
import build  # noqa: E402

NODE = shutil.which("node")

# stdin: {script, data: {id: json}, search, saved, steps: [{id: {prop: value}}]}
# stdout: one snapshot per render: the first load, then after each step.
HARNESS = r"""
const vm = require('vm');
const job = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const els = {}, store = job.saved ? {'wtn-cmp': job.saved} : {};
let url = null;
function el(id) {
  return els[id] ||= {value: '', checked: false, hidden: false, innerHTML: '', textContent: job.data[id] || '',
    on: {}, addEventListener(t, f) { (this.on[t] ||= []).push(f); }};
}
const window = {};
vm.runInNewContext(job.script, {
  window, URLSearchParams, document: {getElementById: el}, location: {search: job.search || ''},
  history: {replaceState(a, b, u) { url = u; }},
  localStorage: {getItem: k => store[k] ?? null, setItem(k, v) { store[k] = v; }},
});
const snap = () => ({url, saved: store['wtn-cmp'] || null, els: Object.fromEntries(Object.entries(els).map(
  ([k, e]) => [k, {value: e.value, html: e.innerHTML, text: e.textContent, hidden: e.hidden}]))});
const out = [snap()];
for (const step of job.steps || []) {
  for (const [id, props] of Object.entries(step)) {
    Object.assign(el(id), props);
    (el(id).on.change || []).forEach(f => f());
  }
  out.push(snap());
}
console.log(JSON.stringify(out));
"""

# The site-wide scripts (theme, comments, analytics) need events and the network
# instead of form fields, so they get their own fake browser.
# stdin: {scripts, store, noStorage, doNotTrack, beacon, path, steps}
#   steps: "toggle" | "pagehide" | "hidden" | "optout" | "timer" | "clear" | {click: href} | {tick: slug}
#   boxes: slugs that have a compare checkbox; {tick} flips one, "clear" presses the tray's clear button
# stdout: {root, meta, store, sent, frame, giscus, tray, checked}
BROWSER = r"""
const vm = require('vm');
const job = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const store = job.store || {}, root = {}, meta = {}, frame = [], sent = [], on = {}, giscus = [], timers = [];
const tray = {html: '', shown: false}, boxes = (job.boxes || []).map(slug => ({checked: false, dataset: {slug}}));
const listen = (t, f) => { (on[t] ||= []).push(f); };
const fire = (t, e) => (on[t] || []).forEach(f => f(e));
const setter = o => ({setAttribute(k, v) { o[k] = v; }, getAttribute: k => o[k] ?? null});
const ids = {
  'meta-theme-color': setter(meta),
  'theme-toggle': {addEventListener: (t, f) => listen('toggle', f)},
  'giscus-root': {appendChild(s) { giscus.push({src: s.src, ...s.attrs}); }},
};
const document = {
  documentElement: {...setter(root), lang: 'en'}, visibilityState: 'visible', addEventListener: listen,
  getElementById: id => ids[id] || null,
  createElement() {
    const attrs = {};
    return {attrs, ...setter(attrs), set innerHTML(h) { tray.html = h; on.clear = []; },
      classList: {add() { tray.shown = true; }, remove() { tray.shown = false; }},
      querySelector: q => tray.html.includes('class="' + q.slice(1) + '"')
        ? {addEventListener: (t, f) => listen('clear', f)} : null};
  },
  body: {appendChild() {}}, querySelectorAll: () => boxes,
  querySelector: q => q === 'iframe.giscus-frame'
    ? {contentWindow: {postMessage: (m, origin) => frame.push([m, origin])}} : null,
};
const blocked = () => { throw new Error('storage blocked'); };
const localStorage = job.noStorage ? {getItem: blocked, setItem: blocked, removeItem: blocked} : {
  getItem: k => store[k] ?? null, setItem(k, v) { store[k] = String(v); }, removeItem(k) { delete store[k]; }};
// As in a browser, window is the global object.
const window = {
  innerWidth: 320, addEventListener: listen, document, localStorage, URL, setInterval: f => timers.push(f), clearInterval() {},
  location: {pathname: job.path || '/', href: 'https://watchthenight.com' + (job.path || '/'), host: 'watchthenight.com'},
  Blob: function (parts) { this.body = parts.join(''); },
  navigator: {doNotTrack: job.doNotTrack || null, sendBeacon(url, blob) {
    if (job.beacon === false) return false;
    sent.push({via: 'beacon', url, body: JSON.parse(blob.body)}); return true; }},
  fetch(url, o) { sent.push({via: 'fetch', url, body: JSON.parse(o.body)}); return Promise.resolve(); },
};
window.window = window;
const ctx = vm.createContext(window);
for (const s of job.scripts) vm.runInContext(s, ctx);
for (const step of job.steps || []) {
  if (step === 'hidden') { document.visibilityState = 'hidden'; fire('visibilitychange'); }
  else if (step === 'optout') window.DA.setOptOut(true);
  else if (step === 'timer') timers.forEach(f => f());
  else if (step.tick) {
    const box = boxes.find(b => b.dataset.slug === step.tick);
    box.checked = !box.checked;
    fire('change', {target: {closest: () => box}});
  }
  else if (step.click) fire('click', {target: {getAttribute: () => null, parentNode: null, closest: () => ({href: step.click})}});
  else fire(step);
}
const checked = boxes.filter(b => b.checked).map(b => b.dataset.slug);
console.log(JSON.stringify({root, meta, store, sent, frame, giscus, tray, checked}));
"""


def script_body(tag):
    return re.search(r"<script>(.*)</script>", tag, re.S).group(1)


def run_node(harness, job):
    res = subprocess.run([NODE, "-e", harness], input=json.dumps(job), capture_output=True, text=True, timeout=60)
    if res.returncode:
        raise AssertionError(res.stderr)
    return json.loads(res.stdout)


def run_page(page, script, data_id, **job):
    data = re.search(rf'id="{data_id}">(.*?)</script>', page, re.S).group(1)
    job.update(script=script_body(script), data={data_id: data})
    return run_node(HARNESS, job)


def browse(*tags, **job):
    return run_node(BROWSER, {"scripts": [script_body(t) for t in tags], **job})


@unittest.skipUnless(NODE, "needs node")
class Syntax(unittest.TestCase):
    def check(self, tag):
        for body in re.findall(r"<script>(.*?)</script>", tag, re.S):
            res = subprocess.run([NODE, "--check", "-"], input=body, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr[:400])

    def test_scripts_parse(self):
        for name in ("THEME_HEAD_SCRIPT", "THEME_SCRIPT", "COMPARE_SCRIPT", "FINDER_SCRIPT", "ANALYTICS_SCRIPT"):
            with self.subTest(name):
                self.check(getattr(build, name))
        self.check(build.giscus_block())

    def test_compare_tray_script_parses(self):
        self.check(build.COMPARE_TRAY_SCRIPT)


# The real nav script with a 50px header, scrolled like a reader.
# stdin: {script, scroll: [y, ...]}   stdout: after each position {floating, transform, holds}
#   holds: the placeholder keeps the header's place, so the page never jumps
NAV = r"""
const job = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const on = {}, classes = new Set(), holder = {style: {}, remove() {}};
globalThis.window = {scrollY: 0, addEventListener: (t, f) => { on[t] = f; }, removeEventListener() {}};
globalThis.requestAnimationFrame = f => f();
const bar = {offsetHeight: 50, style: {}, after() {}, addEventListener() {}, removeEventListener() {},
  classList: {toggle: (c, want) => { want ? classes.add(c) : classes.delete(c); }, remove: c => classes.delete(c)}};
globalThis.document = {createElement: () => holder, querySelector: q => q === 'header.scroll-reveal-nav' ? bar : null};
import('data:text/javascript,' + encodeURIComponent(job.script)).then(() => {
  const out = job.scroll.map(y => {
    window.scrollY = y; on.scroll();
    return {floating: classes.has('srn-floating'), transform: bar.style.transform || '', holds: holder.style.display === 'block'};
  });
  console.log(JSON.stringify(out));
});
"""


class ScrollNav(unittest.TestCase):
    """conv-763: the header leaves as you scroll down and is back on any scroll up."""

    def test_header_is_not_pinned_by_the_stylesheet(self):
        with open(os.path.join(ROOT, "src", "style.css"), encoding="utf-8") as f:
            css = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
        rules = [body for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
                 if re.search(r"(^|[\s,])header\b[^\s,]*\s*(,|$)", sel.strip())]
        self.assertTrue(rules)
        for body in rules:
            self.assertNotRegex(body, r"position:\s*(sticky|fixed)")

    def test_vendored_package_is_the_published_one(self):
        # sha256 of the files in the npm tarball 0.1.1: update the copy from npm, never by hand.
        for name, want in (("nav.css", "6dca0423313002c0d22a7204c34613e5115b8e5d0c83dca0e96519d852a6c572"),
                           ("dist/index.js", "5bd3c11f6572f18711f7526979ae178c7f584148003ed3dfbcfa528b4e96bf5f")):
            with self.subTest(name), open(os.path.join(build.NAV_PKG, name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), want)

    @unittest.skipUnless(NODE, "needs node")
    def test_header_leaves_going_down_and_returns_going_up(self):
        top, down, up, riding, gone = run_node(NAV, {"script": build.nav_script(), "scroll": [0, 600, 560, 580, 700]})
        docked = {"floating": False, "transform": "", "holds": False}
        self.assertEqual(top, docked)
        self.assertEqual(down, docked)
        self.assertEqual(up, {"floating": True, "transform": "", "holds": True})
        self.assertEqual(riding, {"floating": True, "transform": "translateY(-20px)", "holds": True})
        self.assertEqual(gone, docked)


HOSTILE = "<img src=x onerror=alert(1)>"


def hostile_product():
    """A real product whose every text field is markup, with no price."""
    return {**build.PRODUCTS[0], "name": HOSTILE, "tagline": HOSTILE, "pros": [HOSTILE], "cons": [HOSTILE],
            "specs": {HOSTILE: HOSTILE}, "price_usd": None}


@unittest.skipUnless(NODE, "needs node")
class CompareTray(unittest.TestCase):
    """The tray script does not parse today (see Syntax). Its logic is tested with
    that one typo repaired; once the product is fixed the repair changes nothing."""

    SCRIPT = build.COMPARE_TRAY_SCRIPT.replace("</a>'<button", "</a>'+'<button")

    def tray(self, *steps, saved=None):
        store = {"wtn-cmp": json.dumps(saved)} if saved is not None else {}
        got = browse(self.SCRIPT, boxes=list("pqrs"), store=store, steps=list(steps))
        return got, json.loads(got["store"].get("wtn-cmp", "[]"))

    def test_appears_at_two_picks_with_a_link_compare_page_reads(self):
        one, _ = self.tray({"tick": "p"})
        self.assertFalse(one["tray"]["shown"])
        two, saved = self.tray({"tick": "p"}, {"tick": "q"})
        self.assertTrue(two["tray"]["shown"])
        self.assertIn('href="/compare/?a=p&b=q"', two["tray"]["html"])
        self.assertEqual(saved, ["p", "q"])

    def test_fourth_pick_is_refused_and_unticked(self):
        got, saved = self.tray(*({"tick": x} for x in "pqrs"))
        self.assertEqual((saved, got["checked"]), (["p", "q", "r"], ["p", "q", "r"]))

    def test_unticking_removes_the_pick_and_hides_the_tray(self):
        got, saved = self.tray({"tick": "q"}, saved=["p", "q"])
        self.assertEqual((saved, got["checked"], got["tray"]["shown"]), (["p"], ["p"], False))

    def test_clear_empties_the_selection(self):
        got, saved = self.tray("clear", saved=["p", "q"])
        self.assertEqual((saved, got["checked"], got["tray"]["shown"]), ([], [], False))


@unittest.skipUnless(NODE, "needs node")
class Finder(unittest.TestCase):
    def find(self, *steps):
        snaps = run_page(build.finder_page(), build.FINDER_SCRIPT, "f-data", steps=list(steps))
        last = snaps[-1]["els"]
        slugs = re.findall(r'class="card" href="/gear/([^/]+)/"', last["f-results"]["html"])
        return slugs, last

    def test_default_shows_everything_cheapest_first(self):
        slugs, els = self.find({"f-cat": {"value": "all"}})
        self.assertCountEqual(slugs, [p["slug"] for p in build.PRODUCTS])
        prices = [build.product_by_slug(s)["price_usd"] for s in slugs]
        self.assertEqual(prices, sorted(prices))
        self.assertEqual(els["f-count"]["text"], f"{len(slugs)} picks match")

    def test_category_and_price_filters_combine(self):
        slugs, _ = self.find({"f-cat": {"value": "telescopes"}, "f-price": {"value": "300"}})
        want = [p["slug"] for p in build.PRODUCTS if p["category"] == "telescopes" and p["price_usd"] <= 300]
        self.assertTrue(want)
        self.assertCountEqual(slugs, want)

    def test_aperture_filter_drops_small_and_unknown(self):
        slugs, _ = self.find({"f-cat": {"value": "all"}, "f-aper": {"value": "150"}})
        def mm(p):
            m = re.search(r"([\d.]+)\s*mm", p["specs"].get("Aperture", ""))
            return float(m.group(1)) if m else 0
        want = [p["slug"] for p in build.PRODUCTS if mm(p) >= 150]
        self.assertTrue(want)
        self.assertCountEqual(slugs, want)

    def test_goto_filter(self):
        slugs, _ = self.find({"f-cat": {"value": "all"}, "f-goto": {"checked": True}})
        self.assertIn("celestron-nexstar-8se", slugs)
        self.assertNotIn("celestron-cometron-7x50", slugs)

    def test_product_text_is_escaped_and_a_missing_price_is_left_out(self):
        with mock.patch.object(build, "PRODUCTS", [hostile_product(), build.PRODUCTS[1]]):
            slugs, els = self.find({"f-cat": {"value": "all"}})
        self.assertEqual(slugs[-1], build.PRODUCTS[0]["slug"], "unknown price sorts last")
        shown = els["f-results"]["html"]
        self.assertNotIn(HOSTILE, shown)
        self.assertIn("&lt;img src=x", shown)
        self.assertEqual(shown.count('class="price"'), 1)

    def test_no_match_message(self):
        slugs, els = self.find({"f-cat": {"value": "all"}, "f-price": {"value": "0"}})
        self.assertEqual(slugs, [])
        self.assertIn("Nothing matches", els["f-results"]["html"])


@unittest.skipUnless(NODE, "needs node")
class Compare(unittest.TestCase):
    A, B = "celestron-nexstar-8se", "zwo-seestar-s50"

    def compare(self, **job):
        return run_page(build.compare_page(), build.COMPARE_SCRIPT, "cmp-data", **job)

    def picked(self, snap):
        return [snap["els"][f"cmp-{k}"]["value"] for k in "ABC"]

    def test_link_from_a_product_page_preselects_it(self):
        snap = self.compare(search=f"?a={self.A}")[0]
        self.assertEqual(self.picked(snap), [self.A, "", ""])
        self.assertTrue(snap["els"]["cmp-table"]["hidden"], "one product is not a comparison")

    def test_two_products_render_and_the_url_is_shareable(self):
        snap = self.compare(search=f"?a={self.A}&b={self.B}")[0]
        table = snap["els"]["cmp-table"]
        self.assertFalse(table["hidden"])
        for slug in (self.A, self.B):
            p = build.product_by_slug(slug)
            self.assertIn(f'href="/gear/{slug}/"', table["html"])
            self.assertIn(f"around ${p['price_usd']:,}", table["html"])
        self.assertEqual(snap["url"], f"/compare/?a={self.A}&b={self.B}")
        self.assertEqual(json.loads(snap["saved"]), [self.A, self.B])

    def test_unknown_slug_is_ignored(self):
        self.assertEqual(self.picked(self.compare(search=f"?a=no-such-thing&b={self.B}")[0]), ["", self.B, ""])

    def test_saved_picks_are_restored_and_bad_storage_falls_back(self):
        saved = self.compare(saved=json.dumps([self.B, self.A]))[0]
        self.assertEqual(self.picked(saved), [self.B, self.A, ""])
        broken = self.compare(saved="{not json")[0]
        self.assertFalse(broken["els"]["cmp-table"]["hidden"], "default pair must exist in products.json")

    def test_product_text_is_escaped_and_a_missing_price_is_a_dash(self):
        bad = hostile_product()
        with mock.patch.object(build, "PRODUCTS", [bad, build.PRODUCTS[1]]):
            snap = self.compare(search=f"?a={bad['slug']}&b={build.PRODUCTS[1]['slug']}")[0]
        shown = snap["els"]["cmp-table"]["html"]
        self.assertNotIn(HOSTILE, shown)
        self.assertIn("&lt;img src=x", shown)
        self.assertIn("<strong>\u2014</strong>", shown)

    def test_differences_only_hides_equal_rows(self):
        specs = build.product_by_slug(self.A)["specs"]
        before, after = self.compare(search=f"?a={self.A}&b={self.A}", steps=[{"cmp-diff": {"checked": True}}])
        for key in specs:
            row = f'class="rowlabel">{build.esc(key)}</th>'
            self.assertIn(row, before["els"]["cmp-table"]["html"])
            self.assertNotIn(row, after["els"]["cmp-table"]["html"])


@unittest.skipUnless(NODE, "needs node")
class Theme(unittest.TestCase):
    DARK, LIGHT = "#05070f", "#fbfbfe"

    def test_saved_theme_is_applied_before_paint(self):
        for saved, want, colour in ((None, "dark", self.DARK), ("dark", "dark", self.DARK), ("light", "light", self.LIGHT)):
            with self.subTest(saved):
                got = browse(build.THEME_HEAD_SCRIPT, store={"wtn-theme": saved} if saved else {})
                self.assertEqual((got["root"]["data-theme"], got["meta"]["content"]), (want, colour))

    def test_toggle_flips_and_remembers(self):
        scripts = (build.THEME_HEAD_SCRIPT, build.THEME_SCRIPT)
        once = browse(*scripts, steps=["toggle"])
        self.assertEqual((once["root"]["data-theme"], once["meta"]["content"], once["store"]["wtn-theme"]),
                         ("light", self.LIGHT, "light"))
        self.assertEqual(browse(*scripts, steps=["toggle", "toggle"])["store"]["wtn-theme"], "dark")

    def test_works_when_storage_is_blocked(self):
        got = browse(build.THEME_HEAD_SCRIPT, build.THEME_SCRIPT, noStorage=True, steps=["toggle"])
        self.assertEqual(got["root"]["data-theme"], "light")


@unittest.skipUnless(NODE, "needs node")
class Comments(unittest.TestCase):
    def test_loads_the_configured_discussion_category(self):
        (script,) = browse(build.giscus_block())["giscus"]
        g = build.SITE["giscus"]
        self.assertEqual(script["src"], "https://giscus.app/client.js")
        self.assertEqual((script["data-repo-id"], script["data-category-id"]), (g["repo_id"], g["category_id"]))
        # pathname mapping ties a thread to its page; a change orphans every old comment.
        self.assertEqual(script["data-mapping"], "pathname")

    def test_comments_follow_the_site_theme(self):
        self.assertEqual(browse(build.giscus_block())["giscus"][0]["data-theme"], "transparent_dark")
        self.assertEqual(browse(build.giscus_block(), store={"wtn-theme": "light"})["giscus"][0]["data-theme"], "light")
        got = browse(build.THEME_HEAD_SCRIPT, build.THEME_SCRIPT, build.giscus_block(), steps=["toggle"])
        self.assertEqual(got["frame"], [[{"giscus": {"setConfig": {"theme": "light"}}}, "https://giscus.app"]])


@unittest.skipUnless(NODE, "needs node")
class Analytics(unittest.TestCase):
    def track(self, *steps, **job):
        got = browse(build.ANALYTICS_SCRIPT, steps=list(steps), **job)
        return [e for request in got["sent"] for e in request["body"]["batch"]], got

    def test_pageview_is_sent_when_the_tab_is_hidden(self):
        events, got = self.track("hidden", path="/finder/")
        self.assertEqual([e["event"] for e in events], ["session_start", "pageview"])
        props = events[1]["properties"]
        self.assertEqual((props["game"], props["product_type"], props["page"]), ("watchthenight", "site", "/finder/"))
        self.assertEqual(got["sent"][0]["url"], "https://us.i.posthog.com/batch/")
        self.assertTrue(got["sent"][0]["body"]["api_key"])
        self.assertEqual(events[0]["distinct_id"], got["store"]["dawn-anon-id"])

    def test_shop_click_sends_the_host_only(self):
        events, _ = self.track({"click": build.amazon_url("test scope")}, {"click": "https://watchthenight.com/about/"}, "hidden")
        outbound = [e["properties"]["dest"] for e in events if e["event"] == "outbound"]
        self.assertEqual(outbound, ["www.amazon.com"], "internal links are not outbound")

    @unittest.expectedFailure
    def test_leaving_the_page_sends_what_is_still_queued(self):
        # BUG: endSession() sets enabled=false and then calls flush(), which
        # returns at once when disabled. session_end is never sent, and events
        # since the last 5 s timer are lost unless the tab was hidden first.
        events, _ = self.track({"click": "https://shop.example/"}, "pagehide")
        self.assertEqual([e["event"] for e in events[-2:]], ["outbound", "session_end"])

    def test_queue_is_sent_by_the_timer_and_at_ten_events_but_never_twice(self):
        _events, got = self.track("timer", "timer", "hidden")
        self.assertEqual(len(got["sent"]), 1)
        events, _ = self.track(*[{"click": "https://shop.example/"}] * 8)
        self.assertEqual(len(events), 10)

    def test_second_visit_keeps_the_id_and_reports_the_gap(self):
        events, got = self.track("hidden", store={"dawn-anon-id": "old-id", "dawn-last-visit": "1"})
        self.assertEqual([e["event"] for e in events], ["session_start", "return_visit", "pageview"])
        self.assertEqual({e["distinct_id"] for e in events}, {"old-id"})
        self.assertTrue(events[0]["properties"]["is_returning"])
        self.assertGreater(events[1]["properties"]["days_since_last"], 20000)

    def test_fetch_is_the_fallback_when_the_beacon_is_refused(self):
        _events, got = self.track("hidden", beacon=False)
        self.assertEqual([r["via"] for r in got["sent"]], ["fetch"])

    def test_do_not_track_and_opt_out_send_nothing(self):
        for job in ({"doNotTrack": "1"}, {"store": {"dawn-analytics-off": "1"}}):
            with self.subTest(job):
                events, got = self.track({"click": "https://shop.example/"}, "hidden", "pagehide", **job)
                self.assertEqual(events, [])
                self.assertNotIn("dawn-anon-id", got["store"])

    def test_opting_out_stops_events_and_forgets_the_id(self):
        events, got = self.track("optout", {"click": "https://shop.example/"}, "hidden", "pagehide")
        self.assertEqual(events[-1]["event"], "analytics_optout")
        self.assertEqual(got["store"]["dawn-analytics-off"], "1")
        self.assertNotIn("dawn-anon-id", got["store"])

    @unittest.expectedFailure
    def test_some_element_can_fire_cta_click(self):
        # BUG: the script reports cta_click for [data-cta], but no page has one,
        # so the event can never be sent.
        pages = build.index_page() + build.product_page(build.PRODUCTS[0]) + build.roundup_page(build.ROUNDUPS[0])
        markup = re.sub(r"<script.*?</script>", "", pages, flags=re.S)
        self.assertIn("data-cta=", markup)


if __name__ == "__main__":
    unittest.main()
