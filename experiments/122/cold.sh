# 122/cold.ella run with an empty unit cache: what its tiers spent
d=$(mktemp -d)
(cd 122 && TMPDIR=$d ../../eb cold.ella)
rm -rf "$d"
