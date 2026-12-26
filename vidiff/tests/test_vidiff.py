"""Tests of everything around LabVIEW. The workflow vidiff-tests.yml also compares real VIs."""
import base64
import datetime
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vidiff"))
import numpy
from PIL import Image

import pages
import pictures
import report
import vidiff

COMPARISON = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<report><detailInfo><comparedVIs path1="a" path2="b">
<fpChanges/><bdChanges>
{changes}
<cosmChanges detailDesc="changed from (1,2) to (3,4)" diffType="moved" objLabel="" objType="Case Structure"/>
</bdChanges><attrChanges/></comparedVIs></detailInfo></report>"""


def change(kind, label="Sum.vi", type_="SubVI", ids="1_0_0_7", detail="added at (374,119)"):
    return (f'<funcChanges detailDesc="{detail}" diffType="{kind}" imagePath1="comparison_files/{ids}_1.png" '
            f'imagePath2="comparison_files/{ids}_2.png" objLabel="{label}" objType="{type_}"/>')


def diagram(seed=1, width=1600, height=900):
    """A picture with boxes in irregular places, like a block diagram."""
    random = numpy.random.default_rng(seed)
    pixels = numpy.full((height, width, 3), 255, numpy.int16)
    for _ in range(80):
        x, y = random.integers(30, width - 90), random.integers(30, height - 70)
        pixels[y:y + random.integers(10, 40), x:x + random.integers(10, 60)] = random.integers(0, 200, 3)
    return pixels


def window(whole, x, y, box=None, kind="added", width=800, height=500):
    """What LabVIEW writes for one change: a faded part with a frame around the object at box."""
    part = whole[y:y + height, x:x + width]
    result = 255 - ((255 - part) * pictures.FADED).astype(numpy.int16)
    if box:
        left, top, right, bottom = box[0] - x, box[1] - y, box[2] - x, box[3] - y
        result[top - 6:bottom + 6, left - 6:right + 6] = pictures.FRAMES[kind]
        result[top - 3:bottom + 3, left - 3:right + 3] = 255
        result[top:bottom, left:right] = part[top:bottom, left:right]
    return result


class Pictures(unittest.TestCase):
    BOX = (700, 400, 760, 430)

    def setUp(self):
        self.before = diagram()
        self.before[380:450, 680:780] = 255
        self.after = self.before.copy()
        self.after[400:430, 700:760] = (90, 20, 150)
        self.after[405:420, 710:730] = (250, 220, 10)

    def test_a_mark_is_put_on_the_whole_diagram(self):
        pairs, numbers = pictures.combine([self.before, self.after], [
            [window(self.before, 300, 200), window(self.after, 300, 200, self.BOX)]])
        self.assertEqual((len(pairs), numbers), (1, [1]))
        before, after = pairs[0]["pictures"]
        self.assertEqual(before["marks"], [])
        (number, kind, box), = after["marks"]
        self.assertEqual((number, kind), (1, "added"))
        trimmed, (expected,) = pictures.trim(self.after, [self.BOX])
        self.assertTrue(all(abs(found - wanted) <= 6 for found, wanted in zip(box, expected)))
        # Only a part is shown, and it is the same place on both sides.
        self.assertTrue(pairs[0]["cut"])
        self.assertTrue(all(abs(one - other) <= 60 for one, other in zip(before["part"][:2], after["part"][:2])))

    def test_a_change_in_a_hidden_case_gets_its_own_view(self):
        hidden_before, hidden_after = self.before.copy(), self.after.copy()
        for hidden in (hidden_before, hidden_after):
            hidden[250:380, 500:950] = diagram(5, 450, 130)
            hidden[450:600, 500:950] = diagram(6, 450, 150)
        shown = self.before.copy()
        shown[250:600, 500:950] = diagram(9, 450, 350)
        pairs, numbers = pictures.combine([shown, shown], [
            [window(hidden_before, 300, 200), window(hidden_after, 300, 200, self.BOX)]])
        self.assertEqual((len(pairs), numbers), (1, [1]))
        self.assertEqual([side["width"] <= 800 + 4 * pictures.BORDER for side in pairs[0]["pictures"]], [True, True])

    def test_colours_are_kept(self):
        picture = Image.open(io.BytesIO(base64.b64decode(pictures.encode(self.after))))
        self.assertTrue((numpy.asarray(picture.convert("RGB")) == self.after).all())


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = pathlib.Path(temporary.name).resolve()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=cwd or self.folder, check=True, capture_output=True, text=True).stdout.strip()


class ReadingLabVIEW(Folder):
    def comparison(self, *changes, encoding="utf-8"):
        out = self.folder / "out"
        (out / "comparison_files").mkdir(parents=True)
        for side in (1, 2):
            Image.fromarray(diagram().astype(numpy.uint8)).save(out / "comparison_files" / f"bd_{side}.png")
        (out / "comparison.xml").write_bytes(COMPARISON.format(changes="".join(changes)).encode(encoding))
        return report.read_comparison(out / "comparison.xml")

    def note(self, result):
        return report.note({"path": "x.vi", "old_path": "x.vi", "status": "modified", "result": result})

    def test_one_line_per_object(self):
        name = change("data type name", "a", "String Constant", "1_0_5_6", 'changed from &quot;b&quot; to &quot;a&quot;')
        value = change("data value", "a", "String Constant", "2_0_5_6", 'changed from "x" to "y"'.replace('"', "&quot;"))
        result = self.comparison(name, value, change("added", "My.lvlib:Sum.vi"), change("added", "", "Tunnel", "3_0_0_9"))
        area, = result["areas"]
        self.assertEqual([(item["action"], item["name"], item["details"]) for item in area["changes"]],
                         [("changed", "a", '"x" → "y"'.replace('"', "")), ("added", "Sum.vi", "")])
        self.assertTrue(area["wiring"])
        self.assertEqual(len(area["pairs"]), 1)
        self.assertEqual(self.note(result), "added: Sum.vi; changed: a")

    def test_only_wiring(self):
        result = self.comparison(change("wiring changes", "", ""))
        self.assertEqual(self.note(result), "wiring only, no node added, deleted or changed")

    def test_appearance_is_kept_apart(self):
        result = self.comparison(change("description", "Path"), change("description", "Path"), change("color", "Path"))
        self.assertEqual(result["areas"], [])
        self.assertEqual(self.note(result), "block diagram: 1 object moved or resized, description of Path, color of Path")

    def test_text_in_the_windows_code_page(self):
        result = self.comparison(change("added", "Lämpötila\x01&#2;"), encoding="cp1252")
        self.assertEqual(result["areas"][0]["changes"][0]["name"], "Lämpötila")

    def test_a_picture_outside_the_report_is_never_read(self):
        Image.new("RGB", (9, 9)).save(self.folder / "secret.png")
        (self.folder / "out").mkdir()
        self.assertIsNone(report.read_picture(self.folder / "out", "../secret.png"))
        self.assertIsNotNone(report.read_picture(self.folder, "secret.png"))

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
        evil = {"number": 1, "action": "added", "name": "<script>", "type": "<script>", "details": "<script>"}
        files = [self.file("a|`<script>@x.vi", properties=["<script>"], icon=False,
                           minor=[{"name": "Front panel", "moved": 0, "appearance": {"<script>": ["<script>"]}, "pair": None}],
                           areas=[{"name": "Block diagram", "wiring": True, "changes": [evil],
                                   "pairs": [pictures.pair([diagram(), None])]}]),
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
        self.assertNotIn("<script", page)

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

    def test_merged_pull_request_is_not_compared_again(self):
        def merge(committer, target):
            self.git("checkout", "--quiet", "--detach", target)
            self.git("-c", f"user.name={committer}", "merge", "--quiet", "--no-ff", self.feature,
                     "--message", "Merge pull request #1 from x/feature")
            return self.git("rev-parse", "HEAD")
        self.assertFalse(vidiff.repeats_pull_request(self.folder, self.second, self.feature))
        self.assertFalse(vidiff.repeats_pull_request(self.folder, self.first, merge("t", self.first)))
        # main has changes that the pull request did not have
        self.assertFalse(vidiff.repeats_pull_request(self.folder, self.main, merge("GitHub", self.main)))
        self.assertTrue(vidiff.repeats_pull_request(self.folder, self.first, merge("GitHub", self.first)))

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
