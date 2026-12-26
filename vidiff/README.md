# vidiff

Shows what changed in the VIs of a pull request or push, in one HTML file that opens without LabVIEW.

- The list at the top says in one line per VI what was added, deleted or changed.
- Each changed VI has one picture before and one after, with the changes numbered in them.
- Moved objects, colours, descriptions and other changes of appearance are folded away under "Appearance and layout".
- New and deleted VIs show their description and block diagram.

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

Needs Docker, Git and Python 3.12 on Linux.

```bash
python3 -m pip install --requirement vidiff/requirements.txt
python3 vidiff/vidiff.py --repository ../my-project --base main --head my-branch --output changes.html
```

## Good to know

- The container has LabVIEW but no drivers or VI packages. VIs from those show as a question mark in a diagram.
- A VI saved in a newer LabVIEW than the container cannot be opened. The report lists it with the reason.
- LabVIEW reports that the wiring changed, but not which wires.
- Merging a pull request on GitHub makes no second report, unless `main` had moved on in the meantime.
- The run fails only if no VI at all could be compared.
- The container has no network, because the VIs can come from an outside pull request.

## Tests

```bash
python3 -m pip install mkdocs==1.6.1 --requirement vidiff/requirements.txt
python3 -m unittest discover --start-directory vidiff/tests
```
