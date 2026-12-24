# what 141 is run on, in the directory $1: a git repository with two versions
# of shapes, a package in a directory of another, one by its path, and a
# program that depends on both. The commits have fixed dates and names, so
# their numbers are the same everywhere; https://example.com/ is this directory,
# as 141-packages.ella tells git.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1" && cd "$1"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=eb GIT_AUTHOR_EMAIL=eb@example.com GIT_COMMITTER_NAME=eb GIT_COMMITTER_EMAIL=eb@example.com
export GIT_AUTHOR_DATE='2026-01-01T00:00:00Z' GIT_COMMITTER_DATE='2026-01-01T00:00:00Z'
commit() { git add -A && git commit -q -m "$1" && git rev-parse HEAD; }
git init -q shapes.git && cd shapes.git
cp "$here"/shapes1/* . && one=$(commit one)
cp "$here"/shapes2/* . && two=$(commit two)
cd ..
git init -q rooms.git && cd rooms.git
mkdir floors && sed "s|URL|https://example.com/shapes.git|; s|COMMIT|$two|" "$here/floors/eb.json" > floors/eb.json
cp "$here"/floors/*.ella floors/ && rooms=$(commit floors)
cd ..
mkdir walls house
sed "s|URL|https://example.com/shapes.git|; s|COMMIT|$one|" "$here/walls/eb.json" > walls/eb.json
cp "$here"/walls/*.ella walls/
sed "s|URL|https://example.com/rooms.git|; s|COMMIT|$rooms|" "$here/house/eb.json" > house/eb.json
cp "$here"/house/*.ella house/
