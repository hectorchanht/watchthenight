#!/usr/bin/env python3
"""bin/*.py, bin/daily_update.sh and the Dawn Gate: what may reach main.

No network: push.py gets a fake api() or fake tools, ghpost.py a fake urlopen,
and daily_update.sh runs in a temp HOME against a fake ghapi that records each call.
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
import types
import unittest
import urllib.error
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
elif method == "PATCH" and os.environ.get("GH_FAIL_PATCH"):
    sys.exit("HTTP 422: Update is not a fast forward")
else:
    print("{}")
'''

# Stands in for both ghapi and ghpost.py: reports how it was called.
ECHO_TOOL = '''#!/usr/bin/env python3
import json, sys
if "/fail" in sys.argv[2]:
    sys.exit("HTTP 500")
print(json.dumps({"argv": sys.argv[1:], "body": sys.stdin.read() if sys.argv[1] == "POST" else ""}))
'''


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", os.path.join(ROOT, "bin", f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def blob_sha(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


class PushPy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-push-")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())  # runs first: main() changes directory
        self.root = tmp.name
        self.push = load_script("push")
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

    def real_api(self, method, path, data=None):
        tool = os.path.join(self.root, "tool")
        with open(tool, "w") as f:
            f.write(ECHO_TOOL)
        os.chmod(tool, 0o755)
        with mock.patch.multiple(self.push, GHAPI=tool, GHPOST=tool):
            return self.push.api(method, path, data)

    def test_api_sends_a_large_body_through_stdin(self):
        # One argv entry is capped at 128 KB, and a page with images is larger.
        body = {"content": "x" * 300_000}
        got = self.real_api("POST", "/git/blobs", body)
        self.assertEqual(got["argv"], ["POST", f"/repositories/{self.push.REPO_ID}/git/blobs"])
        self.assertEqual(json.loads(got["body"]), body)
        self.assertEqual(self.real_api("GET", "/git/refs")["argv"], ["GET", f"/repositories/{self.push.REPO_ID}/git/refs"])

    def test_api_error_is_raised_not_swallowed(self):
        for data in (None, {"a": 1}):
            with self.subTest(data=data), self.assertRaises(subprocess.CalledProcessError):
                self.real_api("POST" if data else "GET", "/fail", data)


class GhPost(unittest.TestCase):
    def post(self, **urlopen):
        self.auth = mock.Mock()
        fake = types.SimpleNamespace(add_surrogate_to_request=self.auth, read_json_response=lambda r: json.loads(r.read()))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(sys.modules, {"dynamic_credentials": fake}), mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(sys, "argv", ["ghpost.py", "post", "/repositories/1/git/blobs"]), \
                mock.patch.object(sys, "stdin", io.StringIO('{"content": "é"}')), \
                mock.patch("urllib.request.urlopen", **urlopen) as self.urlopen, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = load_script("ghpost").main()
        return code, out.getvalue(), err.getvalue()

    def response(self, status, body=b""):
        resp = mock.MagicMock(status=status)
        resp.__enter__.return_value = resp
        resp.read.return_value = body
        return resp

    def test_posts_stdin_to_github_with_the_scoped_credential(self):
        code, out, _ = self.post(return_value=self.response(201, b'{"sha": "BLOB"}'))
        self.assertEqual((code, json.loads(out)), (0, {"sha": "BLOB"}))
        req = self.urlopen.call_args.args[0]
        self.assertEqual((req.get_method(), req.full_url, req.data),
                         ("POST", "https://api.github.com/repositories/1/git/blobs", '{"content": "é"}'.encode()))
        self.assertEqual(self.auth.call_args, mock.call(req, "custom.github-pat", allowed_hosts=("api.github.com",)))

    def test_empty_204_reply_is_success(self):
        code, out, _ = self.post(return_value=self.response(204))
        self.assertEqual((code, json.loads(out)["ok"]), (0, True))

    def test_http_error_exits_nonzero_with_the_reason(self):
        error = urllib.error.HTTPError("https://api.github.com/x", 422, "no", {}, io.BytesIO(b"not a fast forward"))
        code, out, err = self.post(side_effect=error)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("HTTP 422: not a fast forward", err)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class DailyUpdate(unittest.TestCase):
    def run_daily(self, broken=None, **extra_env):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-daily-")
        self.addCleanup(tmp.cleanup)
        self.site = os.path.join(tmp.name, "workspace", "sites", "skygear")
        gh = os.path.join(tmp.name, "workspace", "skills", "github-pat", "bin", "ghapi")
        os.makedirs(self.site)
        os.makedirs(os.path.dirname(gh))
        for f in ("build.py", "tonight.py"):
            shutil.copy(os.path.join(ROOT, f), self.site)
        shutil.copytree(os.path.join(ROOT, "src"), os.path.join(self.site, "src"))
        if broken:
            with open(os.path.join(self.site, broken), "w") as f:
                f.write("raise SystemExit(1)\n")
        with open(gh, "w") as f:
            f.write(FAKE_GHAPI)
        os.chmod(gh, 0o755)
        log = os.path.join(tmp.name, "gh.log")
        res = subprocess.run(
            ["bash", os.path.join(ROOT, "bin", "daily_update.sh")], capture_output=True, text=True, timeout=120,
            env={**os.environ, "HOME": tmp.name, "GH_LOG": log, "PYTHONDONTWRITEBYTECODE": "1", **extra_env})
        if not os.path.exists(log):
            return res, []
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

    def test_a_failed_step_touches_nothing_on_github(self):
        for script in ("tonight.py", "build.py"):
            with self.subTest(script):
                res, calls = self.run_daily(broken=script)
                self.assertNotEqual(res.returncode, 0)
                self.assertEqual(calls, [])

    def test_a_rejected_push_is_a_failure_not_a_success_message(self):
        res, _calls = self.run_daily(GH_FAIL_PATCH="1")
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("daily update pushed", res.stdout)

    @unittest.expectedFailure
    def test_pushes_the_tonight_page(self):
        # BUG: /tonight/ says "updated daily", but it is missing from FILES, so
        # the live page keeps an old date and moon phase.
        _res, calls = self.run_daily()
        tree = next(c[2] for c in calls if c[1].endswith("/git/trees"))
        self.assertIn("dist/tonight/index.html", [e["path"] for e in tree["tree"]])


class DawnGate(unittest.TestCase):
    """Internal content must not reach this public repo. Secret names have their
    own test next to check.py; these are the folder and markdown rules."""

    def tree(self, *paths):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-gate-")
        self.addCleanup(tmp.cleanup)
        shutil.copytree(os.path.join(ROOT, ".github", "dawn-gate"), os.path.join(tmp.name, ".github", "dawn-gate"))
        for path in paths:
            full = os.path.join(tmp.name, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()
        return tmp.name

    def gate(self, *paths):
        root = self.tree(*paths)
        res = subprocess.run([sys.executable, "-B", os.path.join(root, ".github", "dawn-gate", "check.py"), root],
                             capture_output=True, text=True)
        return res.returncode, res.stdout

    def test_internal_content_is_refused(self):
        for path, why in ((".planning/audits/x.txt", "banned directory: .planning/"),
                          ("plans/x.txt", "banned directory: plans/"),
                          ("src/plans/x.txt", "banned directory: src/plans/"),
                          (".claude/settings.json", "dotfile directory: .claude/"),
                          ("NOTES.md", "internal markdown: NOTES.md"),
                          ("src/CLAUDE.md", "internal markdown: src/CLAUDE.md"),
                          ("dist/indexnow.key", "secret-pattern file: dist/indexnow.key")):
            with self.subTest(path):
                code, out = self.gate(path)
                self.assertEqual(code, 1)
                self.assertIn(why, out)

    def test_public_files_pass(self):
        code, out = self.gate("README.md", "README.en.md", "NOTICE", "src/indexnow.key", ".githooks/pre-push", "dist/.well-known/x.txt")
        self.assertEqual(code, 0, out)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_pre_push_hook_runs_the_gate(self):
        for path, want in (("README.md", 0), ("NOTES.md", 1)):
            with self.subTest(path):
                root = self.tree(path)
                hook = shutil.copy(os.path.join(ROOT, ".githooks", "pre-push"), root)
                env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
                subprocess.run(["git", "init", "-q"], cwd=root, env=env, check=True)
                res = subprocess.run(["sh", hook], cwd=root, env=env, capture_output=True, text=True)
                self.assertEqual(res.returncode, want, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
