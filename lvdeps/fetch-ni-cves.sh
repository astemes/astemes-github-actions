#!/bin/sh
# Writes NI's current CVE records to the file given as argument. Streams all public CVE records
# (about 800 MB, under a minute on a GitHub-hosted runner) and stores only NI's.
set -eu
here=$(dirname "$0")
curl -sSf https://codeload.github.com/CVEProject/cvelistV5/tar.gz/refs/heads/main \
  | tar -xzO --wildcards '*/CVE-*.json' \
  | PYTHONPATH="$here/.." python3 -m lvdeps ni-cves --output "$1"
