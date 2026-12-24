# lvdeps

Lists the LabVIEW dependencies of a repository and checks them for known vulnerabilities, conflicts and newer versions.
It needs Python 3.11 or later and nothing else, and it never runs code from the repositories it reads.

```sh
python -m lvdeps check path/to/repo                  # report for one checkout, exit code 2 if a package is vulnerable
python -m lvdeps sbom path/to/repo -o bom.cdx.json   # bill of materials (CycloneDX 1.5)
```

Run it from the root of this repository, or set `PYTHONPATH` to it.

## What it reads

| File | What it gives |
|---|---|
| `lvpm.lock` | Exact packages, with checksums. `lvpm.toml` beside it is then ignored |
| `lvpm.toml`, `vipm.toml` | Packages without a lock file |
| `.vipc` | The listed packages and what they require |
| `.vipb` | The packages, with minimum versions, that a built VI package asks for |
| `.vip`, `.ogp`, `.lvpkg` | Package files committed to the repository, by file name |
| `.lvproj` | The LabVIEW version |
| `inventory/nipkg.txt` | NI software on a machine: the saved output of `nipkg list-installed` |
| Submodules | Only listed in the bill of materials |

Python, .NET and GitHub Actions dependencies are left to Dependabot.

## Weekly check

One private repository checks all others, which need no change:

1. Create the private repository `astemes-dependency-watch` and copy the contents of [`watch-repo`](watch-repo) into it.
2. Create a GitHub App in the organization with the repository permissions **Contents: read** and **Issues: read and write**, and install it on all repositories. Use an App of its own, because its key can read all code.
3. Save the App's id and private key as the repository secrets `LVDEPS_APP_ID` and `LVDEPS_APP_PRIVATE_KEY`.
4. Run the workflow once and read the report in the run's summary.
5. Set the repository variable `LVDEPS_OPEN_ISSUES` to `true`.

From then on a vulnerable package opens one issue in the repository that uses it. The issue is updated in place and closes when the problem is gone.
The private repository gets an overview issue that also covers LabVIEW and NI software, conflicts and newer versions.
The run fails if a repository cannot be read.

## Where known problems come from

- **NI software:** the public CVE records that NI publishes. The weekly check reads the current ones; [`ni-cves.json`](ni-cves.json) is the copy used otherwise. Refresh it with `lvdeps/fetch-ni-cves.sh lvdeps/ni-cves.json`.
- **VI packages:** the files in [`advisories`](advisories). No public database covers VI packages, so a package without an advisory is not known to be safe.

A project file only tells the LabVIEW release, not the patch, so for a release with a fix the report asks to check the installed patch.

### Add an advisory

Add a JSON file in the [OSV format](https://ossf.github.io/osv-schema/), like the ones there, with ecosystem `VIPM` and `database_specific.severity` set to `LOW`, `MEDIUM`, `HIGH` or `CRITICAL`.
Put it in `advisories` in the private repository instead if it should not be public.

## Bill of materials for a build

`writeSbom` does this in a workflow, and adds the NI packages installed on the runner:

```yaml
- uses: astemes/astemes-github-actions/writeSbom@main
  with:
    version: ${{ steps.get_version.outputs.version }}
```

## Tests

```sh
python -m unittest discover -s lvdeps/tests -t .
```
