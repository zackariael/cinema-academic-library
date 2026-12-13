#!/bin/sh
# Copy the publishable library into the git checkout and build it for the live site.
# usage: tools/sync_repo.sh WORKDIR REPO_DIR SITE_URL
set -e
W="$1"; R="$2"; SITE="$3"
for d in books covers catalog plugins static inventory src tools test; do
  mkdir -p "$R/$d"; cp -a "$W/$d/." "$R/$d/"
done
cp -a "$W/README.md" "$W/HANDOFF.md" "$W/config.json" "$W/.gitignore" "$R/"
rm -rf "$R/tools/__pycache__"
# remove books that were deleted from the working copy
for b in "$R"/books/*; do [ -d "$W/books/$(basename "$b")" ] || rm -rf "$b"; done
cd "$R" && node tools/build.js --site "$SITE"
