"""Writes numpy.txt, NumPy's answers that 151b-habits-in-arrays.ella checks its own against:

  uv run python experiments/151b/expected.py > experiments/151b/numpy.txt

A line is `what;element,element,...`.
"""

import numpy as np

a = np.arange(1, 13)
x = a * 0.5
m = np.arange(12).reshape(3, 4)


def row(what: str, r: object) -> None:
    print(f"{what};{','.join(str(v) for v in np.asarray(r).ravel().tolist())}")


row("cubes", a**3)
row("by an array", a ** (a % 4))
row("floats squared", x**2)
row("a float's roots", x**0.5)
row("negative powers", x**-1)
row("powers of two", 2.0 ** (a - 6))
row("minus a square", -(a**2))
row("sum of squares", (a**2).sum())
row("from the third", a[2:])
row("the first three", a[:3])
row("through index 3", a[: 3 + 1])
row("all", a[:])
row("every second", a[::2])
row("every third from 1", a[1::3])
row("to 7 by 2", a[:7:2])
row("rows from 1", m[1:])
row("columns to 2", m[:, :2])
row("rows and columns", m[1:, 2:])
row("a column's end", m[1:, 0])
row("nothing", a[12:])
