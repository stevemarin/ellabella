"""Writes numpy.txt, NumPy's answers that 153b-rows-filled.ella checks its own against:

  uv run python experiments/153b/expected.py > experiments/153b/numpy.txt

Each line is a matrix's size, its elements and those of its inverse, row by row.
"""

import numpy as np

r = np.random.default_rng(153)
for n in [1, 2, 3, 5, 8, 12]:
    a = r.integers(-9, 10, (n, n)) * 0.5
    while abs(np.linalg.det(a)) < 0.1:
        a = r.integers(-9, 10, (n, n)) * 0.5
    if n > 2:
        a[0, 0] = 0.0  # so that rows are swapped
    print(f"{n};{','.join(str(x) for x in a.ravel().tolist())};{','.join(str(x) for x in np.linalg.inv(a).ravel().tolist())}")
