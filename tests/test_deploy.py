#!/usr/bin/env python3
"""bin/*.py, bin/publish.sh and the Dawn Gate: what may reach main.

No network: push.py gets a fake api() or fake tools, ghpost.py a fake urlopen,
and publish.sh pushes to a local bare repo.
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


@unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "needs bash and git")
class Publish(unittest.TestCase):
    """bin/publish.sh against a local bare repo standing in for GitHub."""

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.site, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wtn-publish-")
        self.addCleanup(tmp.cleanup)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.pop("GATE_WORKFLOW", None)  # set when this suite runs inside the publish job
        self.env["GATE_POLL"] = "0"
        self.env.update(HOME=tmp.name, GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        self.site, self.remote = os.path.join(tmp.name, "site"), os.path.join(tmp.name, "remote.git")
        for d in ("src", "dist", "bin"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(self.site, d))
        for f in ("build.py", "tonight.py"):
            shutil.copy(os.path.join(ROOT, f), self.site)
        # Not the real suite: it would run this test again.
        self.write("tests/test_structure.py", "")
        self.write("tests/test_ok.py", "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n")
        self.git("init", "-q", "--bare", self.remote, cwd=tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.git("remote", "add", "origin", self.remote)
        self.commit("start")

    def write(self, path, text):
        full = os.path.join(self.site, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        self.git("push", "-q", "origin", "main")

    def publish(self):
        return subprocess.run(["bash", os.path.join(self.site, "bin", "publish.sh")],
                              env=self.env, capture_output=True, text=True, timeout=120)

    def main(self, path=None):
        return self.git("--git-dir", self.remote, *(["show", f"main:{path}"] if path else ["rev-parse", "main"]))

    def test_a_page_from_another_generator_is_replaced(self):
        for path in ("dist/index.html", "dist/tonight/index.html"):
            self.write(path, "<p>rendered by an old build.py</p>")
        self.write("src/tonight.json", json.dumps({**json.loads(self.main("src/tonight.json")), "date": "2026-11-23"}))
        self.commit("daily: from elsewhere")
        res = self.publish()
        self.assertEqual(res.returncode, 0, res.stderr)
        today = json.loads(self.main("src/tonight.json"))["date"]
        self.assertNotEqual(today, "2026-11-23")
        for path in ("dist/index.html", "dist/tonight/index.html"):
            page = self.main(path)
            self.assertIn(f'class="date">{today}<', page)
            self.assertIn("window.DA = {", page)

    def test_a_second_run_pushes_nothing(self):
        self.assertEqual(self.publish().returncode, 0)
        head = self.main()
        res = self.publish()
        self.assertEqual((res.returncode, self.main()), (0, head), res.stderr)
        self.assertIn("already current", res.stdout)

    def test_a_failed_step_pushes_nothing(self):
        for path in ("tests/test_ok.py", "tests/test_structure.py", "build.py", "tonight.py"):
            with self.subTest(path):
                self.write(path, "raise SystemExit(1)\n")
                self.write("dist/index.html", "stale")
                self.commit(f"break {path}")
                head = self.main()
                self.assertNotEqual(self.publish().returncode, 0)
                self.assertEqual(self.main(), head)

    def test_a_newer_main_is_never_overwritten(self):
        self.write("dist/index.html", "stale")
        self.commit("stale")
        old = self.git("rev-parse", "HEAD")
        self.write("src/new.txt", "newer")
        self.commit("newer")
        head = self.main()
        self.git("reset", "-q", "--hard", old)
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertEqual(self.main(), head)

    def test_a_push_refused_at_first_is_tried_again(self):
        self.write("dist/index.html", "stale")
        self.commit("stale")
        hook, mark = os.path.join(self.remote, "hooks", "pre-receive"), os.path.join(self.env["HOME"], "refused")
        with open(hook, "w") as f:
            f.write(f'#!/bin/sh\n[ -e "{mark}" ] && exit 0\ntouch "{mark}"\nexit 1\n')
        os.chmod(hook, 0o755)
        res = self.publish()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.exists(mark))
        self.assertEqual(self.main(), self.git("rev-parse", "HEAD"))

    def test_the_workflow_publishes_daily_and_on_every_push(self):
        with open(os.path.join(ROOT, ".github", "workflows", "publish.yml"), encoding="utf-8") as f:
            flow = f.read()
        for need in ("  schedule:\n    - cron:", "  push:\n    branches: [main]", "contents: write", "actions: write",
                     "GATE_WORKFLOW: dawn-gate.yml", "          bin/publish.sh 2>&1"):
            self.assertIn(need, flow)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "bin", "daily_update.sh")), "one publisher only")
        with open(os.path.join(ROOT, ".github", "workflows", "dawn-gate.yml"), encoding="utf-8") as f:
            self.assertIn("  workflow_dispatch:", f.read(), "publish.sh starts it")

    def test_main_moves_only_after_the_gate_passed_on_that_commit(self):
        fake = os.path.join(self.env["HOME"], "gh")
        log = fake + ".log"
        with open(fake, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> "$GH_LOG"\n[ "$1" = run ] && echo "$GATE_RESULT"\nexit 0\n')
        os.chmod(fake, 0o755)
        self.env.update(PATH=self.env["HOME"] + os.pathsep + self.env["PATH"], GH_LOG=log,
                        GATE_WORKFLOW="dawn-gate.yml")
        for result, moves in (("failure", False), ("", False), ("success", True)):
            with self.subTest(result=result):
                self.git("fetch", "-q", "origin")
                self.git("reset", "-q", "--hard", "origin/main")
                self.write("dist/index.html", f"stale {result}")
                self.commit("stale")
                head = self.main()
                self.env["GATE_RESULT"] = result
                self.assertEqual(self.publish().returncode == 0, moves)
                self.assertEqual(self.main() != head, moves)
                with open(log) as f:
                    self.assertIn("--commit " + self.git("rev-parse", "HEAD"), f.read())
                self.assertEqual(self.git("--git-dir", self.remote, "branch", "--list", "publish-candidate*"), "")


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
