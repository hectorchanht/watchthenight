#!/usr/bin/env python3
"""Site-structure guard: the GSMArena-style legs and user comments stay shipped.

Checks the deployed artifact (dist/) and build.py's comment block:
  - every product page has grouped spec sections, a compare link and a working
    giscus "User opinions" block (repo + category IDs from src/site.json);
  - the whole-site tools (/finder/, /compare/) exist and are linked site-wide.
Each check is proven failing-if-broken by mutating a temp copy.

Usage: python3 tests/test_structure.py   (stdlib only; exit 0 = pass)
"""
import json
import os
import re
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def check_dist(dist, site):
    errs = []
    g = site.get("giscus") or {}
    if not g.get("repo_id") or not g.get("category_id"):
        errs.append("src/site.json: giscus repo_id/category_id missing (comments would vanish)")
    gear = os.path.join(dist, "gear")
    slugs = sorted(os.listdir(gear)) if os.path.isdir(gear) else []
    if not slugs:
        errs.append("dist/gear: no product pages")
    for slug in slugs:
        f = os.path.join(gear, slug, "index.html")
        if not os.path.isfile(f):
            errs.append(f"gear/{slug}: no index.html")
            continue
        html = open(f, encoding="utf-8").read()
        if 'id="giscus-root"' not in html or "giscus.app/client.js" not in html:
            errs.append(f"gear/{slug}: no giscus comments block")
        if g.get("repo_id") and g["repo_id"] not in html:
            errs.append(f"gear/{slug}: giscus repo_id not wired")
        if "User opinions" not in html:
            errs.append(f"gear/{slug}: no User opinions section")
        if not re.search(r'class="spech"', html):
            errs.append(f"gear/{slug}: specs not grouped into sections")
        if f'/compare/?a={slug}' not in html:
            errs.append(f"gear/{slug}: no compare link")
    for page in ("finder", "compare"):
        if not os.path.isfile(os.path.join(dist, page, "index.html")):
            errs.append(f"dist/{page}/index.html missing")
    home = os.path.join(dist, "index.html")
    nav = open(home, encoding="utf-8").read() if os.path.isfile(home) else ""
    for page in ("finder", "compare"):
        if f'href="/{page}/"' not in nav:
            errs.append(f"home page does not link /{page}/")
    return errs


def load_site(root):
    with open(os.path.join(root, "src", "site.json"), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    dist = os.path.join(ROOT, "dist")
    site = load_site(ROOT)
    errs = check_dist(dist, site)
    assert not errs, "site structure broken:\n  " + "\n  ".join(errs)

    # build.py emits the giscus block from config, and drops it when config is gone.
    sys.path.insert(0, ROOT)
    import build  # noqa: E402  (module-level code only loads src/*.json)
    block = build.giscus_block()
    assert site["giscus"]["repo_id"] in block and site["giscus"]["category_id"] in block, \
        "build.giscus_block() does not wire the configured repo/category"
    saved = build.SITE.get("giscus")
    build.SITE["giscus"] = {}
    try:
        assert build.giscus_block() == "", "giscus_block() should be empty without config"
    finally:
        build.SITE["giscus"] = saved

    # Failing-if-broken: each mutation of a temp copy must be caught.
    first = sorted(os.listdir(os.path.join(dist, "gear")))[0]
    mutations = {
        "comments removed": (f"gear/{first}/index.html", 'id="giscus-root"', 'id="x"'),
        "spec groups flattened": (f"gear/{first}/index.html", 'class="spech"', 'class="x"'),
        "finder unlinked": ("index.html", 'href="/finder/"', 'href="/x/"'),
    }
    for name, (rel, old, new) in mutations.items():
        tmp = tempfile.mkdtemp(prefix="wtn-struct-")
        try:
            shutil.copytree(dist, os.path.join(tmp, "dist"))
            p = os.path.join(tmp, "dist", rel)
            html = open(p, encoding="utf-8").read()
            assert old in html, f"mutation '{name}': anchor not found"
            open(p, "w", encoding="utf-8").write(html.replace(old, new))
            assert check_dist(os.path.join(tmp, "dist"), site), f"mutation '{name}' was not caught"
        finally:
            shutil.rmtree(tmp)
    assert check_dist(dist, {**site, "giscus": {}}), "missing giscus config was not caught"
    shutil.rmtree(os.path.join(ROOT, "__pycache__"), ignore_errors=True)
    print(f"structure ok: {len(os.listdir(os.path.join(dist, 'gear')))} product pages with comments + grouped specs; finder + compare linked")


if __name__ == "__main__":
    main()
