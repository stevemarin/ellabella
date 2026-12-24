#!/usr/bin/env bash
# A release archive (142): what ./eb needs to run a program, and the native
# program built, for x86-64 Linux.
#
#   tools/release.sh [dir]        writes dir/eb-VERSION-linux-x86_64.tar.gz and its .sha256
#                                 (dir: build/release)
#
# The native program is built in a copy of the sources, in a directory of its
# own, so nothing in the archive has this repository's path: a program it runs
# finds the standard library from where eb is (eb's --stdlib). Its dates and
# owners are fixed. tools/install.sh is in it, and installs it.
set -euo pipefail
export LC_ALL=C
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(realpath -m "${1:-$ROOT/build/release}")
[[ $(uname -sm) == "Linux x86_64" ]] || { echo "release.sh: a release is for x86-64 Linux, and is built on it" >&2; exit 1; }
VERSION=$(<"$ROOT/VERSION")
NAME=eb-$VERSION-linux-x86_64
work=$(mktemp -d "${TMPDIR:-/tmp}/eb-release.XXXXXX")
trap 'rm -rf "$work"' EXIT
top=$work/$NAME
mkdir -p "$top"/{lib,runtime,bootstrap,tools,build/native} "$OUT"
cd "$ROOT"
cp eb VERSION prelude.eb base.eb builtins.eb "$top/"
cp lib/*.eb lib/*.ella "$top/lib/"
cp runtime/eb.c runtime/prelude.h "$top/runtime/"
cp -r runtime/contracts "$top/runtime/"
cp -r vendor "$top/"
cp bootstrap/eb-seed.c "$top/bootstrap/"
cp tools/install.sh "$top/"
for f in docs/reference.md docs/guide.md docs/std.md; do install -D -m 644 "$f" "$top/$f"; done
echo 'print("")' >"$work/one.ella"
"$top/eb" "$work/one.ella" >/dev/null # builds the native program
rm -f "$top"/build/native/{.lock,eb-seed-*}
: >"$top/installed" # eb: the library is where eb is, whatever the native program was built with
if grep -rqF -e "$ROOT" -e "$HOME/" "$top"; then
  echo "release.sh: a path of this machine is in the archive:" >&2
  grep -rlF -e "$ROOT" -e "$HOME/" "$top" >&2
  exit 1
fi
chmod -R u=rwX,go=rX "$top"
tar -C "$work" --sort=name --owner=0 --group=0 --numeric-owner --mtime='2026-01-01 00:00:00Z' -cf - "$NAME" | gzip -9n >"$OUT/$NAME.tar.gz"
(cd "$OUT" && sha256sum "$NAME.tar.gz" >"$NAME.tar.gz.sha256")
echo "$OUT/$NAME.tar.gz"
