#!/bin/sh
# Install eb from a release (142), for x86-64 Linux.
#
#   sh install.sh [--prefix=DIR] [archive.tar.gz]
#   sh install.sh [--prefix=DIR] --uninstall
#
# With no archive, what it installs is the release this file is in, unpacked.
# An archive is checked against archive.tar.gz.sha256 beside it. It goes to
# DIR/lib/eb, in place of what was installed there, and the command is
# DIR/bin/eb. DIR is ~/.local unless it is given: nothing here needs root.
set -eu
prefix=${HOME:-}/.local
archive=
remove=0
for a in "$@"; do
  case $a in
    --prefix=*) prefix=${a#--prefix=} ;;
    --uninstall) remove=1 ;;
    -*) sed -n '2,11s/^# \{0,1\}//p' "$0"; exit 2 ;;
    *) archive=$a ;;
  esac
done
fail() { echo "install.sh: $*" >&2; exit 1; }
case $prefix in /*) ;; *) prefix=$PWD/$prefix ;; esac
lib=$prefix/lib/eb
bin=$prefix/bin/eb
if [ -e "$lib" ] && [ ! -e "$lib/installed" ]; then fail "$lib isn't an eb this installed: move it away first"; fi
if [ -e "$bin" ] || [ -L "$bin" ]; then
  [ "$(readlink "$bin")" = ../lib/eb/eb ] || fail "$bin is something else: move it away first"
fi
if [ "$remove" = 1 ]; then
  rm -rf "$lib"
  rm -f "$bin"
  echo "removed $lib and $bin"
  exit
fi
[ "$(uname -sm)" = "Linux x86_64" ] || fail "releases are for x86-64 Linux, and this is $(uname -sm)"
for t in bash sha1sum flock realpath readlink tar; do
  command -v "$t" >/dev/null || fail "eb needs $t"
done
mkdir -p "$prefix/lib" "$prefix/bin"
new=$(mktemp -d "$prefix/lib/eb.XXXXXX")
trap 'rm -rf "$new"' EXIT
if [ -n "$archive" ]; then
  if [ -e "$archive.sha256" ]; then
    want=$(cut -d' ' -f1 "$archive.sha256")
    [ "$(sha256sum <"$archive" | cut -d' ' -f1)" = "$want" ] || fail "$archive isn't what $archive.sha256 says"
  else
    echo "install.sh: no $archive.sha256 to check it against" >&2
  fi
  tar -xzf "$archive" -C "$new" --strip-components=1
else
  here=$(cd "$(dirname "$0")" && pwd)
  [ -e "$here/installed" ] || fail "no release here: name its archive"
  cp -R "$here/." "$new/"
fi
[ -e "$new/installed" ] && [ -x "$new/eb" ] || fail "that isn't a release of eb"
chmod 755 "$new"
# it runs here, or a cc builds it from its C (a C library older than the release's)
printf 'print("works")\n' >"$new/try.ella"
if ! got=$("$new/eb" "$new/try.ella" 2>&1) || [ "$got" != works ]; then
  command -v cc >/dev/null || fail "the native program doesn't run here, and there is no cc to build it with: $got"
  echo "the native program doesn't run here: building it (a few minutes)"
  rm -f "$new"/build/native/eb*
  "$new/eb" "$new/try.ella" >/dev/null || fail "it didn't build"
fi
rm -f "$new/try.ella"
rm -rf "$lib"
mv "$new" "$lib"
trap - EXIT
ln -sfn ../lib/eb/eb "$bin"
echo "installed $("$bin" --version) in $lib"
command -v cc >/dev/null || echo "there is no cc here: programs run without the tier that compiles them to C, and kernels don't build"
case :$PATH: in
  *":$prefix/bin:"*) ;;
  *) echo "put $prefix/bin on your PATH: export PATH=\"$prefix/bin:\$PATH\"" ;;
esac
