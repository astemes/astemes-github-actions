#!/bin/sh
# Downloads the pinned lvpm release for Linux into the folder given as argument.
set -eu
version=0.5.0
sha256=caee383e72fdbdd5a90d6efcad8e4ef0993fa89e2f87e83f8fc654eed3d0493f
name=lvpm-x86_64-unknown-linux-gnu
archive=$(mktemp)
curl -sSfL --retry 3 -o "$archive" \
  "https://github.com/labview-package-manager/lvpm/releases/download/v$version/$name.tar.gz"
echo "$sha256  $archive" | sha256sum -c -
mkdir -p "$1"
tar -xzf "$archive" -C "$1" --strip-components=1
rm "$archive"
