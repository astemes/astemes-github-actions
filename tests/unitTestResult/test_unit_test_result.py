"""Runs UnitTestResult.ps1 against a small stand-in for the GitHub API.

Uses Windows PowerShell where there is one, as on the runners, and PowerShell 7 elsewhere.
"""
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "unitTestResult" / "UnitTestResult.ps1"
REPORTS = ROOT / "tests" / "compat" / "reports"
SHELL = shutil.which("powershell") or shutil.which("pwsh")
SHA = "a" * 40
OTHER_SHA = "b" * 40


class GitHub:
    """The parts of the GitHub API the script uses, for one repository."""

    def __init__(self):
        self.statuses, self.tags, self.releases, self.calls = [], [], {}, []
        self.fail_with = None
        self.on_patch = None
        github = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else None
                github.calls.append((self.command, self.path, body))
                code, answer = github.answer(self.command, self.path, body)
                data = json.dumps(answer, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = handle_any

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add_status(self, context, description, state="success"):
        self.statuses = [s for s in self.statuses if s["context"] != context]
        self.statuses.append({"context": context, "description": description, "state": state, "target_url": "https://run"})

    def answer(self, method, path, body):
        if self.fail_with:
            return self.fail_with, {"message": "Resource not accessible by integration"}
        path = path.replace("/repos/astemes/demo/", "")
        if method == "POST" and path == f"statuses/{SHA}":
            self.add_status(body["context"], body["description"], body["state"])
            return 201, {}
        if path.startswith(f"commits/{SHA}/status"):
            return 200, {"statuses": self.statuses}
        if path.startswith("tags?"):
            page = int(re.search(r"[?&]page=(\d+)", path).group(1))
            return 200, self.tags[(page - 1) * 100:page * 100]
        if path.startswith("releases?"):
            return 200, list(self.releases.values())
        match = re.fullmatch(r"releases/(\d+)", path)
        if match and int(match.group(1)) in self.releases:
            release = self.releases[int(match.group(1))]
            if method == "PATCH":
                release.update(body)
                if self.on_patch:
                    callback, self.on_patch = self.on_patch, None
                    callback()
            return 200, release
        return 404, {"message": "Not Found"}

    def add_release(self, id, tag, sha=SHA, body=""):
        self.tags.append({"name": tag, "commit": {"sha": sha}})
        self.releases[id] = {"id": id, "tag_name": tag, "body": body, "prerelease": True}


class UnitTestResultTest(unittest.TestCase):
    def setUp(self):
        self.github = GitHub()
        self.addCleanup(self.github.server.server_close)
        self.addCleanup(self.github.server.shutdown)

    def run_script(self, *args, **env):
        variables = dict(
            os.environ, GITHUB_API_URL=self.github.url, GITHUB_SERVER_URL="https://github.com",
            GITHUB_REPOSITORY="astemes/demo", GITHUB_SHA=SHA, GITHUB_RUN_ID="42",
            GITHUB_EVENT_NAME="push", GITHUB_TOKEN="test", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        variables.update(env)
        done = subprocess.run(
            [SHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args],
            env=variables, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        output = done.stdout.decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, output)
        return output

    def record(self, report="failing.xml", project="tests", **env):
        return self.run_script("-Record", "-ReportPath", str(REPORTS / report), "-Project", project, **env)

    def body(self, id=1):
        return self.github.releases[id]["body"]

    def test_tests_finish_before_the_release(self):
        self.record()
        self.assertEqual(self.github.statuses[0]["state"], "failure")
        self.assertEqual(self.github.statuses[0]["description"], "2 of 4 tests failed, 1 skipped")
        self.github.add_release(1, "v1.0.0")
        self.run_script("-ReleaseId", "1")
        self.assertIn("**Unit tests:** :x: [2 of 4 tests failed, 1 skipped](https://run) for commit aaaaaaa", self.body())

    def test_tests_finish_after_the_release(self):
        self.github.add_release(1, "v1.0.0", body="My notes \u2013 \u00e5\u00e4\u00f6")
        self.github.add_release(2, "v0.9.0", sha=OTHER_SHA)
        self.run_script("-ReleaseId", "1")
        self.assertIn("no result for commit aaaaaaa yet", self.body())
        self.record("passing.xml")
        self.assertTrue(self.body().startswith("My notes \u2013 \u00e5\u00e4\u00f6\n\n"), self.body())
        self.assertIn(":white_check_mark: [2 of 3 tests passed, 1 skipped]", self.body())
        self.assertNotIn("no result", self.body())
        self.assertEqual(self.body(2), "", "a release of another commit must not change")

    def test_only_the_text_of_the_release_is_changed(self):
        self.github.add_release(1, "v1.0.0")
        self.run_script("-ReleaseId", "1")
        patches = [body for method, _, body in self.github.calls if method == "PATCH"]
        self.assertEqual([list(p) for p in patches], [["body"]])

    def test_result_saved_while_the_release_is_written(self):
        self.github.add_release(1, "v1.0.0")
        self.github.on_patch = lambda: self.github.add_status("LUnit Tests (tests)", "5 of 5 tests passed")
        self.run_script("-ReleaseId", "1")
        self.assertIn("5 of 5 tests passed", self.body())

    def test_repeated_updates_keep_one_block(self):
        self.github.add_release(1, "v1.0.0", body="Before\n")
        for report in ("failing.xml", "passing.xml", "passing.xml"):
            self.record(report)
        self.assertEqual(self.body().count("unit-test-result:start"), 1)
        self.assertEqual(self.body().count("Unit tests"), 1)

    def test_several_projects(self):
        self.github.add_release(1, "v1.0.0")
        self.record("failing.xml", "source\\A.lvproj")
        self.record("passing.xml", "source\\B.lvproj")
        self.assertIn("**Unit tests `source/A.lvproj`:** :x:", self.body())
        self.assertIn("**Unit tests `source/B.lvproj`:** :white_check_mark:", self.body())

    def test_fail_on_error_off_keeps_the_commit_green_but_shows_the_failure(self):
        self.github.add_release(1, "v1.0.0")
        self.run_script("-Record", "-ReportPath", str(REPORTS / "failing.xml"), "-Project", "tests", "-FailOnError", "false")
        self.assertEqual(self.github.statuses[0]["state"], "success")
        self.assertIn(":x: [2 of 4 tests failed", self.body())

    def test_missing_report(self):
        self.record("missing.xml")
        self.assertEqual(self.github.statuses[0]["state"], "error")
        self.assertEqual(self.github.statuses[0]["description"], "The tests did not finish")

    def test_tag_on_a_later_page(self):
        self.github.tags = [{"name": f"v0.0.{i}", "commit": {"sha": OTHER_SHA}} for i in range(150)]
        self.github.add_release(1, "v1.0.0")
        self.record()
        self.assertIn("2 of 4 tests failed", self.body())

    def test_pull_request_is_not_recorded(self):
        self.record(GITHUB_EVENT_NAME="pull_request")
        self.assertEqual(self.github.calls, [])

    def test_read_only_token_is_only_a_warning(self):
        self.github.fail_with = 403
        self.assertIn("not shown on the release", self.record())
        self.assertIn("not shown on the release", self.run_script("-ReleaseId", "1"))


if __name__ == "__main__":
    unittest.main()
