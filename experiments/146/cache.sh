# the unit cache of a run of its own: what an old unit, an empty directory and a used unit come to
d=$(mktemp -d)
c=$d/eb-c-$(id -u)
mkdir -p "$c/123456"
echo old > "$c/0123456789ab-4.so"
touch -d '8 days ago' "$c/0123456789ab-4.so" "$c/123456"
TMPDIR=$d ../eb 146/unit.ella
[ -e "$c/0123456789ab-4.so" ] || echo "a unit unused for 8 days: gone"
[ -e "$c/123456" ] || echo "a directory a killed run left: gone"
u=$(ls "$c"/*.so | head -1)
touch -d '6 days ago' "$u"
TMPDIR=$d ../eb 146/unit.ella
[ -n "$(find "$u" -mmin -5)" ] && echo "a unit that is used: kept, and marked as used now"
echo "directories left: $(find "$c" -mindepth 1 -type d | wc -l)"
# past a limit of 8 MB: three of 3 MB, the first used the longest ago
for i in 1 2 3; do head -c 3000000 /dev/zero > "$c/big-$i.so"; touch -d "$((5 - i)) hours ago" "$c/big-$i.so"; done
echo 'import "../../lib/std.ella" compile
@compile
def f(x): x * 5 + 1
print(f(4))' > "$d/other.ella"
sed -i "s|../../lib|$(cd ../lib && pwd)|" "$d/other.ella"
EB_CACHE_MB=8 TMPDIR=$d ../eb "$d/other.ella"
k=$(du -k "$c" | cut -f1)
echo "after a build, three units of 3 MB under a limit of 8 MB: under it: $([ "$k" -lt 8192 ] && echo yes || echo "no, $k KB"), without the oldest: $([ -e "$c/big-1.so" ] && echo no || echo yes)"
rm -rf "$d"
