# vidiff

Shows what changed in the VIs of a pull request or push, in one HTML file that opens without LabVIEW.
Changed VIs show each change with a picture of before and after. New and deleted VIs are printed.

LabVIEW runs in NI's Linux container on a GitHub-hosted machine, so no runner of our own is needed.

## Add it to a repository

Save this as `.github/workflows/vidiff.yml`. Existing workflows stay as they are.

```yaml
name: VI diff
on:
  pull_request:
  push:
    branches: [main]
jobs:
  vidiff:
    permissions:
      contents: write        # to publish on GitHub Pages; "read" is enough for a private repository
      pull-requests: write   # to link the report from the pull request
    uses: astemes/astemes-github-actions/.github/workflows/vidiff.yml@main
```

| Input | Default | Use |
|---|---|---|
| `path` | everything | Only compare files in this folder |
| `image` | `nationalinstruments/labview:2026q3-linux` | Another LabVIEW container, for example with drivers. LabVIEW 2026 Q1 or later |
| `retention-days` | 30 | Days to keep the report with the run |
| `pages` | `auto` | `false` never publishes on GitHub Pages |

## Where the report goes

- **Every repository:** stored with the run as a single HTML file, and linked from the pull request.
  Nothing is committed. Only people with access to the repository can open the link, but the file can be sent to anyone.
- **Public repositories with a `gh-pages` branch:** also published at `ci/diff/<commit>/` on the site, for 90 days.
  Documentation deployed with `buildDocs` and `mkdocs gh-deploy --force` keeps that folder.
  Another way of deploying the documentation must keep it too.
- **Pull requests from a fork:** only stored with the run, because GitHub gives them a read-only token.

## Run it by hand

Needs Docker, Git and Python 3.9 on Linux.

```bash
python3 vidiff/vidiff.py --repository ../my-project --base main --head my-branch --output changes.html
```

## Good to know

- The container has LabVIEW but no drivers or VI packages. VIs from those show as a question mark in a diagram.
- A VI saved in a newer LabVIEW than the container cannot be opened. The report lists it with the reason.
- The run fails only if no VI at all could be compared.
- The container has no network, because the VIs can come from an outside pull request.

## Tests

```bash
python3 -m pip install mkdocs==1.6.1
python3 -m unittest discover --start-directory vidiff/tests
```
