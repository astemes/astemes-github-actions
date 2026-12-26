"""Compares the VIs of two commits with LabVIEW and writes one self-contained HTML report.

LabVIEW runs in NI's Linux container, so this needs Docker and Git but no installed LabVIEW.
Runs in GitHub Actions through action.yml, and by hand from a repository:

  python3 vidiff.py --base main --head my-branch --output changes.html
"""
import argparse
import json
import os
import pathlib
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import report

DEFAULT_IMAGE = "nationalinstruments/labview:2026q3-linux"
VI_TYPES = {".vi", ".vim", ".vit", ".ctl", ".ctt"}

# NI's operation that prints a VI to HTML. It has no licence file, so it is fetched, not copied here.
PRINT_REPOSITORY = "https://github.com/ni/labview-for-containers"
PRINT_COMMIT = "2afb30b23bdb144368ee36d5f5ca33c06f800a98"
PRINT_FOLDER = "examples/cicd-examples/helper-scripts/vidiff/PrintToSingleFileHtml"

WORK = "/vidiff"  # where the work folder is seen inside the container


def git(*args, cwd, check=True):
    result = subprocess.run(["git", *args], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        raise RuntimeError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode("utf-8", "surrogateescape") if result.returncode == 0 else ""


def warn(message):
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "Warning: "
    print(prefix + message.replace("\n", " "), flush=True)


# ---- Which commits ------------------------------------------------------------------------------

def commit(repo, name):
    return git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}",
               cwd=repo, check=False).strip()


def commits_to_compare(repo, base, head, event):
    """Returns (base, head). Given commits win, then the GitHub event decides."""
    pull = event.get("pull_request")
    head = commit(repo, head or (pull["head"]["sha"] if pull else os.environ.get("GITHUB_SHA") or "HEAD"))
    if not head:
        raise RuntimeError("The commit to show is not in the checkout. Check out with fetch-depth: 0.")
    if base:
        found = commit(repo, base)
        if not found:
            raise RuntimeError(f"The commit to compare with, {base}, is not in the checkout.")
        return found, head
    if pull:
        target = commit(repo, pull["base"]["sha"])
        found = target and git("merge-base", target, head, cwd=repo, check=False).strip()
        if not found:
            raise RuntimeError("The start of the pull request is not in the checkout. "
                               "Check out with fetch-depth: 0.")
        return found, head
    before = event.get("before") or ""
    if before.strip("0") and commit(repo, before):
        return commit(repo, before), head
    # A new branch, or one that was force-pushed: everything since it left the default branch.
    default = (event.get("repository") or {}).get("default_branch")
    start = default and git("merge-base", f"origin/{default}", head, cwd=repo, check=False).strip()
    if start and start != head:
        return start, head
    return commit(repo, f"{head}~1") or git("hash-object", "-t", "tree", "/dev/null", cwd=repo).strip(), head


def repeats_pull_request(repo, base, head):
    """Whether this push only merged a pull request on GitHub, so that its report shows the same."""
    parents = git("rev-list", "--parents", "--max-count=1", head, cwd=repo).split()[1:]
    return (len(parents) == 2 and parents[0] == base
            and git("log", "-1", "--format=%cn %s", head, cwd=repo).startswith("GitHub Merge pull request #")
            and not git("diff", "--raw", parents[1], head, cwd=repo).strip())


def changed_files(repo, base, head, folder=""):
    """Lists the changed files as dicts with status, path and old_path."""
    args = ["diff", "--raw", "-z", "-M", "--abbrev=40", base, head]
    if folder:
        args += ["--", folder]
    fields = git(*args, cwd=repo).split("\0")
    names = {"A": "added", "D": "deleted", "R": "renamed"}
    files = []
    while fields and fields[0]:
        old_mode, new_mode, old_id, new_id, status = fields.pop(0).lstrip(":").split(" ")
        old_path = fields.pop(0)
        path = fields.pop(0) if status[0] in "RC" else old_path
        files.append({"status": names.get(status[0], "modified"), "path": path, "old_path": old_path,
                      "submodule": "160000" in (old_mode, new_mode), "old_id": old_id, "new_id": new_id})
    return files


def add_worktree(repo, revision, folder):
    git("worktree", "add", "--detach", "--force", str(folder), revision, cwd=repo)
    if (folder / ".gitmodules").exists():
        done = subprocess.run(["git", "submodule", "update", "--init", "--recursive", "--depth", "1"],
                              cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if done.returncode:
            warn("Some submodules could not be fetched. VIs from them show as question marks in the report.")


# ---- LabVIEW ------------------------------------------------------------------------------------

class LabVIEW:
    """One container with one LabVIEW, which stays open between the VIs."""

    def __init__(self, image, work, timeout):
        self.image, self.work, self.timeout = image, work, timeout
        self.name = f"vidiff-{uuid.uuid4().hex[:12]}"

    def __enter__(self):
        # No network: the VIs can come from an outside pull request.
        subprocess.run(["docker", "run", "--detach", "--rm", "--init", "--name", self.name, "--network", "none",
                        "--volume", f"{self.work}:{WORK}",
                        "--volume", f"{self.work / 'base'}:{WORK}/base:ro",
                        "--volume", f"{self.work / 'head'}:{WORK}/head:ro",
                        "--env", "LANG=C.UTF-8", "--entrypoint", "sleep", self.image, "infinity"],
                       check=True, stdout=subprocess.DEVNULL)
        return self

    def __exit__(self, *_):
        # The container runs as root. Hand the files over so that the work folder can be deleted.
        if hasattr(os, "getuid"):
            subprocess.run(["docker", "exec", self.name, "chown", "-R", f"{os.getuid()}:{os.getgid()}", f"{WORK}/out"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["docker", "kill", self.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def operation(self, log, result, *args):
        """Runs a LabVIEWCLI operation. Returns None, or a message that says why it failed."""
        problem = ""
        for attempt in range(2):
            if attempt:
                # LabVIEW hung or crashed, so start over with a new one.
                subprocess.run(["docker", "exec", self.name, "pkill", "-KILL", "labview"], stdout=subprocess.DEVNULL)
                time.sleep(1)
            # Written to a file: LabVIEW inherits the output and stays open, so a pipe would never close.
            # -Headless comes last, because LabVIEWCLI skips the argument that follows it.
            script = ('exec timeout -k 5 "$1" LabVIEWCLI "${@:3}" -LogToConsole TRUE -LabVIEWPath '
                      '"$(ls -d /usr/local/natinst/LabVIEW-*/labviewprofull | tail -1)" -Headless >"$2" 2>&1')
            code = subprocess.run(["docker", "exec", self.name, "bash", "-c", script, "bash", str(self.timeout),
                                   self.inside(log), *args]).returncode
            if code == 0 and result.is_file() and result.stat().st_size:
                return None
            text = report.read_text(log) if log.is_file() else ""
            if code in (124, 137):
                problem = f"LabVIEW did not finish within {self.timeout} s"
            else:
                problem = failure_reason(text) or f"LabVIEWCLI stopped with exit code {code}"
                if not re.search(r"Error code\s*:\s*(66|-350000)\b", text):
                    break
        return problem

    def inside(self, path):
        return f"{WORK}/{path.relative_to(self.work).as_posix()}"

    def compare(self, old, new, out):
        target = out / "comparison.xml"
        return self.operation(out / "cli.log", target, "-OperationName", "CreateComparisonReport",
                              "-VI1", self.inside(old), "-VI2", self.inside(new), "-ReportType", "XML",
                              "-ReportPath", self.inside(target), "-c", "-o")

    def print(self, vi, out):
        target = out / "print.html"
        return self.operation(out / "cli.log", target, "-OperationName", "PrintToSingleFileHtml",
                              "-AdditionalOperationDirectory", f"{WORK}/tools", "-VI", self.inside(vi),
                              "-OutputPath", self.inside(target), "-c", "-o")


def failure_reason(log):
    for pattern in (r"Error message\s*:\s*(.+)", r"Operation output:\s*\n\s*(.+)"):
        found = re.search(pattern, log)
        if found:
            return found.group(1).strip()
    return ""


def fetch_print_operation(work):
    source = work / "print-source"
    source.mkdir()
    git("init", "--quiet", cwd=source)
    git("fetch", "--quiet", "--depth", "1", PRINT_REPOSITORY, PRINT_COMMIT, cwd=source)
    git("checkout", "--quiet", "FETCH_HEAD", "--", PRINT_FOLDER, cwd=source)
    shutil.copytree(source / PRINT_FOLDER, work / "tools" / "PrintToSingleFileHtml")


def is_labview_file(path):
    with open(path, "rb") as file:
        return file.read(4) == b"RSRC"


def examine(file, labview, work, index):
    """Fills in file["result"]: changes for a VI on both sides, a print for a new or deleted one."""
    out = work / "out" / str(index)
    out.mkdir()
    old, new = work / "base" / file["old_path"], work / "head" / file["path"]
    sides = {"added": [new], "deleted": [old]}.get(file["status"], [old, new])
    for side in sides:
        if side.is_symlink() or not side.is_file():
            return {"error": "Not a regular file"}
        if not is_labview_file(side):
            return {"error": "Not a LabVIEW file, or stored in Git LFS and not downloaded"}
    if len(sides) == 2:
        problem = labview.compare(old, new, out)
        return {"error": problem} if problem else report.read_comparison(out / "comparison.xml")
    if not (work / "tools").is_dir():
        return {"error": "NI's print tool could not be downloaded"}
    problem = labview.print(sides[0], out)
    return {"error": problem} if problem else report.read_print(out / "print.html")


def examine_all(files, work, image, timeout, workers):
    (work / "out").mkdir()
    if any(file["status"] in ("added", "deleted") for file in files):
        try:
            fetch_print_operation(work)
        except (RuntimeError, OSError) as problem:
            warn(f"NI's print tool could not be downloaded, new and deleted VIs are only listed. {problem}")
    print(f"Fetching {image}", flush=True)
    subprocess.run(["docker", "pull", "--quiet", image], check=True, stdout=subprocess.DEVNULL)

    todo = queue.Queue()
    for item in enumerate(files):
        todo.put(item)

    def work_through():
        with LabVIEW(image, work, timeout) as labview:
            while True:
                try:
                    index, file = todo.get_nowait()
                except queue.Empty:
                    return
                start = time.monotonic()
                try:
                    file["result"] = examine(file, labview, work, index)
                except Exception as problem:  # one odd VI must not cost the rest of the report
                    file["result"] = {"error": f"{type(problem).__name__}: {problem}"}
                outcome = file["result"].get("error") or "ok"
                print(f"{time.monotonic() - start:5.1f} s  {file['status']:8}  {file['path']}  {outcome}"
                      .encode("utf-8", "replace").decode(), flush=True)

    # Starting LabVIEW costs about ten seconds, so a second one only pays off for more than a few VIs.
    count = min(workers, 1 + len(files) // 8)
    with ThreadPoolExecutor(count) as pool:
        for job in [pool.submit(work_through) for _ in range(count)]:
            job.result()


# ---- Main ---------------------------------------------------------------------------------------

def write_outputs(**values):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
            file.writelines(f"{name.replace('_', '-')}={value}\n" for name, value in values.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repository", type=pathlib.Path, default=pathlib.Path("."), help="folder with the checkout")
    parser.add_argument("--base", default="", help="commit to compare with; default from the GitHub event")
    parser.add_argument("--head", default="", help="commit to show; default from the GitHub event, or HEAD")
    parser.add_argument("--path", default="", help="only compare files in this folder")
    parser.add_argument("--output", type=pathlib.Path, help="HTML file to write, or a folder for it")
    parser.add_argument("--summary", type=pathlib.Path, help="also write a short Markdown summary")
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="LabVIEW container (default: %(default)s)")
    parser.add_argument("--timeout", type=int, default=120, help="seconds allowed per VI (default: %(default)s)")
    parser.add_argument("--workers", type=int, default=2, help="most LabVIEW containers at once (default: %(default)s)")
    args = parser.parse_args()

    repo = pathlib.Path(git("rev-parse", "--show-toplevel", cwd=args.repository).strip())
    event = {}
    if os.environ.get("GITHUB_EVENT_PATH") and not (args.base and args.head):
        event = json.loads(pathlib.Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    base, head = commits_to_compare(repo, args.base, args.head, event)
    if "before" in event and not args.base and repeats_pull_request(repo, base, head):
        print("This push merged a pull request without further changes. The report of the pull request shows the same.")
        write_outputs(report="", vi_count=0, head=head)
        return 0
    files = changed_files(repo, base, head, args.path)
    vis = [file for file in files if pathlib.PurePosixPath(file["path"]).suffix.lower() in VI_TYPES]
    print(f"Comparing {base[:9]} with {head[:9]}: {len(vis)} changed VIs, {len(files) - len(vis)} other files", flush=True)
    if not vis:
        write_outputs(report="", vi_count=0, head=head)
        return 0

    # Resolved, because Docker needs an absolute path without links.
    work = pathlib.Path(tempfile.mkdtemp(prefix="vidiff-", dir=os.environ.get("RUNNER_TEMP"))).resolve()
    try:
        add_worktree(repo, base, work / "base") if commit(repo, base) else (work / "base").mkdir()
        add_worktree(repo, head, work / "head")
        examine_all(vis, work, args.image, args.timeout, max(1, args.workers))
        name = os.environ.get("GITHUB_REPOSITORY") or repo.name
        info = {"repository": name, "base": base, "head": head, "image": args.image,
                "title": git("log", "-1", "--format=%s", head, cwd=repo).strip(),
                "text_diff": lambda file: git("diff", "-M", "--unified=1", base, head, "--",
                                              *{file["old_path"], file["path"]}, cwd=repo)}
        output = args.output or pathlib.Path(".")
        if output.suffix.lower() != ".html":
            output = output / f"{name.split('/')[-1]}-changes-{head[:9]}.html"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report.render(files, info), encoding="utf-8", errors="replace")
        if args.summary:
            args.summary.write_text(report.markdown(files, info), encoding="utf-8", errors="replace")
        print(f"Wrote {output} ({output.stat().st_size / 1e6:.1f} MB)")
    finally:
        for side in ("base", "head"):
            git("worktree", "remove", "--force", "--force", str(work / side), cwd=repo, check=False)
        shutil.rmtree(work, ignore_errors=True)
        git("worktree", "prune", cwd=repo, check=False)
    write_outputs(report=output.resolve(), vi_count=len(vis), head=head)

    failed = [file for file in vis if file["result"].get("error")]
    if failed:
        warn(f"{len(failed)} of {len(vis)} VIs could not be compared. The report names them with the reason.")
    return 1 if len(failed) == len(vis) else 0


if __name__ == "__main__":
    sys.exit(main())
