"""The text of issues and reports, as Markdown."""
import re

MARKER = "<!-- lvdeps findings:"
SCORES = ((9.0, "critical"), (7.0, "high"), (4.0, "medium"), (0.1, "low"))


def code(text):
    """Text from a repository, shown literally: no Markdown, mentions or table breaks."""
    return "`" + re.sub(r"[`|\r\n<>]", " ", str(text)).strip() + "`"


def marker(ids):
    return f"{MARKER} {' '.join(sorted(set(ids)))} -->"


def marked_ids(body):
    """The finding ids that an earlier run wrote into the text."""
    match = re.search(re.escape(MARKER) + r"([^>]*)-->", body or "")
    return set(match.group(1).split()) if match else None


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def finding_ids(findings):
    return {f"{item.id}/{re.sub(r'[^a-z0-9_.-]', '_', item.package.lower())}" for item in findings}


def _advice(item):
    if item.fixed:
        return f"Raise the minimum to {item.fixed}" if item.allowed else f"Update to {item.fixed} or later"
    return "No fixed version is known"


def package_table(findings):
    return table(("Package", "Version", "Problem", "Severity", "What to do", "Found in"), [(
        code(item.package),
        ("minimum " if item.allowed else "") + code(item.version),
        f"[{item.id}]({item.url}): {item.summary}" if item.url else f"{item.id}: {item.summary}",
        item.severity.lower(), _advice(item), ", ".join(code(source) for source in sorted(set(item.sources))),
    ) for item in findings])


def repository_issue(findings):
    """Title and body of the issue in the affected repository."""
    names = sorted({item.package for item in findings}, key=str.lower)
    title = f"Vulnerable package: {names[0]}" if len(names) == 1 else f"{len(names)} vulnerable packages"
    body = "\n\n".join((
        "The weekly dependency check found known problems in packages this repository uses.",
        package_table(findings),
        "This issue is updated by the check and closes by itself when the problems are gone.",
        marker(finding_ids(findings)),
    ))
    return title, body


def _score_text(records):
    top = max((record["score"] or 0 for record in records), default=0)
    name = next((name for limit, name in SCORES if top >= limit), None)
    return f"{top} ({name})" if name else "not scored"


def _record_links(records, limit=5):
    newest = sorted(records, key=lambda record: (record["published"], record["id"]), reverse=True)
    links = [f"[{record['id']}]({record['url']})" for record in newest[:limit]]
    return ", ".join(links) + (f" and {len(newest) - limit} more" if len(newest) > limit else "")


def _newest_fix(fixes):
    """The fix that covers every record, since a later patch includes the earlier ones."""
    from . import versions
    return max(fixes, key=lambda text: (versions.key(text.removeprefix("newer than ")), text.startswith("newer")))


def ni_table(groups):
    rows = []
    for (name, version), group in sorted(groups.items()):
        product = f"{name} {version}".strip()
        if group["unfixed"] and not version:
            rows.append((product, str(len(group["unfixed"])), _score_text(group["unfixed"]),
                         "NI has no fix for this release", _record_links(group["unfixed"])))
        elif group["unfixed"]:
            rows.append((product, str(len(group["unfixed"])), _score_text(group["unfixed"]),
                         "Installed version is affected, see NI's page for the update", _record_links(group["unfixed"])))
        fixed = [record for records in group["fixed"].values() for record in records]
        if fixed:
            rows.append((product, str(len(fixed)), _score_text(fixed),
                         f"Fixed in {_newest_fix(group['fixed'])}, check the installed patch".replace("in newer", "in versions newer"),
                         _record_links(fixed)))
        if group["check"]:
            rows.append((product, str(len(group["check"])), _score_text(group["check"]),
                         "Compare the version by hand", _record_links(group["check"])))
    return table(("Software", "CVEs", "Highest score", "What to do", "Newest"), rows)


def ni_ids(groups):
    return {record["id"] for group in groups.values()
            for records in (group["unfixed"], group["check"], *group["fixed"].values()) for record in records}


def overview(results, groups, failures, catalog_used):
    """The full report over all repositories, for the private repository only."""
    parts = []
    affected = [result for result in results if result.findings]
    parts.append(f"Repositories checked: {len(results)}. With a vulnerable package: {len(affected)}.")
    if failures:
        parts.append("## Could not be checked\n\n" + "\n".join(f"- {code(name)}: {text}" for name, text in failures))
    if affected:
        parts.append("## Vulnerable packages")
        parts += [f"### {code(result.name)}\n\n{package_table(result.findings)}" for result in affected]
    if groups:
        parts.append("## LabVIEW and NI software\n\n" + ni_table(groups))
        users = {}
        for result in results:
            for name, version in result.ni_groups:
                users.setdefault(f"{name} {version}".strip(), []).append(code(result.name))
        parts.append("\n".join(f"- {name}: {', '.join(sorted(names))}" for name, names in sorted(users.items())))
    conflicts = [(result.name, text) for result in results for text in result.conflicts]
    if conflicts:
        parts.append("## Conflicts\n\n" + "\n".join(f"- {code(name)}: {code(text)}" for name, text in conflicts))
    updates = [(code(result.name), code(name), code(current), code(newest))
               for result in results for name, current, newest in result.updates]
    if updates:
        parts.append("## Newer versions\n\n" + table(("Repository", "Package", "Used", "Newest"), updates))
    unlisted = [(result.name, name) for result in results for name in result.unlisted]
    if unlisted:
        parts.append("## Not in any package source\n\nUpdates for these cannot be checked.\n\n"
                     + "\n".join(f"- {code(name)}: {code(package)}" for name, package in unlisted))
    if not catalog_used:
        parts.append("Newer versions and conflicts were not checked, because no package list was given.")
    problems = [(result.name, text) for result in results for text in result.problems]
    if problems:
        parts.append("## Files that could not be read\n\n" + "\n".join(f"- {code(name)}: {code(text)}" for name, text in problems))
    silent = [code(result.name) for result in results if result.projects_only]
    if silent:
        parts.append("## No package list\n\nThese have a LabVIEW project but no `lvpm.lock`, `.vipc` or `.vipb` that "
                     "names a package, so packages they use are not checked: " + ", ".join(silent))
    return "\n\n".join(parts) + "\n"
