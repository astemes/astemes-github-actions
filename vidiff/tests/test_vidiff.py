"""Tests of everything around LabVIEW. The workflow vidiff-tests.yml also compares real VIs."""
import base64
import datetime
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vidiff"))
import pages
import report
import vidiff

PNG = b"\x89PNG not really"
COMPARISON = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<report><detailInfo><comparedVIs path1="a" path2="b">
<fpChanges/><bdChanges>
{changes}
<cosmChanges detailDesc="changed from (1,2) to (3,4)" diffType="moved" objLabel="" objType="Case Structure"/>
</bdChanges><attrChanges/></comparedVIs></detailInfo></report>"""
CHANGE = ('<funcChanges detailDesc="added at (374,119)" diffType="added" imagePath1="comparison_files/1.png" '
          'imagePath2="../secret.png" objLabel="{label}" objType="SubVI"/>')


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = pathlib.Path(temporary.name).resolve()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=cwd or self.folder, check=True, capture_output=True, text=True).stdout.strip()


class ReadingLabVIEW(Folder):
    def comparison(self, text, encoding="utf-8"):
        out = self.folder / "out"
        (out / "comparison_files").mkdir(parents=True)
        (out / "comparison_files" / "1.png").write_bytes(PNG)
        (self.folder / "secret.png").write_bytes(PNG)
        (out / "comparison.xml").write_bytes(text.encode(encoding))
        return report.read_comparison(out / "comparison.xml")

    def test_changes_and_pictures(self):
        result = self.comparison(COMPARISON.format(changes=CHANGE.format(label="Sum.vi")))
        self.assertEqual(result["changes"][0]["text"], "SubVI “Sum.vi” added at (374,119)")
        # A picture outside the folder of the report is never read.
        self.assertEqual(result["changes"][0]["images"], [base64.b64encode(PNG).decode(), None])
        self.assertEqual(result["cosmetic"][0]["texts"], ["Case Structure moved changed from (1,2) to (3,4)"])

    def test_text_in_the_windows_code_page(self):
        result = self.comparison(COMPARISON.format(changes=CHANGE.format(label="Lämpötila\x01&#2;")), "cp1252")
        self.assertIn("“Lämpötila”", result["changes"][0]["text"])

    def test_print(self):
        path = self.folder / "print.html"
        path.write_text('<BODY><H2>A.vi</H2><P>Adds <B>two</B> &lt;numbers&gt;.</P><H3>Front Panel</H3>'
                        '<IMG src="data:image/png;base64,QUJD"><IMG src="https://example.com/x.png">'
                        '<H3>Position in Hierarchy</H3><IMG src="data:image/png;base64,QUJD">')
        result = report.read_print(path)
        self.assertEqual(result["description"], "Adds two <numbers>.")
        self.assertEqual(result["prints"], {"Connector Pane": [], "Front Panel": ["QUJD"], "Block Diagram": []})

    def test_failure_reason(self):
        self.assertEqual(vidiff.failure_reason("Operation output: \nLabVIEW: Unexpected file type.\nfailed"),
                         "LabVIEW: Unexpected file type.")
        self.assertEqual(vidiff.failure_reason("Error code : 66\nError message : Connection closed\n"), "Connection closed")


class Rendering(unittest.TestCase):
    INFO = {"repository": "astemes/<b>", "title": "</title><script>", "base": "a" * 40, "head": "b" * 40,
            "image": "x", "text_diff": lambda file: "header\n@@ -1 +1 @@\n-<old>\n+<new>"}

    def file(self, path, status="modified", **result):
        file = {"path": path, "old_path": path, "status": status, "submodule": False}
        return {**file, "result": result} if result else file

    def test_text_from_the_repository_is_escaped(self):
        files = [self.file("a|`<script>@x.vi", changes=[], cosmetic=[]),
                 self.file("b.vi", error="<script>"), self.file("c.lvclass"),
                 self.file("d.vi", "added", description="<script>", prints={"Front Panel": ["QUJD"]})]
        page = report.render(files, self.INFO)
        self.assertNotIn("<script", page)
        self.assertIn("<ins>+&lt;new&gt;</ins>", page)
        row = next(line for line in report.markdown(files, self.INFO).splitlines() if "@" in line or "&#64;" in line)
        self.assertEqual(row.count("|"), 4)
        self.assertNotIn("<script", row)
        self.assertNotIn("@", row)

    def test_nothing_is_linked(self):
        page = report.render([self.file("d.vi", "added", description="", prints={"Front Panel": ["QUJD"]})], self.INFO)
        self.assertNotRegex(page, r'(src|href)="(?!data:image/png|#)')

    def test_size_limit(self):
        page = report.Page()
        page.embedded = report.MAX_EMBEDDED
        self.assertIn("left out", page.image("QUJD", ""))


class Commits(Folder):
    def setUp(self):
        super().setUp()
        self.git("init", "--quiet", "--initial-branch", "main")
        self.first = self.add("one.vi", "RSRC first " * 20)
        self.git("checkout", "--quiet", "-b", "feature")
        self.second = self.add("two ä.vi", "RSRC second")
        self.git("mv", "one.vi", "moved.vi")
        self.git("commit", "--quiet", "--message", "move")
        self.feature = self.git("rev-parse", "HEAD")
        self.git("checkout", "--quiet", "main")
        self.main = self.add("other.txt", "text")
        self.git("update-ref", "refs/remotes/origin/main", self.main)

    def add(self, name, text):
        (self.folder / name).write_text(text)
        self.git("add", ".")
        self.git("commit", "--quiet", "--message", name)
        return self.git("rev-parse", "HEAD")

    def compare(self, event, base="", head=""):
        return vidiff.commits_to_compare(self.folder, base, head, event)

    def test_pull_request_leaves_out_what_happened_on_main(self):
        event = {"pull_request": {"head": {"sha": self.feature}, "base": {"sha": self.main}}}
        self.assertEqual(self.compare(event), (self.first, self.feature))

    def test_push(self):
        self.assertEqual(self.compare({"before": self.second}, head=self.feature), (self.second, self.feature))

    def test_first_push_of_a_branch(self):
        event = {"before": "0" * 40, "repository": {"default_branch": "main"}}
        self.assertEqual(self.compare(event, head=self.feature), (self.first, self.feature))

    def test_unknown_commit(self):
        with self.assertRaises(RuntimeError):
            self.compare({}, base="1234567", head=self.feature)

    def test_first_commit_of_a_repository(self):
        base, head = self.compare({}, head=self.first)
        self.assertEqual([file["status"] for file in vidiff.changed_files(self.folder, base, head)], ["added"])

    def test_changed_files(self):
        files = vidiff.changed_files(self.folder, self.first, self.feature)
        self.assertEqual(sorted((file["status"], file["old_path"], file["path"]) for file in files),
                         [("added", "two ä.vi", "two ä.vi"), ("renamed", "one.vi", "moved.vi")])


class Pages(Folder):
    """A report must survive the way existing repositories deploy their documentation."""

    def setUp(self):
        super().setUp()
        self.remote = self.folder / "remote.git"
        self.git("init", "--quiet", "--bare", str(self.remote))
        self.project = self.folder / "project"
        self.git("clone", "--quiet", str(self.remote), str(self.project))
        (self.project / "docs").mkdir()
        (self.project / "docs" / "index.md").write_text("# Docs")
        hook = os.path.relpath(ROOT / "mkdocs_builder" / "keep_ci_reports.py", self.project)
        (self.project / "mkdocs.yml").write_text(json.dumps({"site_name": "x", "hooks": [pathlib.Path(hook).as_posix()]}))
        self.git("add", ".", cwd=self.project)
        self.git("commit", "--quiet", "--message", "docs", cwd=self.project)
        self.report = self.folder / "report.html"
        self.report.write_text("report")

    def deploy(self):
        names = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
                 for key, value in (("NAME", "t"), ("EMAIL", "t@example.com"))}
        done = subprocess.run([sys.executable, "-m", "mkdocs", "gh-deploy", "--force"], cwd=self.project,
                              capture_output=True, text=True, env={**os.environ, **names})
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stderr

    def publish(self, commit):
        return pages.publish(str(self.remote), "gh-pages", "Astemes/Project", self.report, commit, "Title <b>", pause=0)

    def published(self):
        return self.git("ls-tree", "-r", "--name-only", "gh-pages", cwd=self.remote).splitlines()

    def test_no_pages_branch(self):
        self.assertIsNone(self.publish("a" * 40))

    def test_reports_survive_two_releases(self):
        self.deploy()
        self.assertEqual(self.publish("a" * 40), f"https://astemes.github.io/project/ci/diff/{'a' * 40}/")
        self.assertIn("index.html", self.published())
        self.deploy()
        self.publish("b" * 40)
        self.assertIn("Kept the CI reports", self.deploy())
        for name in ("index.html", "ci/index.html", f"ci/diff/{'a' * 40}/index.html", f"ci/diff/{'b' * 40}/index.html"):
            self.assertIn(name, self.published())
        self.assertIn("Title &lt;b&gt;", self.git("show", "gh-pages:ci/index.html", cwd=self.remote))

    def test_a_plain_build_leaves_the_reports_out(self):
        self.deploy()
        self.publish("a" * 40)
        subprocess.run([sys.executable, "-m", "mkdocs", "build", "--quiet"], cwd=self.project, check=True)
        self.assertFalse((self.project / "site" / "ci").exists())

    def test_two_jobs_publish_at_once(self):
        self.deploy()
        original, calls = pages.update, []

        def update(*args):
            original(*args)
            calls.append(args)
            if len(calls) == 1:  # another job gets in between
                self.publish("c" * 40)
        pages.update = update
        self.addCleanup(setattr, pages, "update", original)
        self.publish("a" * 40)
        names = self.published()
        self.assertIn(f"ci/diff/{'a' * 40}/index.html", names)
        self.assertIn(f"ci/diff/{'c' * 40}/index.html", names)

    def test_old_reports_are_removed(self):
        now = datetime.datetime(2026, 6, 1, tzinfo=datetime.timezone.utc)
        pages.update(self.folder, self.report, "old", "", now - datetime.timedelta(days=91))
        pages.update(self.folder, self.report, "new", "", now)
        self.assertEqual([path.name for path in (self.folder / "ci" / "diff").iterdir()], ["new"])

    def test_custom_domain(self):
        (self.folder / "CNAME").write_text("lunit.example.com\n")
        self.assertEqual(pages.site_address(self.folder, "a/b"), "https://lunit.example.com/")


if __name__ == "__main__":
    unittest.main()
