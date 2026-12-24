import contextlib
import datetime
import io
import json
import os
import re
import tempfile
import threading
import unittest
import zipfile
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from lvdeps import advisories, check, collect, report, sbom, versions
from lvdeps.__main__ import main
from lvdeps.collect import Component

PROJECT = b"<?xml version='1.0'?>\n<Project Type=\"Project\" LVVersion=\"%s\"></Project>"


def vipc(*packages, version="20.0", specs=None):
    rows = "".join(f"<Package><Name>{name}</Name><Dependency>{str(dependency).lower()}</Dependency></Package>"
                   for name, dependency in packages)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("config.xml", f"<VI_Package_Configuration><Target><Name>LabVIEW</Name>"
                                       f"<Version>{version}</Version>{rows}</Target></VI_Package_Configuration>")
        for name, requires in (specs or {}).items():
            archive.writestr(f"{name}.spec", f'[Dependencies]\nRequires="{requires}"\nConflicts=""\n')
    return data.getvalue()


def advisory(identifier="TEST-1", name="demo_lib", events=({"introduced": "0"}, {"fixed": "2.0"})):
    return {"id": identifier, "summary": "Test problem", "references": [{"type": "WEB", "url": "https://example.com"}],
            "affected": [{"package": {"ecosystem": "VIPM", "name": name},
                          "ranges": [{"type": "ECOSYSTEM", "events": list(events)}]}],
            "database_specific": {"severity": "HIGH"}}


def record(identifier="CVE-1", product="LabVIEW", ranges=()):
    return {"id": identifier, "title": "", "published": "2026-01-01", "score": 7.8, "url": "https://ni.com",
            "affected": [{"product": product, "ranges": list(ranges)}]}


class MemoryFiles:
    def __init__(self, files, commits=None):
        self.files, self.commits = files, commits or {}

    def paths(self):
        return sorted(self.files)

    def read(self, path):
        return self.files[path]

    def submodules(self):
        return self.commits


class Versions(unittest.TestCase):
    def test_order(self):
        self.assertEqual(versions.key("1.0"), versions.key("1.0.0"))
        self.assertLess(versions.key("1.9.1"), versions.key("1.10"))
        self.assertLess(versions.key("4.2.0b1-1"), versions.key("5.0"))

    def test_unreadable(self):
        self.assertIsNone(versions.parse("2023 Q4"))
        self.assertIsNone(versions.parse(""))

    def test_at_most_reads_builds_as_part_of_the_bound(self):
        self.assertTrue(versions.at_most("23.3.4.49152-0+f0", "23.3.4"))
        self.assertFalse(versions.at_most("23.3.5.1", "23.3.4"))


class Collect(unittest.TestCase):
    def names(self, files, **kwargs):
        components, problems = collect.collect(MemoryFiles(files, **kwargs))
        self.assertEqual(problems, [])
        return components

    def test_vipc(self):
        data = vipc(("demo_lib-1.2.3.4", False), ("base-2-1.0.0.1", True), specs={"demo_lib-1.2.3.4": "base-2>=1.0, c"})
        found = {item.name: item for item in self.names({"a/Deps.vipc": data})}
        self.assertEqual(found["demo_lib"].version, "1.2.3.4")
        self.assertEqual(found["demo_lib"].requires, ["base-2", "c"])
        self.assertTrue(found["base-2"].transitive)
        self.assertEqual(found["LabVIEW"].version, "20.0")

    def test_vipb_minimum(self):
        data = (b"<B><Package_LabVIEW_Version>20.0 (64-bit)</Package_LabVIEW_Version><Package_Dependencies>"
                b"<Additional_External_Dependencies>demo_lib &gt;=1.8</Additional_External_Dependencies>"
                b"<Additional_External_Dependencies>other</Additional_External_Dependencies></Package_Dependencies></B>")
        found = {item.name: (item.version, item.constraint) for item in self.names({"a.vipb": data})}
        self.assertEqual(found, {"demo_lib": ("1.8", ">="), "other": (None, "*"), "LabVIEW": ("20.0", ">=")})

    def test_lock_replaces_its_manifest(self):
        lock = b"""version = 4
[inputs.dependencies]
demo_lib = ">=1.0"
[[package]]
name = "demo_lib"
version = "1.5"
sha256 = "ab"
requires = ["base"]
[[package]]
name = "base"
version = "1.0"
sha256 = "cd"
[[package]]
name = "tests"
version = "3.0"
sha256 = "ef"
groups = ["dev"]
"""
        found = {item.name: item for item in self.names({"lvpm.lock": lock, "lvpm.toml": b"[dependencies]\nx = '1'"})}
        self.assertEqual(set(found), {"demo_lib", "base", "tests"})
        self.assertTrue(found["base"].transitive)
        self.assertTrue(found["tests"].optional)

    def test_manifest(self):
        text = b"""[dependencies]
a = "1.0"
b = ">=2.0"
c = "*"
d = { version = ">=3", index = "internal" }
[dependencies.dev]
e = "4.0"
"""
        found = {item.name: (item.version, item.constraint, item.optional) for item in self.names({"lvpm.toml": text})}
        self.assertEqual(found, {"a": ("1.0", "=", False), "b": ("2.0", ">=", False), "c": (None, "*", False),
                                 "d": ("3", ">=", False), "e": ("4.0", "=", True)})

    def test_other_files(self):
        found = self.names({"p/x.lvproj": PROJECT % b"26108000", "vip/demo_lib-1.0.0.1.vip": b"",
                            "inventory/nipkg.txt": "ni-daqmx  26.8.0.1-0+f0  windows_x64\n".encode("utf-16"),
                            "node_modules/y.lvproj": PROJECT % b"20008000"}, commits={"sub": "abc"})
        self.assertEqual({(item.kind, item.name, item.version) for item in found},
                         {("labview", "LabVIEW", "26.1"), ("vip", "demo_lib", "1.0.0.1"),
                          ("ni", "ni-daqmx", "26.8.0.1-0+f0"), ("git", "sub", "abc")})

    def test_broken_files_are_reported(self):
        bomb = b'<!DOCTYPE x [<!ENTITY a "b">]><x/>'
        components, problems = collect.collect(MemoryFiles(
            {"a.vipc": b"no zip", "b.vipb": bomb, "c.vipb": b"<x", "lvpm.lock": b"= ="}))
        self.assertEqual((components, len(problems)), ([], 4))


class Advisories(unittest.TestCase):
    def test_built_in_files_load(self):
        self.assertTrue(advisories.load([advisories.BUILT_IN]))
        self.assertGreater(len(advisories.load_ni()), 90)

    def test_ranges(self):
        events = ({"introduced": "1.0"}, {"fixed": "1.5"}, {"introduced": "2.0"}, {"last_affected": "2.3"})
        hits = {version: advisories.match_package(advisory(events=events), "Demo_Lib", version)
                for version in ("0.9", "1.0", "1.4.9", "1.5", "2.0", "2.3.0", "2.3.1")}
        self.assertEqual(hits, {"0.9": (False, None), "1.0": (True, "1.5"), "1.4.9": (True, "1.5"), "1.5": (False, None),
                                "2.0": (True, None), "2.3.0": (True, None), "2.3.1": (False, None)})

    def test_other_package(self):
        self.assertEqual(advisories.match_package(advisory(), "demo", "1.0"), (False, None))

    def test_labview_releases(self):
        ranges = [{"version": "0", "lessThan": "23.0.0"}, {"version": "23.1.0", "lessThan": "23.3.9"},
                  {"version": "24.1.0", "lessThanOrEqual": "24.3.4"}]
        found = {major: advisories.match_labview_release(record(ranges=ranges), major) for major in (20, 22, 23, 24, 25)}
        self.assertEqual(found, {20: "unfixed", 22: "unfixed", 23: "23.3.9", 24: "newer than 24.3.4", 25: None})

    def test_labview_release_with_a_fix_in_an_older_release(self):
        ranges = [{"version": "0", "lessThanOrEqual": "22.3.6"}]
        self.assertEqual(advisories.match_labview_release(record(ranges=ranges), 20), "unfixed")
        self.assertEqual(advisories.match_labview_release(record(ranges=ranges), 22), "newer than 22.3.6")

    def test_installed_packages(self):
        daqmx = record(product="NI-DAQmx", ranges=[{"version": "0", "lessThanOrEqual": "26.8.0"}])
        self.assertTrue(advisories.match_installed(daqmx, "ni-daqmx", "26.8.0.49200-0+f48"))
        self.assertFalse(advisories.match_installed(daqmx, "ni-daqmx", "26.8.1.49152-0+f0"))
        self.assertFalse(advisories.match_installed(daqmx, "ni-daqmx-labview-support", "20.0"))
        labview = record(ranges=[{"version": "0", "lessThan": "23.0.0"}])
        self.assertTrue(advisories.match_installed(labview, "ni-labview-2020-core-x86-en", "20.0.1.49152-0+f0"))
        text = record(product="VeriStand", ranges=[{"version": "0", "lessThanOrEqual": "2023 Q4"}])
        self.assertIsNone(advisories.match_installed(text, "ni-veristand-2023", "23.8.0"))

    def test_cve_stream(self):
        def cve(number, assigner, state="PUBLISHED"):
            return json.dumps({"dataType": "CVE_RECORD", "cveMetadata": {
                "cveId": f"CVE-{number}", "assignerShortName": assigner, "state": state, "datePublished": "2026-01-02T"},
                "containers": {"cna": {"title": "T", "metrics": [{"cvssV3_1": {"baseScore": 7.8}}],
                                       "references": [{"url": "https://ni.com"}],
                                       "affected": [{"product": "LabVIEW", "versions": [
                                           {"status": "affected", "version": "0", "lessThan": "23.0.0"},
                                           {"status": "unaffected", "version": "23.0.0"}]}]}}}, indent=1).encode()
        data = b"".join((cve(2, "NI"), cve(1, "NI"), cve(3, "mitre"), cve(4, "NI", "REJECTED")))

        class Slow(io.BytesIO):
            def read(self, size=-1):
                return super().read(37)

        for stream in (io.BytesIO(data), Slow(data)):
            records, total = advisories.read_cve_stream(stream)
            self.assertEqual([item["id"] for item in records], ["CVE-1", "CVE-2"])
            self.assertEqual(total, 4)
        self.assertEqual(records[0]["affected"], [{"product": "LabVIEW", "ranges": [{"version": "0", "lessThan": "23.0.0"}]}])
        self.assertEqual(records[0]["score"], 7.8)


class Check(unittest.TestCase):
    def test_minimum_that_allows_a_vulnerable_version(self):
        items = [Component("demo_lib", "1.0", "vip", "a.vipb", ">="), Component("demo_lib", "2.0", "vip", "b.vipc")]
        found = check.check_packages(items, [advisory()])
        self.assertEqual([(item.version, item.allowed, item.fixed) for item in found], [("1.0", True, "2.0")])

    def test_resolution(self):
        catalog = check.Catalog([
            {"name": "demo_lib", "version": "1.0", "lv_min": 9.0, "requires": [{"name": "Base", "min": "2.0"}]},
            {"name": "demo_lib", "version": "1.10", "lv_min": 20.0, "requires": []},
            {"name": "demo_lib", "version": "3.0", "lv_min": 24.0, "requires": []},
            {"name": "base", "version": "2.0", "lv_min": 0.0, "requires": []}])
        labview = Component("LabVIEW", "20.0", "labview", "x.lvproj", ">=")
        demo = Component("demo_lib", "1.0", "vip", "a.vipc")
        own = Component("own_lib", "1.0", "vip", "a.vipc")
        minimum = Component("demo_lib", "1.0", "vip", "a.vipb", ">=")
        updates, conflicts, unlisted = check.check_resolution([labview, demo, own, minimum], catalog)
        self.assertEqual(updates, [("demo_lib", "1.0", "1.10")])
        self.assertEqual(conflicts, ["a.vipc: demo_lib 1.0 needs Base, which is not listed"])
        self.assertEqual(unlisted, ["own_lib"])
        old = Component("base", "1.0", "vip", "a.vipc")
        conflicts = check.check_resolution([labview, demo, old], catalog)[1]
        self.assertEqual(conflicts, ["a.vipc: demo_lib 1.0 needs Base 2.0 or later, but 1.0 is listed"])


class Output(unittest.TestCase):
    def test_sbom(self):
        items = [Component("Demo", "1.0", "vip", "lvpm.lock", sha256="ab" * 32, requires=["base"]),
                 Component("base", "2.0", "vip", "lvpm.lock", transitive=True),
                 Component("demo", "1.0", "vip", "a.vipc"),
                 Component("base", "1.0", "vip", "a.vipb", ">=")]
        text = sbom.cyclonedx("repo", "1.2", items)
        self.assertEqual(text, sbom.cyclonedx("repo", "1.2", list(items)))
        document = json.loads(text)
        self.assertEqual(len(document["components"]), 3)
        demo = next(item for item in document["components"] if item["name"] == "Demo")
        self.assertEqual([entry["value"] for entry in demo["properties"]], ["a.vipc", "lvpm.lock"])
        link = next(item for item in document["dependencies"] if item["ref"] == demo["bom-ref"])
        self.assertEqual(link["dependsOn"], ["pkg:generic/vipm/base@2.0"])
        references = [item["bom-ref"] for item in document["components"]]
        self.assertEqual(len(references), len(set(references)))

    def test_repository_text_cannot_add_markdown(self):
        self.assertEqual(report.code("a`b|c\n@team <!-- x -->"), "`a b c @team  !-- x --`")

    def test_marker(self):
        self.assertEqual(report.marked_ids(f"text\n{report.marker(['b', 'a'])}"), {"a", "b"})
        self.assertIsNone(report.marked_ids("text"))


class FakeGitHub(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        state, path = self.server.state, self.path.split("?")[0]
        if path == "/installation/repositories":
            return self.answer({"repositories": [
                {"full_name": name, "private": private, "archived": False, "fork": False, "default_branch": "main"}
                for name, private in state["repositories"].items()]})
        repository, _, rest = path.removeprefix("/repos/").partition("/git/") if "/git/" in path \
            else path.removeprefix("/repos/").partition("/issues")
        files = state["files"].get(repository)
        if rest.startswith("trees/"):
            if files == {}:
                return self.answer({"message": "Git Repository is empty."}, 409)
            if files is None:
                return self.answer({"message": "Not Found"}, 404)
            return self.answer({"tree": [{"path": name, "sha": f"sha{index}", "type": "blob"}
                                         for index, name in enumerate(sorted(files))]})
        if rest.startswith("blobs/"):
            name = sorted(files)[int(rest.removeprefix("blobs/sha"))]
            return self.answer({"content": b64encode(files[name]).decode()})
        return self.answer([item for item in state["issues"].get(repository, []) if item["state"] == "open"])

    def do_POST(self):
        self.change()

    do_PATCH = do_POST

    def change(self):
        state = self.server.state
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        match = re.fullmatch(r"/repos/([^/]+/[^/]+)/issues(?:/(\d+)(/comments)?)?", self.path)
        issues = state["issues"].setdefault(match.group(1), [])
        if match.group(3):
            state["comments"].append((match.group(1), body["body"]))
        elif match.group(2):
            issues[int(match.group(2)) - 1].update(body)
        else:
            issues.append({"number": len(issues) + 1, "state": "open", "user": {"type": "Bot"}, **body})
        self.answer({"number": len(issues)})


class Watch(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGitHub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.state = self.server.state = {
            "repositories": {"o/bad": True, "o/good": True, "o/open": False},
            "files": {"o/bad": {"d.vipc": vipc(("demo_lib-1.0.0.1", False))},
                      "o/good": {"d.vipc": vipc(("demo_lib-2.0.0.1", False))},
                      "o/open": {"d.vipc": vipc(("demo_lib-1.0.0.1", False))}},
            "issues": {}, "comments": []}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / "advisories").mkdir()
        self.advise(advisory())

    def advise(self, *entries):
        for path in (self.folder / "advisories").iterdir():
            path.unlink()
        for entry in entries:
            (self.folder / "advisories" / f"{entry['id']}.json").write_text(json.dumps(entry))

    def run_watch(self, *extra, issues=True):
        arguments = ["watch", "--advisories", str(self.folder / "advisories"), "-o", str(self.folder / "report.md"), *extra]
        if issues:
            arguments += ["--open-issues", "--overview-repository", "o/watch"]
        environment = {"LVDEPS_TOKEN": "t", "GITHUB_API_URL": f"http://127.0.0.1:{self.server.server_port}"}
        self.errors = io.StringIO()
        with mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(self.errors):
            return main(arguments)

    def issues(self, name):
        return self.state["issues"].get(name, [])

    def test_a_test_advisory_opens_one_issue_in_the_right_repository(self):
        self.assertEqual(self.run_watch(), 0)
        self.assertEqual(self.run_watch(), 0)
        self.assertEqual(self.issues("o/good"), [])
        self.assertEqual([issue["title"] for issue in self.issues("o/bad")], ["Vulnerable package: demo_lib"])
        self.assertIn("Update to 2.0 or later", self.issues("o/bad")[0]["body"])
        self.assertEqual(self.state["comments"], [])

    def test_a_private_advisory_stays_out_of_a_public_repository(self):
        self.run_watch()
        self.assertEqual(self.issues("o/open"), [])
        self.assertIn("### `o/open`", (self.folder / "report.md").read_text())

    def test_new_problem_comments_and_solved_problem_closes(self):
        self.run_watch()
        self.advise(advisory(), advisory("TEST-2"))
        self.run_watch()
        self.assertIn(("o/bad", "New since the last check: TEST-2/demo_lib"), self.state["comments"])
        self.state["files"]["o/bad"]["d.vipc"] = vipc(("demo_lib-2.1.0.1", False))
        self.run_watch()
        self.assertEqual([issue["state"] for issue in self.issues("o/bad")], ["closed"])

    def test_an_issue_with_a_copied_marker_is_left_alone(self):
        planted = {"number": 1, "state": "open", "user": {"type": "User"}, "title": "x", "body": report.marker(["a"])}
        self.state["issues"]["o/good"] = [planted]
        self.run_watch()
        self.assertEqual(self.issues("o/good"), [planted])
        self.assertEqual(planted["state"], "open")

    def test_without_open_issues_nothing_is_written(self):
        self.assertEqual(self.run_watch("--sbom-folder", str(self.folder / "sbom"), issues=False), 0)
        self.assertEqual(self.state["issues"], {})
        self.assertTrue((self.folder / "sbom" / "o_bad.cdx.json").exists())

    def test_an_unreadable_repository_fails_the_run_but_not_the_others(self):
        self.state["repositories"]["o/gone"] = True
        self.assertEqual(self.run_watch(), 1)
        self.assertIn("o/gone", self.errors.getvalue())
        self.assertEqual(len(self.issues("o/bad")), 1)

    def test_package_list_of_lvpm(self):
        catalog = self.folder / "catalog.jsonl"
        entry = {"name": "demo_lib", "version": "3.0", "lv_min": 9.0, "requires": []}
        catalog.write_text('{"event": "x"}\n' + json.dumps({"result": {"entries": [entry], "failed": [], "sources": []}}))
        self.assertEqual(self.run_watch("--catalog", str(catalog)), 0)
        self.assertIn("| `o/bad` | `demo_lib` | `1.0.0.1` | `3.0` |", (self.folder / "report.md").read_text())
        catalog.write_text(json.dumps({"result": {"entries": [entry], "failed": ["http://x"], "sources": []}}))
        self.assertEqual(self.run_watch("--catalog", str(catalog)), 1)

    def test_an_empty_repository_is_not_a_failure(self):
        self.state["repositories"]["o/new"] = True
        self.state["files"]["o/new"] = {}
        self.assertEqual(self.run_watch(), 0)

    def test_accepted_problem_until_its_date(self):
        config = self.folder / "lvdeps.toml"
        for days, count in ((1, 0), (-1, 1)):
            until = datetime.date.today() + datetime.timedelta(days=days)
            config.write_text(f'skip = ["O/open"]\n[[accept]]\nid = "TEST-1"\nrepository = "o/bad"\n'
                              f'reason = "not reachable"\nuntil = {until}\n')
            self.run_watch("--config", str(config))
            self.assertEqual(len(self.issues("o/bad")), count)


if __name__ == "__main__":
    unittest.main()
