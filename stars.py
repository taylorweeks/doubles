"""Star maps: a photo's most distinctive points, and finding the same constellation in another photo. This is how a crop,
a tilted copy, a screenshot or a photo inside a collage is recognised, whatever part of the picture is left."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from match import difference

cv2.setNumThreads(1)  # (many photos at once instead)
SIDE = 512  # photos are looked at with their longer side at most this
POINTS = 240
TABLES = 4
CLOSE = 30  # bits of 128 two descriptions of one point may differ in


@dataclass
class Stars:
    at: Any  # (n, 2) positions, as pixels of the SIDE-sized picture
    look: Any  # (n, 2) uint64: 128 bits describing the surroundings of each

    def pack(self) -> bytes:
        return np.concatenate([self.look.view(np.uint8).reshape(-1, 16), self.at.astype(np.float32).view(np.uint8).reshape(-1, 8)], axis=1).tobytes()

    @staticmethod
    def unpack(data: bytes) -> Stars:
        a = np.frombuffer(data, np.uint8).reshape(-1, 24)
        return Stars(a[:, 16:].copy().view(np.float32), a[:, :16].copy().view(np.uint64))


def fit(gray: Any) -> Any:
    h, w = gray.shape
    f = SIDE / max(h, w)
    return gray if f >= 1 else cv2.resize(gray, (max(1, round(w * f)), max(1, round(h * f))), interpolation=cv2.INTER_AREA)


def find(gray: Any) -> Stars:
    """The strongest points, spread over the whole picture (a crop keeps only some of it)."""
    sift = cv2.SIFT_create(contrastThreshold=0.02, edgeThreshold=12)
    pts = sorted(sift.detect(gray, None), key=lambda p: -p.response)
    h, w = gray.shape
    cell: dict[tuple[int, int], int] = {}
    first, rest = [], []
    for p in pts:
        c = (int(p.pt[1] * 6 / h), int(p.pt[0] * 6 / w))
        cell[c] = cell.get(c, 0) + 1
        (first if cell[c] <= POINTS // 24 else rest).append(p)
    keep = (first + rest)[:POINTS]
    if len(keep) < 8:
        return Stars(np.zeros((0, 2), np.float32), np.zeros((0, 2), np.uint64))
    keep, d = sift.compute(gray, keep)
    bits = d > np.median(d, axis=1, keepdims=True)
    return Stars(np.array([p.pt for p in keep], np.float32), np.packbits(bits, axis=1).view(np.uint64))


def candidates(maps: list[Stars]) -> list[tuple[int, int]]:
    """Pairs of pictures that share points, without comparing every picture with every other: points are sorted by a few
    of their bits, so those that look alike end up next to each other."""
    total = sum(len(m.look) for m in maps)
    if not total or len(maps) < 2:
        return []
    owner = np.repeat(np.arange(len(maps), dtype=np.int64), [len(m.look) for m in maps])
    bits = np.unpackbits(np.concatenate([m.look for m in maps]).view(np.uint8).reshape(total, 16), axis=1)
    n_bits = int(min(24, max(14, math.ceil(math.log2(total)) + 1)))
    rng, pairs = np.random.default_rng(7), []
    for _ in range(TABLES * 2 if total < 2_000_000 else TABLES):
        pick = rng.choice(128, n_bits, replace=False)
        key = (bits[:, pick].astype(np.uint32) << np.arange(n_bits, dtype=np.uint32)).sum(axis=1, dtype=np.uint32)
        order = np.argsort(key, kind="stable")
        k, o = key[order], owner[order]
        for step in range(1, 13):
            hit = np.flatnonzero(k[step:] == k[:-step])
            if not len(hit):
                break
            a, b = o[hit], o[hit + step]
            other = a != b
            a, b = a[other], b[other]
            pairs.append(np.minimum(a, b) * len(maps) + np.maximum(a, b))
    if not pairs:
        return []
    code, seen = np.unique(np.concatenate(pairs), return_counts=True)
    code = code[seen >= 3]
    return [(int(c // len(maps)), int(c % len(maps))) for c in code]


@dataclass
class Placed:
    """Picture b laid over picture a."""

    move: Any  # 2x3: from b's pixels to a's
    points: int  # how many points agree
    inside: float  # how much of b lies within a
    covers: float  # how much of a that is
    scale: float  # a's pixels per pixel of b
    turn: float  # degrees


def place(a: Stars, b: Stars, a_size: tuple[int, int], b_size: tuple[int, int]) -> Placed | None:
    """Where b's constellation is in a. Sizes are (width, height)."""
    if len(a.look) < 8 or len(b.look) < 8:
        return None
    d = np.bitwise_count(a.look[:, None, :] ^ b.look[None, :, :]).sum(axis=2)
    best_b, best_a = d.argmin(axis=1), d.argmin(axis=0)
    i = np.arange(len(d))
    ok = (best_a[best_b] == i) & (d[i, best_b] <= CLOSE)
    if ok.sum() < 8:
        return None
    pa, pb = a.at[ok], b.at[best_b[ok]]
    move, agree = cv2.estimateAffinePartial2D(pb, pa, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=4000, confidence=0.999)
    if move is None or agree is None or agree.sum() < max(8, 0.25 * len(pa)):
        return None
    scale = math.hypot(move[0, 0], move[1, 0])
    if not 0.05 < scale < 20:
        return None
    (aw, ah), (bw, bh) = a_size, b_size
    corners = np.array([[0, 0], [bw, 0], [bw, bh], [0, bh]], np.float32)
    quad = (corners @ move[:, :2].T + move[:, 2]).astype(np.float32)
    whole = np.array([[0, 0], [aw, 0], [aw, ah], [0, ah]], np.float32)
    shared = cv2.intersectConvexConvex(whole, quad)[0]
    area = cv2.contourArea(quad)
    return Placed(move, int(agree.sum()), shared / max(area, 1e-6), shared / (aw * ah), scale, math.degrees(math.atan2(move[1, 0], move[0, 0])))


def laid_over(a: Any, b: Any, p: Placed) -> tuple[float, float]:
    """How different b is from the part of a it lies on (grey pictures), with overall brightness and contrast evened out:
    0 is the same. The points only say the scene is the same; this tells a crop from another shot, because a crop fits
    exactly everywhere at once and another shot never does."""
    n, edge = 160, 8
    bh, bw = b.shape
    m = np.vstack([p.move, [0, 0, 1]]) @ np.diag([bw / n, bh / n, 1.0])
    f = max(1.0, math.hypot(m[0, 0], m[1, 0]), math.hypot(m[0, 1], m[1, 1]))
    src = (cv2.GaussianBlur(a, (0, 0), 0.45 * f) if f > 1.2 else a).astype(np.float32)  # (shrinking without specks)
    fb = max(1.0, bw / n, bh / n)
    y = cv2.resize(cv2.GaussianBlur(b, (0, 0), 0.45 * fb) if fb > 1.2 else b, (n, n), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    y = cv2.GaussianBlur(y, (0, 0), 0.8)
    try:  # the points put it in place to about a pixel; this settles the rest
        done = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5)
        _, fine = cv2.findTransformECC(y, src, m[:2].astype(np.float32), cv2.MOTION_AFFINE, done, None, 3)
        if np.abs((fine - m[:2]) @ np.array([[0, n, 0, n], [0, 0, n, n], [1, 1, 1, 1]])).max() < 6 * max(1.0, f):
            m[:2] = fine
    except cv2.error:
        pass
    x = cv2.warpAffine(src, m[:2], (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    x, y = cv2.GaussianBlur(x, (0, 0), 0.8), cv2.GaussianBlur(y, (0, 0), 0.4)
    x, y = x[edge:-edge, edge:-edge], y[edge:-edge, edge:-edge]
    vx, vy = float(x.std()), float(y.std())
    if vx < 4 or vy < 4 or not 0.4 < vy / vx < 2.5:
        return (99.0, 99.0)
    full = min(45.0, max(vx, vy, 20.0))  # (a flat picture isn't let off, a contrasty one isn't punished)
    x, y = (x - x.mean()) / vx, (y - y.mean()) / vy
    # a filter bends all brightnesses along one curve: find it, and compare what's left
    powers = np.stack([np.ones_like(x), x, x * x, x * x * x], axis=-1).reshape(-1, 4)
    curve = np.linalg.lstsq(powers, y.ravel(), rcond=None)[0]
    return difference((powers @ curve).reshape(y.shape) * full, y * full)


def fitted(info: dict[str, Any]) -> tuple[int, int]:
    """The (width, height) a photo has once it's at most SIDE long."""
    f = min(1.0, SIDE / max(info["w"], info["h"]))
    return max(1, round(info["w"] * f)), max(1, round(info["h"] * f))


def whole(a: tuple[int, int], b: tuple[int, int]) -> Placed:
    """Picture b laid over all of a. Sizes are (height, width), as numpy has them."""
    return Placed(np.array([[a[1] / b[1], 0, 0], [0, a[0] / b[0], 0]], np.float64), 0, 1.0, 1.0, a[1] / b[1], 0.0)
