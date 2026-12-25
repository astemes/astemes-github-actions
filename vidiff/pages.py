"""Publishes a report on the GitHub Pages branch, below ci/ and next to the documentation.

Only touches ci/. The documentation keeps the rest of the branch, and buildDocs keeps ci/ when the
documentation is deployed (mkdocs_builder/keep_ci_reports.py).
"""
import argparse
import datetime
import html
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

KEEP_DAYS = 90
INDEX = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VI changes</title><style>:root{{color-scheme:light dark}}
body{{font:15px/1.5 system-ui,sans-serif;max-width:800px;margin:32px auto;padding:0 20px}}
li{{margin:10px 0}}small{{display:block;opacity:.7}}</style></head><body>
<h1>VI changes</h1><p>One report per commit, kept for {days} days.</p><ul>
{items}
</ul></body></html>
"""


def git(*args, cwd, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def update(site, report, commit, title, now):
    """Adds the report to a checkout of the branch, removes old ones and rewrites the list."""
    folder = site / "ci" / "diff"
    target = folder / commit
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(report, target / "index.html")
    (target / "info.json").write_text(json.dumps({"title": title, "date": now.isoformat(timespec="seconds")}))
    listed = []
    for path in folder.glob("*/info.json"):
        info = json.loads(path.read_text(encoding="utf-8"))
        if now - datetime.datetime.fromisoformat(info["date"]) > datetime.timedelta(days=KEEP_DAYS):
            shutil.rmtree(path.parent)
        else:
            listed.append((info["date"], path.parent.name, info["title"]))
    items = "\n".join(f'<li><a href="diff/{name}/">{html.escape(title or name)}</a>'
                      f"<small>{name[:9]}, {date[:10]}</small></li>" for date, name, title in sorted(listed, reverse=True))
    (site / "ci" / "index.html").write_text(INDEX.format(days=KEEP_DAYS, items=items), encoding="utf-8")


def site_address(site, repository):
    if (site / "CNAME").is_file():
        return f"https://{(site / 'CNAME').read_text().strip()}/"
    owner, name = repository.lower().split("/")
    return f"https://{owner}.github.io/" + ("" if name == f"{owner}.github.io" else f"{name}/")


def publish(remote, branch, repository, report, commit, title, attempts=5, pause=3):
    """Returns the address of the published report, or None if there is no Pages branch."""
    with tempfile.TemporaryDirectory() as folder:
        site = pathlib.Path(folder)
        git("init", "--quiet", cwd=site)
        git("config", "user.name", "github-actions[bot]", cwd=site)
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com", cwd=site)
        if not git("ls-remote", "--heads", remote, branch, cwd=site).stdout.strip():
            return None
        for attempt in range(attempts):
            # Start from the branch as it is now: another job may have published in the meantime.
            git("fetch", "--quiet", "--depth", "1", remote, f"refs/heads/{branch}", cwd=site)
            git("checkout", "--quiet", "--force", "--detach", "FETCH_HEAD", cwd=site)
            git("clean", "-fdxq", cwd=site)
            update(site, report, commit, title, datetime.datetime.now(datetime.timezone.utc))
            git("add", "--all", "--force", "ci", cwd=site)
            git("commit", "--quiet", "--message", f"VI changes of {commit[:9]}", cwd=site)
            pushed = git("push", "--quiet", remote, f"HEAD:refs/heads/{branch}", cwd=site, check=False)
            if pushed.returncode == 0:
                return f"{site_address(site, repository)}ci/diff/{commit}/"
            time.sleep(pause * (attempt + 1))
        raise RuntimeError(f"Could not push to {branch}: {pushed.stderr.strip()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=pathlib.Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--title", default="")
    parser.add_argument("--branch", default="gh-pages")
    args = parser.parse_args()
    repository = os.environ["GITHUB_REPOSITORY"]
    # Through the environment, so that the token is in no command line or error message.
    os.environ.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper",
                       "GIT_CONFIG_VALUE_0": '!f() { echo username=x-access-token; echo "password=$GITHUB_TOKEN"; }; f'})
    address = publish(f"{os.environ['GITHUB_SERVER_URL']}/{repository}", args.branch, repository,
                      args.report.resolve(), args.commit, args.title)
    if address:
        print(f"Published {address}")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
            file.write(f"address={address}\n")
    else:
        print(f"There is no {args.branch} branch, so the report is only stored with the run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
