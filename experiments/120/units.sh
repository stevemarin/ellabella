# 120/loop.ella run with units of its own; then the units' names, and
# total's C function from the first unit that has it
d=$(mktemp -d)
(cd 120 && TMPDIR=$d ../../eb loop.ella)
echo "=== units"
ls "$d"/eb-c-*/ | grep '\.c$' | sed 's/^[0-9a-f]*-//'
echo "=== total"
for f in "$d"/eb-c-*/*.c; do
  if grep -q '^static V g_total(V [^;]*) {$' "$f"; then
    sed -n '/^static V g_total(V [^;]*) {$/,/^}$/p' "$f"
    break
  fi
done
rm -rf "$d"
