"""The few GitHub calls the check needs, with the standard library only."""
import base64
import json
import time
import urllib.error
import urllib.request
from urllib.parse import quote

from . import report


class GitHubError(Exception):
    def __init__(self, status, text):
        super().__init__(f"GitHub answered {status}: {text}")
        self.status = status


class GitHub:
    def __init__(self, token, url="https://api.github.com"):
        self.token, self.url = token, url.rstrip("/")

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        for attempt in range(4):
            request = urllib.request.Request(self.url + path, data, method=method, headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "lvdeps",
                "Content-Type": "application/json",
            })
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    return json.loads(response.read() or b"null")
            except urllib.error.HTTPError as error:
                try:
                    text = json.loads(error.read() or b"{}").get("message", "")
                except ValueError:
                    text = ""
                # Only reads are repeated: a repeated POST could open a second issue.
                if method == "GET" and error.code >= 500 and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise GitHubError(error.code, text) from None
            except (urllib.error.URLError, TimeoutError) as error:
                if method == "GET" and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise GitHubError(0, str(error)) from None

    def pages(self, path, field=None):
        separator = "&" if "?" in path else "?"
        page = 1
        while True:
            answer = self.call("GET", f"{path}{separator}per_page=100&page={page}")
            rows = answer[field] if field else answer
            yield from rows
            if len(rows) < 100:
                return
            page += 1

    def repositories(self):
        """The repositories the GitHub App is installed on, without archived ones and forks."""
        for item in self.pages("/installation/repositories", "repositories"):
            if not item["archived"] and not item["fork"]:
                yield item

    def own_issue(self, repository):
        """The open issue that an earlier run made. Only a bot's issue counts, since anyone can copy the marker."""
        for item in self.pages(f"/repos/{repository}/issues?state=open"):
            if item.get("user", {}).get("type") == "Bot" and "pull_request" not in item \
                    and report.marked_ids(item.get("body")) is not None:
                return item
        return None

    def sync_issue(self, repository, title, body, ids, new_text, done_text):
        """Opens, updates or closes the one issue in a repository. Returns what was done, or None."""
        issue = self.own_issue(repository)
        base = f"/repos/{repository}/issues"
        if not ids:
            if issue is None:
                return None
            self.call("POST", f"{base}/{issue['number']}/comments", {"body": done_text})
            self.call("PATCH", f"{base}/{issue['number']}", {"state": "closed", "state_reason": "completed"})
            return f"closed #{issue['number']}"
        if issue is None:
            return f"opened #{self.call('POST', base, {'title': title, 'body': body})['number']}"
        if (issue["title"], issue["body"].replace("\r\n", "\n").strip()) == (title, body.strip()):
            return None
        self.call("PATCH", f"{base}/{issue['number']}", {"title": title, "body": body})
        added = sorted(ids - report.marked_ids(issue["body"]))
        if added:
            # An edit notifies nobody, a comment does.
            self.call("POST", f"{base}/{issue['number']}/comments", {"body": f"{new_text} {', '.join(added)}"})
        return f"updated #{issue['number']}"


class RemoteFiles:
    """The files of a repository's default branch, read over the API so that nothing is cloned."""

    def __init__(self, github, repository, branch):
        self.github, self.base = github, f"/repos/{repository}"
        try:
            tree = github.call("GET", f"{self.base}/git/trees/{quote(branch, safe='')}?recursive=1")
        except GitHubError as error:
            if error.status != 409:  # 409 means that the repository has no commits yet
                raise
            tree = {"tree": []}
        if tree.get("truncated"):
            raise GitHubError(200, "the list of files is too long to read")
        self.blobs = {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "blob"}
        self.commits = {item["path"]: item["sha"] for item in tree["tree"] if item["type"] == "commit"}

    def paths(self):
        return sorted(self.blobs)

    def read(self, path):
        return base64.b64decode(self.github.call("GET", f"{self.base}/git/blobs/{self.blobs[path]}")["content"])

    def submodules(self):
        return self.commits
