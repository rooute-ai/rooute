"""2D projection of embeddings, pure python (the app has no numpy).

Axes are fitted on the category vectors only, so new reports never move anything:
a report's position is a pure function of (categories, its own vector).
"""

from __future__ import annotations

import array
import math
import random


def unblob(b: bytes) -> list[float]:
    """float32 little-endian blob (written by the AI worker) -> list of floats."""
    a = array.array("f")
    a.frombytes(b[: len(b) - len(b) % 4])
    return list(a)


def norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def fit(vectors: list[list[float]], iters: int = 30, weights: list[float] | None = None):
    """Weighted PCA by power iteration with a deterministic start. Returns (mean, axis1, axis2, scale)."""
    X = [norm(v) for v in vectors]
    w8 = weights or [1.0] * len(X)
    d = len(X[0])
    tw = sum(w8) or 1.0
    mean = [sum(wt * r[i] for wt, r in zip(w8, X)) / tw for i in range(d)]
    X = [[x - m for x, m in zip(r, mean)] for r in X]
    Xw = [[x * math.sqrt(wt) for x in r] for wt, r in zip(w8, X)]  # covariance rows
    rnd = random.Random(42)
    axes: list[list[float]] = []
    for _ in range(2):
        v = norm([rnd.random() - .5 for _ in range(d)])
        for _ in range(iters):
            w = [0.0] * d
            for r in Xw:
                s = dot(r, v)
                for i in range(d):
                    w[i] += s * r[i]
            for a in axes:  # deflate against the first axis
                p = dot(w, a)
                w = [x - p * y for x, y in zip(w, a)]
            v = norm(w)
        i = max(range(d), key=lambda k: abs(v[k]))
        axes.append(v if v[i] > 0 else [-x for x in v])  # fixed sign
    pts = [(dot(r, axes[0]), dot(r, axes[1])) for r, wt in zip(X, w8) if wt > 0]
    scale = max(max(abs(x), abs(y)) for x, y in pts) or 1.0
    return mean, axes[0], axes[1], scale


def project(model, vec: list[float]) -> tuple[float, float]:
    mean, a1, a2, s = model
    v = [x - m for x, m in zip(norm(vec), mean)]
    return dot(v, a1) / s, dot(v, a2) / s


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (lat1, lng1, lat2, lng2))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))
