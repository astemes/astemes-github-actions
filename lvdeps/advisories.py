"""Known problems: OSV files for VI packages, and the CVE records that NI publishes for its software."""
import json
import re
from pathlib import Path

from . import versions

ECOSYSTEM = "VIPM"
BUILT_IN = Path(__file__).parent / "advisories"
NI_RECORDS = Path(__file__).parent / "ni-cves.json"


def load(folders):
    """The OSV advisories in the folders, without withdrawn ones."""
    found = []
    for folder in folders:
        for path in sorted(Path(folder).glob("*.json")):
            advisory = json.loads(path.read_text("utf-8"))
            if not advisory.get("id") or not advisory.get("affected"):
                raise ValueError(f"{path}: an advisory needs an id and affected packages")
            if not advisory.get("withdrawn"):
                found.append(advisory)
    return found


def _range_hit(events, version):
    """Applies OSV events. Returns (affected, first fixed version or None)."""
    affected, fixed = False, None
    point = versions.key(version)
    starts = [event["introduced"] for event in events if "introduced" in event]
    ends = sorted(((versions.key(bound), kind, bound) for event in events
                   for kind, bound in event.items() if kind in ("fixed", "last_affected")))
    for start in starts:
        low = versions.key(start)
        if start != "0" and point < low:
            continue
        end = next((item for item in ends if item[0] > low or (item[1] == "last_affected" and item[0] == low)), None)
        if end is None or point < end[0] or (end[1] == "last_affected" and point == end[0]):
            affected = True
            fixed = end[2] if end and end[1] == "fixed" else None
    return affected, fixed


def match_package(advisory, name, version):
    """Returns (affected, fixed version or None) for a VI package version."""
    for entry in advisory["affected"]:
        package = entry.get("package", {})
        if package.get("ecosystem") != ECOSYSTEM or package.get("name", "").lower() != name.lower():
            continue
        if version in entry.get("versions", []):
            return True, None
        for item in entry.get("ranges", []):
            hit, fixed = _range_hit(item["events"], version)
            if hit:
                return True, fixed
    return False, None


def severity(advisory):
    return advisory.get("database_specific", {}).get("severity", "UNKNOWN")


# NI software

def read_cve_stream(stream, assigner="NI"):
    """Picks one organization's records out of all CVE records, concatenated as JSON on a stream."""
    marker = b'"dataType"'
    wanted = re.compile(rb'"assignerShortName":\s*"' + re.escape(assigner.encode()) + b'"')
    decoder = json.JSONDecoder()
    rest, count = b"", 0

    def convert(chunk):
        if wanted.search(chunk):
            record, _ = decoder.raw_decode((b'{"dataType"' + chunk).decode("utf-8"))
            return compact(record)
        return None

    found = []
    while True:
        block = stream.read(1 << 22)
        pieces = (rest + block).split(marker)
        rest = pieces.pop() if block else b""
        # The first piece of the stream is the text before the first record.
        for piece in pieces[1:] if count == 0 else pieces:
            found.append(convert(piece))
        count += len(pieces)
        if not block:
            break
    records = sorted((record for record in found if record), key=lambda record: record["id"])
    return records, max(count - 1, 0)


def compact(record):
    """The parts of a CVE record that the check uses, or None for a rejected record."""
    if record["cveMetadata"]["state"] != "PUBLISHED":
        return None
    body = record["containers"]["cna"]
    scores = [value.get("baseScore") for metric in body.get("metrics", [])
              for name, value in metric.items() if name.startswith("cvssV3") and isinstance(value, dict)]
    return {
        "id": record["cveMetadata"]["cveId"],
        "title": body.get("title", ""),
        "published": record["cveMetadata"].get("datePublished", "")[:10],
        "score": max((score for score in scores if score), default=None),
        "url": next((item["url"] for item in body.get("references", [])), ""),
        "affected": [{
            "product": item.get("product", ""),
            "ranges": [{name: entry[name] for name in ("version", "lessThan", "lessThanOrEqual") if name in entry}
                       for entry in item.get("versions", []) if entry.get("status") == "affected"],
        } for item in body.get("affected", [])],
    }


def load_ni(path=NI_RECORDS):
    return json.loads(Path(path).read_text("utf-8"))


def product_slug(product):
    """NI-DAQmx -> ni-daqmx, InstrumentStudio -> ni-instrumentstudio"""
    slug = re.sub(r"[^a-z0-9]+", "-", product.lower()).strip("-")
    return slug if slug.startswith("ni-") else f"ni-{slug}"


def package_slug(name):
    """ni-labview-2020-core-x86-en -> ni-labview"""
    name = re.sub(r"-(x86|x64|en|core|bin)(?=-|$)", "", name)
    return re.sub(r"-20\d\d(?=-|$)", "", name)


def _inside(version, bounds):
    """Is an installed version inside an affected range? None when the range cannot be read."""
    start, point = versions.parse(bounds.get("version", "0")), versions.key(version)
    if start is None or versions.parse(version) is None:
        return None
    if point < versions.key(bounds.get("version", "0")):
        return False
    if "lessThan" in bounds:
        return None if versions.parse(bounds["lessThan"]) is None else point < versions.key(bounds["lessThan"])
    if "lessThanOrEqual" in bounds:
        bound = bounds["lessThanOrEqual"].removesuffix(".*")
        return None if versions.parse(bound) is None else versions.at_most(version, bound)
    return versions.at_most(version, bounds.get("version", "0"))


def match_installed(record, name, version):
    """An installed NI package against one record: True, False, or None when a person has to look."""
    results = [_inside(version, bounds) for item in record["affected"]
               if product_slug(item["product"]) == package_slug(name) for bounds in item["ranges"]]
    if True in results:
        return True
    return None if None in results else False


def match_labview_release(record, major):
    """
    A LabVIEW release, such as 20 for LabVIEW 2020, whose patch level is unknown.
    Returns "unfixed" (every patch level is affected), the text of the fix, or None (not affected).
    """
    verdict = None
    for item in record["affected"]:
        if item["product"].lower() != "labview":
            continue
        for bounds in item["ranges"]:
            start = versions.parse(bounds.get("version", "0")) or (0,)
            text = bounds.get("lessThan") or bounds.get("lessThanOrEqual", "").removesuffix(".*")
            end = versions.parse(text)
            if end is None or start >= (major + 1,) or end < (major,):
                continue
            if "lessThan" in bounds and versions.key(text) <= (major,):
                continue
            if end >= (major + 1,):
                return "unfixed"
            verdict = text if "lessThan" in bounds else f"newer than {text}"
    return verdict
