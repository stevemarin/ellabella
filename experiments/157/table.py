def show(x):
    if x is True or x is False: return str(x).lower()
    return str(x)
def show_all(title, xs):
    print(title)
    for x in xs: print(f"  {x}")

show_all("numbers", [1_000_000, 0xff_ff, 0b1010_1010, 1_000.2_5, 12_3e2])

poem = """
  "Hope" is the thing
    with feathers""
"""
print(poem)
print("""one \
line, a "quote" and a tab:\t.""")
name = "Ada"
print(f"""Dear {name},
  you owe {1234.5:,.2f}, "all" of it: {{}}
""")

def side(log, x):
    print("  computing", log)
    return x
for x in [0, 5, 10]:
    print(x, show(1 < x < 10), show(0 <= x <= 5 < 6), show(x == x != 3))
print(show(side("a", 1) < side("b", 5) < side("c", 3)))
print(show(side("a", 9) < side("b", 5) < side("c", 3)))

for n in [0, 7, -42, 123456, -1234567]:
    print(f"[{n:05d}] [{n:05}] [{n:,}] [{n:12,}] [{n:<10d}] [{n:d}]")
for x in [0.5, -3.14159, 1234567.891]:
    print(f"[{x:08.2f}] [{x:,.2f}] [{x:12,.1f}] [{x:,.0f}]")

def volume(a, b, c = 1, d = 10): return f"{a} {b} {c} {d}"
print(volume(1, 2), volume(1, b=2), volume(b=1, a=2), volume(d=1, a=2, b=3), volume(1, 2, d=3))
print(volume(b=side("b", 1), a=side("a", 2), d=side("d", 3)))
def grown(x, by = 2, twice = None): return [x, by, by * 2 if twice is None else twice]
print(grown(1), grown(1, twice=5), grown(1, by=7), grown(twice=1, x=0))

s = {3, 1, 2, 3}
print(show(3 in s), show(4 in s), show(s == {1, 2, 3}), show({x * x for x in [1, -1, 2]} == {1, 4}))
