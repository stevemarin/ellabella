"""Writes numpy.txt, NumPy's answers that 139-arrays.ella checks its own against:

  uv run python experiments/139/expected.py > experiments/139/numpy.txt

A line is `op;shape;shape;shape of the result, or x if NumPy refuses;elements`.
The operands count up from 0 and from 1, row by row.
"""

import random

import numpy as np

random.seed(139)


def text(xs: object) -> str:
    return ",".join(str(x) for x in np.asarray(xs).ravel().tolist())


def row(op: str, a: list[int], b: list[int]) -> None:
    x = np.arange(int(np.prod(a, dtype=int))).reshape(a)
    y = np.arange(int(np.prod(b, dtype=int))).reshape(b) + 1
    try:
        r = x * y + x if op == "broadcast" else x @ y if op == "matmul" else np.sum(x, axis=b[0], keepdims=True)
        print(f"{op};{text(a)};{text(b)};{text(r.shape)};{text(r)}")
    except ValueError:
        print(f"{op};{text(a)};{text(b)};x;")


for _ in range(80):
    full = [random.choice([1, 2, 3, 4]) for _ in range(random.randint(0, 4))]
    pair = []
    for _ in range(2):
        s = [1 if random.random() < 0.3 else n for n in full][random.randint(0, len(full)) if random.random() < 0.5 else 0 :]
        if s and random.random() < 0.15:
            s[random.randrange(len(s))] = random.choice([0, 2, 5])
        pair.append(s)
    row("broadcast", *pair)
for a, b in [([2, 3], [3, 4]), ([3], [3]), ([2, 3], [3]), ([3], [3, 2]), ([2, 3], [2, 3]), ([1, 5], [5, 1]), ([4, 1], [1, 3])]:
    row("matmul", a, b)
for a in [[4], [2, 3], [2, 3, 4], [3, 1, 2, 2]]:
    for k in range(len(a)):
        row("sum", a, [k])
