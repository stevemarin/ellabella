"""Writes 139a-array-notation.ella's .npy files, by NumPy: uv run python experiments/139a/npy.py"""

import os

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    "u8": np.arange(12, dtype=np.uint8).reshape(3, 4) * 23,
    "i32": np.arange(-3, 3, dtype=np.int32) * 700_000_000,
    "f32": np.asfortranarray(np.arange(6, dtype=np.float32).reshape(2, 3) / 7),
    "i16": np.arange(3, dtype=np.int16),
}
for name, a in FILES.items():
    np.save(os.path.join(HERE, name + ".npy"), a)
