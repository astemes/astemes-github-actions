"""MkDocs hook that keeps the CI reports when the documentation is deployed.

"mkdocs gh-deploy --force" replaces everything on the gh-pages branch with the new site. This copies
the ci/ folder of the branch into the site first. A problem here is a warning, never a failed release.
"""
import io
import logging
import pathlib
import subprocess
import tarfile

log = logging.getLogger("mkdocs.hooks.keep_ci_reports")
deploying = False


def on_startup(*, command, dirty):
    global deploying
    deploying = command == "gh-deploy"


def on_post_build(config, **_):
    if not deploying:
        return
    folder = pathlib.Path(config["config_file_path"]).parent

    def git(*args):
        return subprocess.run(["git", *args], cwd=folder, capture_output=True, timeout=300)

    try:
        remote, branch = config["remote_name"], config["remote_branch"]
        fetched = git("fetch", "--quiet", "--depth", "1", remote, f"refs/heads/{branch}")
        if fetched.returncode:
            if git("ls-remote", "--exit-code", "--heads", remote, branch).returncode == 2:
                return  # the first deployment
            raise RuntimeError(fetched.stderr.decode(errors="replace").strip())
        if not git("ls-tree", "FETCH_HEAD", "ci").stdout.strip():
            return
        archive = git("archive", "--format=tar", "FETCH_HEAD", "ci")
        if archive.returncode:
            raise RuntimeError(archive.stderr.decode(errors="replace").strip())
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(config["site_dir"])
        log.info("Kept the CI reports")
    except Exception as problem:
        log.warning("The CI reports will be missing from the site: %s", problem)
