"""Writes 139-npy-files.ella's .npy files, by NumPy: uv run python experiments/139/npy.py"""

import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    "ints": np.arange(-3, 9).reshape(3, 4),
    "floats": np.arange(6.0).reshape(2, 3) / 7,
    "columns": np.asfortranarray(np.arange(6.0).reshape(2, 3) / 7),
    "bools": np.arange(5) % 2 == 0,
    "one": np.array(2.5),
    "none": np.zeros((0, 3)),
    "narrow": np.arange(4, dtype=np.float32),
}
for name, a in FILES.items():
    np.save(os.path.join(HERE, name + ".npy"), a)
