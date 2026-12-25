"""Writes a CycloneDX 1.5 bill of materials. The same input gives the same text."""
import json
from urllib.parse import quote

SCOPES = {True: "optional", False: "required"}


def _purl(item):
    kind = {"vip": "vipm", "ni": "nipkg", "labview": "ni", "git": "git"}[item.kind]
    name = quote(item.name.lower().replace("/", "-"), safe="")
    return f"pkg:generic/{kind}/{name}" + (f"@{quote(item.version, safe='')}" if item.version else "")


def cyclonedx(subject, version, components):
    merged = {}
    for item in components:
        reference = _purl(item) + ("" if item.constraint == "=" else f"?constraint={quote(item.constraint, safe='')}")
        entry = merged.setdefault(reference, {"item": item, "sources": set(), "optional": True})
        entry["sources"].add(item.source)
        entry["optional"] &= item.optional
        if item.sha256:
            entry["sha256"] = item.sha256
    names = {}
    for reference, entry in merged.items():
        if entry["item"].kind == "vip" and entry["item"].constraint == "=":
            names.setdefault(entry["item"].name.lower(), reference)

    rows, links = [], []
    for reference in sorted(merged):
        entry = merged[reference]
        item = entry["item"]
        row = {
            "type": "application" if item.kind == "labview" else "library",
            "bom-ref": reference,
            "name": item.name,
            "scope": SCOPES[entry["optional"]],
            "purl": _purl(item),
            "properties": [{"name": "lvdeps:source", "value": source} for source in sorted(entry["sources"])],
        }
        if item.version:
            row["version"] = item.version
        if item.constraint != "=":
            row["properties"].append({"name": "lvdeps:constraint", "value": item.constraint})
        if "sha256" in entry:
            row["hashes"] = [{"alg": "SHA-256", "content": entry["sha256"]}]
        rows.append(row)
        needs = sorted({names[name.lower()] for name in item.requires if name.lower() in names})
        links.append({"ref": reference, "dependsOn": needs})
    document = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {"type": "application", "bom-ref": "subject", "name": subject, "version": version}},
        "components": rows,
        "dependencies": [{"ref": "subject", "dependsOn": sorted(merged)}, *links],
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
