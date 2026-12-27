#!/bin/sh
# Create build/PSP-SaveSync-<tag>-linux.tar.gz from the code of a git tag.
# Usage: packaging/build_linux.sh v0.1.0
set -eu
tag=$1
cd "$(dirname "$0")/.."
name=PSP-SaveSync-$tag-linux
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p build "$work/$name"
git archive "$tag" savesync LICENSE README.md README.tr.md | tar -x -C "$work/$name"
launcher() {
    { echo '#!/usr/bin/env python3'; git show "$tag:packaging/$1"; } > "$work/$name/$2"
    chmod 755 "$work/$name/$2"
}
launcher launch_gui.py PSP-SaveSync
launcher launch_cli.py savesync-cli
tar --sort=name --owner=0 --group=0 --numeric-owner \
    --mtime="@$(git log -1 --format=%ct "$tag")" \
    -C "$work" -cf - "$name" | gzip -n > "build/$name.tar.gz"
echo "build/$name.tar.gz"
