"""Reads the dependencies that a repository declares. Nothing in the repository is executed."""
import io
import json
import os
import posixpath
import re
import subprocess
import tomllib
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree

MAX_XML = 10 * 1024 * 1024
SKIPPED_FOLDERS = {".git", "node_modules", ".lv-venv", "builds"}


@dataclass
class Component:
    name: str
    version: str | None       # exact version, or the minimum when constraint is ">="
    kind: str                 # "vip", "ni" (installed NI package), "labview" or "git"
    source: str               # file the entry was read from
    constraint: str = "="     # "=" exact, ">=" minimum, "*" any
    optional: bool = False    # development or test only
    transitive: bool = False
    sha256: str | None = None
    requires: list = field(default_factory=list)

    @property
    def key(self):
        return (self.kind, self.name.lower())


class LocalFiles:
    """The files of a checkout on disk."""

    def __init__(self, root):
        self.root = root

    def paths(self):
        found = []
        for folder, folders, files in os.walk(self.root):
            folders[:] = [name for name in folders if name not in SKIPPED_FOLDERS]
            for name in files:
                full = os.path.join(folder, name)
                found.append(os.path.relpath(full, self.root).replace(os.sep, "/"))
        return sorted(found)

    def read(self, path):
        with open(os.path.join(self.root, *path.split("/")), "rb") as file:
            return file.read()

    def submodules(self):
        result = subprocess.run(["git", "-C", self.root, "ls-files", "--stage"],
                                capture_output=True, text=True)
        rows = (line.split(None, 3) for line in result.stdout.splitlines() if line.startswith("160000"))
        return {row[3]: row[1] for row in rows}


def _split_name(text):
    """astemes_lib_lunit-1.2.29.17 -> (astemes_lib_lunit, 1.2.29.17)"""
    match = re.fullmatch(r"(.+?)-(\d[\w.]*?(?:-\d+)?)", text)
    return match.groups() if match else (text, None)


def _requirements(text):
    """Requirements as written in a spec or .vipb: "a_lib >=1.0, b_lib=2.0"."""
    for part in re.split(r"[,\n]", text or ""):
        match = re.fullmatch(r"\s*([^\s<>=]+)\s*(?:(>=|<=|=|>|<)\s*([\d.]+\S*))?\s*", part)
        if match:
            yield match.group(1), match.group(2), match.group(3)


def _requirement_component(name, operator, version, **kwargs):
    if operator == "=":
        return Component(name, version, constraint="=", **kwargs)
    if operator in (">=", ">"):
        return Component(name, version, constraint=">=", **kwargs)
    return Component(name, None, constraint="*", **kwargs)


def _xml(data):
    if len(data) > MAX_XML:
        raise ValueError("XML file over 10 MiB")
    if b"<!ENTITY" in data:
        raise ValueError("XML with entity definitions")
    return ElementTree.fromstring(data)


def read_vipc(data, path):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.getinfo("config.xml").file_size > MAX_XML:
            raise ValueError("config.xml over 10 MiB")
        root = _xml(archive.read("config.xml"))
        specs = {}
        for name in archive.namelist():
            if name.lower().endswith(".spec") and archive.getinfo(name).file_size < MAX_XML:
                text = archive.read(name).decode("utf-8", "replace")
                match = re.search(r'^Requires="?([^"\r\n]*)', text, re.MULTILINE)
                requires = _requirements(match.group(1) if match else "")
                specs[name[:-5].lower()] = [requirement[0] for requirement in requires]
    for target in root.iter("Target"):
        year = (target.findtext("Version") or "").strip()
        if year:
            yield Component("LabVIEW", year, "labview", path, ">=")
        for package in target.iter("Package"):
            full = (package.findtext("Name") or "").strip()
            name, version = _split_name(full)
            if name:
                yield Component(name, version, "vip", path, "=" if version else "*",
                                transitive=(package.findtext("Dependency") or "").lower() == "true",
                                requires=specs.get(full.lower(), []))


def read_vipb(data, path):
    root = _xml(data)
    for element in root.iter("Additional_External_Dependencies"):
        for name, operator, version in _requirements(element.text):
            yield _requirement_component(name, operator, version, kind="vip", source=path)
    year = (root.findtext(".//Package_LabVIEW_Version") or "").split()
    if year:
        yield Component("LabVIEW", year[0], "labview", path, ">=")


def read_package_file(path):
    """A package file committed to the repository. Its name holds its version."""
    name, version = _split_name(posixpath.splitext(posixpath.basename(path))[0])
    yield Component(name, version, "vip", path, "=" if version else "*")


def read_lock(data, path):
    lock = tomllib.loads(data.decode("utf-8-sig"))
    direct = {name.lower() for name in lock.get("inputs", {}).get("dependencies", {})}
    for package in lock.get("package", []):
        yield Component(package["name"], package["version"], "vip", path,
                        optional=bool(package.get("groups")),
                        transitive=package["name"].lower() not in direct and not package.get("groups"),
                        sha256=package.get("sha256"), requires=package.get("requires", []))


def _manifest_dependencies(table, path, optional=False):
    for name, value in table.items():
        if isinstance(value, dict) and not {"version", "github", "index", "include-groups"} & value.keys():
            yield from _manifest_dependencies(value, path, optional=True)
            continue
        if name == "include-groups":
            continue
        text = value.get("version", "*") if isinstance(value, dict) else str(value)
        match = re.fullmatch(r"\s*(>=|=)?\s*(\d\S*)\s*", text)
        if match:
            yield Component(name, match.group(2), "vip", path, match.group(1) or "=", optional)
        else:
            yield Component(name, None, "vip", path, "*", optional)


def read_manifest(data, path):
    manifest = tomllib.loads(data.decode("utf-8-sig"))
    yield from _manifest_dependencies(manifest.get("dependencies", {}), path)
    yield from _manifest_dependencies(manifest.get("dev-dependencies", {}), path, optional=True)


def read_project(data, path):
    match = re.search(rb'LVVersion="(\d{2})(\d)\d+"', data)
    if match:
        yield Component("LabVIEW", b".".join(match.groups()).decode(), "labview", path, ">=")


def read_inventory(data, path):
    """The output of `nipkg list-installed`: one package per line, name then version."""
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    for line in data.decode(encoding, "replace").splitlines():
        match = re.match(r"\s*([a-z0-9][a-z0-9.+-]*)\s+(\d+\.\S+)", line)
        if match:
            yield Component(match.group(1), match.group(2), "ni", path)


def reader_for(path, all_paths):
    """The function that reads this file, or None when it declares no dependencies."""
    name = posixpath.basename(path).lower()
    folder = posixpath.dirname(path)
    if SKIPPED_FOLDERS & set(path.split("/")[:-1]):
        return None
    if name == "lvpm.lock":
        return read_lock
    if name in ("lvpm.toml", "vipm.toml"):
        locked = name == "lvpm.toml" and posixpath.join(folder, "lvpm.lock") in all_paths
        return None if locked else read_manifest
    if name == "nipkg.txt" and posixpath.basename(folder) == "inventory":
        return read_inventory
    return {".vipc": read_vipc, ".vipb": read_vipb, ".lvproj": read_project}.get(posixpath.splitext(name)[1])


def collect(files):
    """Returns (components, problems). A file that cannot be read is a problem, not a failure."""
    paths = files.paths()
    known = set(paths)
    components, problems, seen = [], [], set()

    def add(items):
        for item in items:
            identity = (*item.key, item.version, item.constraint, item.source)
            if identity not in seen:
                seen.add(identity)
                components.append(item)

    for path in paths:
        if path.lower().endswith((".vip", ".ogp", ".lvpkg")):
            add(read_package_file(path))
            continue
        reader = reader_for(path, known)
        if reader is None:
            continue
        try:
            add(list(reader(files.read(path), path)))
        except (ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile,
                ElementTree.ParseError) as error:
            problems.append(f"{path} could not be read: {error}")
    for path, commit in files.submodules().items():
        add([Component(path, commit, "git", ".gitmodules")])
    return components, problems


def packages(components):
    return [item for item in components if item.kind == "vip"]


def labview_versions(components):
    """The LabVIEW versions the repository is saved in, newest first."""
    found = {item.version for item in components if item.kind == "labview"}
    return sorted(found, key=lambda text: [int(part) for part in re.findall(r"\d+", text)], reverse=True)


def dump(components):
    return json.dumps([vars(item) for item in components], indent=2)
