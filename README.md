# Astemes GitHub Actions

Shared build, test and release tools for LabVIEW repositories.

- One folder per action, such as `runLUnit` and `buildVIPackage`.
- [`lvci`](lvci/README.md), the command-line tool behind the LabVIEW actions. It also runs by hand on a developer PC.
- Reusable workflows for new repositories, below.

## New repositories

Add this file as `.github/workflows/labview.yml` and change the inputs:

```yaml
name: LabVIEW
on: push
permissions:
  contents: read
jobs:
  test:
    if: github.ref_type == 'branch'
    permissions: { contents: read, checks: write, statuses: write }
    uses: astemes/astemes-github-actions/.github/workflows/labview-test.yml@v1
    with:
      runner: lv2020
  release:
    if: startsWith(github.ref, 'refs/tags/v')
    permissions: { contents: write, checks: write, statuses: write }
    uses: astemes/astemes-github-actions/.github/workflows/labview-release.yml@v1
    with:
      runner: lv2020
      project: source\My Project.lvproj
      build-spec: Package
      artifact-type: nipkg
```

The tests are expected in the folder `tests`. Set `tests` to use another folder or a project.
For a VI package, set `vipb` and `labview-version: "20.0"`. The quotes matter.

A branch push runs the tests. A tag such as `v1.2.3` tests, builds and releases that version in one job.
Failed tests are shown on the release but do not stop it. A failed build does.

## Versions

Repositories created before the reusable workflows call the actions at `@main`, so `main` must always work for them.
The workflow [Compatibility](.github/workflows/compatibility.yml) checks this on every push.
`v1` marks the latest commit on `main` that passed it. The workflow [Move v1](.github/workflows/move-v1.yml) moves the tag, and can also move it back.
