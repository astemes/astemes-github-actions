"""Command line of lvdeps. See lvdeps/README.md."""
import argparse
import datetime
import json
import os
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import advisories, check, collect, report, sbom
from .github import GitHub, GitHubError, RemoteFiles


@dataclass
class Result:
    name: str
    private: bool = True
    components: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    ni_groups: dict = field(default_factory=dict)
    updates: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    unlisted: list = field(default_factory=list)

    @property
    def projects_only(self):
        return (any(item.source.lower().endswith(".lvproj") for item in self.components)
                and not collect.packages(self.components))


def examine(name, files, known, ni_records, catalog, private=True):
    result = Result(name, private)
    result.components, result.problems = collect.collect(files)
    result.findings = check.check_packages(result.components, known)
    result.ni_groups = check.check_ni(result.components, ni_records)
    if catalog:
        result.updates, result.conflicts, result.unlisted = check.check_resolution(result.components, catalog)
    return result


def read_catalog(path):
    """Reads the output of `lvpm search --all --json`: events, then one line with the result."""
    if not path:
        return None
    for line in Path(path).read_text("utf-8").splitlines():
        entry = json.loads(line)
        if "error" in entry:
            raise SystemExit(f"lvpm could not list the packages: {entry['error']}")
        if "result" in entry:
            return check.Catalog(entry["result"]["entries"], entry["result"].get("failed", []))
    raise SystemExit(f"{path} holds no package list")


def read_config(path):
    config = tomllib.loads(Path(path).read_text("utf-8")) if path else {}
    for rule in config.get("accept", []):
        if not rule.get("id") or not rule.get("reason") or not isinstance(rule.get("until"), datetime.date):
            raise SystemExit("every [[accept]] needs an id, a reason and an until date")
    return config


def accepted(config, repository, finding, today):
    return any(rule["id"] == finding.id and rule.get("repository", repository) == repository
               and today <= rule["until"] for rule in config.get("accept", []))


def merge_groups(results):
    merged = {}
    for result in results:
        merged.update(result.ni_groups)
    return merged


def write(path, text):
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(text, "utf-8")
    else:
        sys.stdout.write(text)


def command_sbom(args):
    components, problems = collect.collect(collect.LocalFiles(args.path))
    if args.nipkg_list:
        components += collect.read_inventory(Path(args.nipkg_list).read_bytes(), "nipkg list-installed")
    for text in problems:
        print(f"warning: {text}", file=sys.stderr)
    name = args.name or os.path.basename(os.path.abspath(args.path))
    write(args.output, sbom.cyclonedx(name, args.version, components))
    return 0


def command_check(args):
    known = advisories.load([advisories.BUILT_IN, *args.advisories])
    catalog = read_catalog(args.catalog)
    result = examine(args.name or os.path.basename(os.path.abspath(args.path)), collect.LocalFiles(args.path),
                     known, advisories.load_ni(args.ni), catalog)
    failures = [("package source", report.code(source)) for source in (catalog.failed if catalog else [])]
    write(args.output, report.overview([result], result.ni_groups, failures, bool(catalog)))
    return 2 if result.findings else 0


def command_ni(args):
    records, total = advisories.read_cve_stream(sys.stdin.buffer)
    # A broken download must not replace the list with a short one.
    if len(records) < args.at_least:
        raise SystemExit(f"only {len(records)} NI records in {total} CVE records, expected {args.at_least} or more")
    write(args.output, json.dumps(records, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(records)} NI records in {total} CVE records", file=sys.stderr)
    return 0


def command_watch(args):
    config = read_config(args.config)
    today = datetime.date.today()
    built_in, extra = advisories.load([advisories.BUILT_IN]), advisories.load(args.advisories)
    private_ids = {entry["id"] for entry in extra}
    ni_records, catalog = advisories.load_ni(args.ni), read_catalog(args.catalog)
    github = GitHub(os.environ["LVDEPS_TOKEN"], os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    skipped = {name.lower() for name in config.get("skip", [])}
    repositories = [item for item in github.repositories() if item["full_name"].lower() not in skipped]
    failures = [("package source", report.code(source)) for source in (catalog.failed if catalog else [])]

    def scan(item):
        try:
            files = RemoteFiles(github, item["full_name"], item["default_branch"])
            return examine(item["full_name"], files, built_in + extra, ni_records, catalog, item["private"])
        except GitHubError as error:
            return (item["full_name"], str(error))

    with ThreadPoolExecutor(8) as pool:
        scanned = list(pool.map(scan, repositories))
    results = [item for item in scanned if isinstance(item, Result)]
    failures += [item for item in scanned if not isinstance(item, Result)]

    for result in results:
        result.findings = [item for item in result.findings if not accepted(config, result.name, item, today)]
        if args.sbom_folder:
            write(Path(args.sbom_folder) / (result.name.replace("/", "_") + ".cdx.json"),
                  sbom.cyclonedx(result.name, "", result.components))
        if not args.open_issues:
            continue
        # Anyone can read an issue in a public repository, so private advisories stay out of it.
        shown = [item for item in result.findings if result.private or item.id not in private_ids]
        title, body = report.repository_issue(shown) if shown else ("", "")
        try:
            done = github.sync_issue(result.name, title, body, report.finding_ids(shown),
                                     "New since the last check:", "The check no longer finds any known problems.")
            if done:
                print(f"{result.name}: {done}")
        except GitHubError as error:
            failures.append((result.name, f"the issue could not be written: {error}"))

    groups = merge_groups(results)
    text = report.overview(results, groups, failures, bool(catalog))
    write(args.output, text)
    if args.open_issues and args.overview_repository:
        ids = report.ni_ids(groups) | {f"{result.name}/{name}" for result in results
                                       for name in report.finding_ids(result.findings)}
        if len(text) > 60000:
            text = text[:text.rfind("\n", 0, 60000)] + "\n\nThe rest is in the report of the workflow run.\n"
        github.sync_issue(args.overview_repository, "Dependency overview", f"{text}\n{report.marker(ids)}", ids,
                          "New since the last check:", "The check no longer finds any known problems.")
    for name, problem in failures:
        print(f"error: {name}: {problem}", file=sys.stderr)
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lvdeps", description=__doc__)
    commands = parser.add_subparsers(required=True)

    def add(name, function, text, ni=False):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(run=function)
        command.add_argument("-o", "--output", help="file to write, instead of the screen")
        if ni:
            command.add_argument("--advisories", action="append", default=[], help="more folders with OSV files")
            command.add_argument("--ni", default=advisories.NI_RECORDS, help="NI's CVE records, from ni-cves")
            command.add_argument("--catalog", help="output of `lvpm search --all --json`")
        return command

    command = add("sbom", command_sbom, "write the bill of materials of a checkout")
    command.add_argument("path", nargs="?", default=".")
    command.add_argument("--name")
    command.add_argument("--version", default="")
    command.add_argument("--nipkg-list", help="output of `nipkg list-installed` on the build machine")

    command = add("check", command_check, "check one checkout; exits with 2 if a package is vulnerable", ni=True)
    command.add_argument("path", nargs="?", default=".")
    command.add_argument("--name")

    command = add("ni-cves", command_ni, "pick NI's records out of all CVE records on standard input")
    command.add_argument("--at-least", type=int, default=100)

    command = add("watch", command_watch, "check every repository of a GitHub App installation", ni=True)
    command.add_argument("--config", help="lvdeps.toml with skipped repositories and accepted problems")
    command.add_argument("--open-issues", action="store_true", help="write issues; without it, only the report")
    command.add_argument("--overview-repository", help="private repository for the overview issue")
    command.add_argument("--sbom-folder", help="folder for one bill of materials per repository")

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
