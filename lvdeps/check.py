"""Compares what a repository uses with the known problems and the newest packages."""
from collections import defaultdict
from dataclasses import dataclass, field

from . import advisories, versions
from .collect import labview_versions, packages


@dataclass
class Finding:
    id: str
    package: str
    version: str
    allowed: bool             # True when only the declared minimum allows an affected version
    severity: str
    summary: str
    fixed: str | None
    url: str
    sources: list = field(default_factory=list)


def check_packages(components, known):
    found = {}
    for item in packages(components):
        if not item.version:
            continue
        for advisory in known:
            hit, fixed = advisories.match_package(advisory, item.name, item.version)
            if not hit:
                continue
            identity = (advisory["id"], item.name.lower(), item.version, item.constraint)
            finding = found.setdefault(identity, Finding(
                advisory["id"], item.name, item.version, item.constraint == ">=",
                advisories.severity(advisory), advisory.get("summary", ""), fixed,
                next((entry["url"] for entry in advisory.get("references", [])), "")))
            finding.sources.append(item.source)
    return sorted(found.values(), key=lambda entry: (entry.package.lower(), entry.id))


def check_ni(components, records):
    """
    Groups the CVEs of NI software per product and version.
    Returns {(name, version): {"unfixed": [...], "fixed": {fix: [...]}, "check": [...]}}.
    """
    groups = defaultdict(lambda: {"unfixed": [], "fixed": defaultdict(list), "check": []})
    for major in sorted({int(text.split(".")[0]) for text in labview_versions(components)}):
        for record in records:
            verdict = advisories.match_labview_release(record, major)
            if verdict:
                group = groups[(f"LabVIEW 20{major:02d}", "")]
                (group["unfixed"] if verdict == "unfixed" else group["fixed"][verdict]).append(record)
    for item in components:
        if item.kind != "ni":
            continue
        for record in records:
            verdict = advisories.match_installed(record, item.name, item.version)
            if verdict is not False:
                groups[(item.name, item.version)]["unfixed" if verdict else "check"].append(record)
    return dict(groups)


class Catalog:
    """The newest versions in the package sources, as listed by `lvpm search --all --json`."""

    def __init__(self, entries, failed=()):
        self.failed = list(failed)  # package sources that could not be read
        self.entries = defaultdict(list)
        for entry in entries:
            self.entries[entry["name"].lower()].append(entry)

    def __contains__(self, name):
        return name.lower() in self.entries

    def newest(self, name, labview=None):
        """The newest version that runs on this LabVIEW version, such as 20.0."""
        usable = [entry for entry in self.entries.get(name.lower(), [])
                  if labview is None or float(entry.get("lv_min") or 0) <= labview]
        return max((entry["version"] for entry in usable), key=versions.key, default=None)

    def requires(self, name, version):
        for entry in self.entries.get(name.lower(), []):
            if versions.key(entry["version"]) == versions.key(version):
                return entry.get("requires", [])
        return []


def check_resolution(components, catalog):
    """
    Returns (updates, conflicts, unlisted).
    updates: (name, current, newest). conflicts: text. unlisted: names no package source has.
    """
    declared = packages(components)
    releases = [float(text) for text in labview_versions(components)]
    labview = max(releases, default=None)
    updates, conflicts, unlisted = set(), set(), set()
    by_source = defaultdict(dict)
    for item in declared:
        if item.constraint == "=" and item.version:
            by_source[item.source][item.name.lower()] = item
        if item.name not in catalog:
            unlisted.add(item.name)
            continue
        newest = catalog.newest(item.name, labview)
        # A minimum is not outdated: installing the package already gives the newest version.
        if item.constraint == "=" and item.version and newest and versions.key(newest) > versions.key(item.version):
            updates.add((item.name, item.version, newest))
    for source, present in by_source.items():
        for item in present.values():
            for need in catalog.requires(item.name, item.version):
                other = present.get(need["name"].lower())
                minimum = need.get("min")
                if other is None:
                    if source.lower().endswith((".vipc", ".lock")):
                        conflicts.add(f"{source}: {item.name} {item.version} needs {need['name']}, which is not listed")
                elif minimum and (versions.key(other.version) < versions.key(minimum)
                                  or need.get("min_exclusive") and versions.key(other.version) == versions.key(minimum)):
                    conflicts.add(f"{source}: {item.name} {item.version} needs {need['name']} "
                                  f"{minimum} or later, but {other.version} is listed")
    return sorted(updates), sorted(conflicts), sorted(unlisted, key=str.lower)
