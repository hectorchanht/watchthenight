#!/usr/bin/env python3
"""bin/push.py and bin/daily_update.sh: what they would push to main.

No network: push.py gets a fake api(), daily_update.sh runs in a temp HOME
against a fake ghapi that records each call.
"""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

FAKE_GHAPI = '''#!/usr/bin/env python3
import json, os, sys
method, path = sys.argv[1:3]
data = json.loads(sys.argv[4]) if len(sys.argv) > 4 else None
with open(os.environ["GH_LOG"], "a") as f:
    f.write(json.dumps([method, path, data]) + "\\n")
if path.endswith("/git/ref/heads/main"):
    print(json.dumps({"object": {"sha": "HEAD"}}))
elif path.endswith("/git/commits/HEAD"):
    print(json.dumps({"tree": {"sha": "OLDTREE"}}))
elif path.endswith("/git/blobs") and os.environ.get("GH_FAIL_BLOBS"):
    print(json.dumps({"message": "Server Error"}))
elif path.endswith("/git/blobs"):
    print(json.dumps({"sha": "BLOB"}))
elif path.endswith("/git/trees"):
    print(json.dumps({"sha": "NEWTREE"}))
elif path.endswith("/git/commits"):
    print(json.dumps({"sha": "NEWCOMMIT"}))
else:
    print("{}")
'''


def blob_sha(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


class PushPy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-push-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())  # runs first: main() changes directory
        self.root = tmp.name
        spec = importlib.util.spec_from_file_location("push_under_test", os.path.join(ROOT, "bin", "push.py"))
        self.push = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.push)
        self.files = {"same.txt": b"same\n", "new.bin": b"\x00\xffnew"}
        for name, raw in self.files.items():
            with open(os.path.join(self.root, name), "wb") as f:
                f.write(raw)
        self.calls = []

    def run_push(self, *files, blob=None):
        def api(method, path, data=None):
            self.calls.append((method, path, data))
            if method == "GET" and path.startswith("/git/refs"):
                return {"object": {"sha": "HEAD"}}
            if method == "GET":
                return {"tree": [{"path": "same.txt", "type": "blob", "sha": blob_sha(b"same\n")}]}
            if path == "/git/blobs":
                return {"sha": "BLOB"} if blob is None else blob
            return {"sha": "TREE" if path == "/git/trees" else "COMMIT"}
        with mock.patch.multiple(self.push, ROOT=self.root, api=api), \
                mock.patch.object(sys, "argv", ["push.py", "msg", *files]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.push.main()

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def test_pushes_only_changed_files_on_top_of_head(self):
        self.run_push("same.txt", "new.bin", "missing.txt")
        blob, tree, commit, ref = self.writes()
        self.assertEqual(base64.b64decode(blob[2]["content"]), self.files["new.bin"])
        self.assertEqual(tree[2], {"base_tree": "HEAD", "tree": [
            {"path": "new.bin", "mode": "100644", "type": "blob", "sha": "BLOB"}]})
        self.assertEqual(commit[2], {"message": "msg", "tree": "TREE", "parents": ["HEAD"]})
        self.assertEqual(ref, ("PATCH", "/git/refs/heads/main", {"sha": "COMMIT"}))

    def test_no_change_writes_nothing(self):
        self.run_push("same.txt")
        self.assertEqual(self.writes(), [])

    def test_empty_blob_sha_stops_before_main_moves(self):
        with self.assertRaises(AssertionError):
            self.run_push("new.bin", blob={"sha": ""})
        self.assertEqual([c[1] for c in self.writes()], ["/git/blobs"])


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class DailyUpdate(unittest.TestCase):
    def run_daily(self, **extra_env):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-daily-")
        self.addCleanup(tmp.cleanup)
        self.site = os.path.join(tmp.name, "workspace", "sites", "skygear")
        gh = os.path.join(tmp.name, "workspace", "skills", "github-pat", "bin", "ghapi")
        os.makedirs(self.site)
        os.makedirs(os.path.dirname(gh))
        for f in ("build.py", "tonight.py"):
            shutil.copy(os.path.join(ROOT, f), self.site)
        shutil.copytree(os.path.join(ROOT, "src"), os.path.join(self.site, "src"))
        with open(gh, "w") as f:
            f.write(FAKE_GHAPI)
        os.chmod(gh, 0o755)
        log = os.path.join(tmp.name, "gh.log")
        res = subprocess.run(
            ["bash", os.path.join(ROOT, "bin", "daily_update.sh")], capture_output=True, text=True, timeout=120,
            env={**os.environ, "HOME": tmp.name, "GH_LOG": log, "PYTHONDONTWRITEBYTECODE": "1", **extra_env})
        with open(log) as f:
            return res, [json.loads(line) for line in f]

    def test_pushes_the_fresh_build_as_one_commit_on_head(self):
        res, calls = self.run_daily()
        self.assertEqual(res.returncode, 0, res.stderr)
        tree = next(c[2] for c in calls if c[1].endswith("/git/trees"))
        self.assertEqual(tree["base_tree"], "OLDTREE")
        paths = [e["path"] for e in tree["tree"]]
        for need in ("dist/index.html", "dist/sitemap.xml", "src/tonight.json"):
            self.assertIn(need, paths)
        blobs = [base64.b64decode(c[2]["content"]) for c in calls if c[1].endswith("/git/blobs")]
        for path, raw in zip(paths, blobs, strict=True):
            with open(os.path.join(self.site, path), "rb") as f:
                self.assertEqual(raw, f.read(), path)
        commit = next(c[2] for c in calls if c[0] == "POST" and c[1].endswith("/git/commits"))
        self.assertEqual((commit["tree"], commit["parents"]), ("NEWTREE", ["HEAD"]))
        self.assertEqual(calls[-1][0], "PATCH")
        self.assertEqual(calls[-1][2], {"sha": "NEWCOMMIT"}, "must stay a fast-forward, never a force push")

    def test_failed_blob_upload_never_moves_main(self):
        res, calls = self.run_daily(GH_FAIL_BLOBS="1")
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("PATCH", [c[0] for c in calls])

    @unittest.expectedFailure
    def test_pushes_the_tonight_page(self):
        # BUG: /tonight/ says "updated daily", but it is missing from FILES, so
        # the live page keeps an old date and moon phase.
        _res, calls = self.run_daily()
        tree = next(c[2] for c in calls if c[1].endswith("/git/trees"))
        self.assertIn("dist/tonight/index.html", [e["path"] for e in tree["tree"]])


if __name__ == "__main__":
    unittest.main()
