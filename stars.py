"""Star maps: a photo's most distinctive points, and finding the same constellation in another photo. This is how a crop,
a tilted copy, a screenshot or a photo inside a collage is recognised, whatever part of the picture is left."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from match import difference

cv2.setNumThreads(1)  # (many photos at once instead)
SIDE = 512  # photos are looked at with their longer side at most this
FIND = 440  # and points looked for in them at this size, which finds nearly as many in much less time
POINTS = 240
TABLES = 4
PARTNERS = 8  # how many others each picture is compared with at most
WORTH = 0.3  # how much the points two pictures share have to say, for them to be compared at all
EXACT = 1.2  # how far off, in pixels, the points of a tilted copy may be. (Copies: under 1.05. Other shots: over 1.4)
GLANCE = 0.2  # less alike than this at a glance can't be the same picture. (Of 1,000 that were, none was under 0.23)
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


def find(gray: Any, side: int = FIND) -> Stars:
    """The strongest points, spread over the whole picture (a crop keeps only some of it)."""
    f = max(1.0, max(gray.shape) / side)
    if f > 1:
        gray = cv2.resize(gray, (max(1, round(gray.shape[1] / f)), max(1, round(gray.shape[0] / f))), interpolation=cv2.INTER_AREA)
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
    return Stars((np.array([p.pt for p in keep], np.float32) + 0.5) * np.float32(f) - np.float32(0.5), np.packbits(bits, axis=1).view(np.uint64))


# A point's surroundings are described by 4x4 cells of 8 directions each. In a mirror the cells swap sides and the
# directions run the other way round: the same bits in another order, so a mirrored photo needn't be looked at again.
MIRROR = np.arange(128).reshape(4, 4, 8)[::-1][:, :, -np.arange(8) % 8].ravel()


def mirrored(s: Stars, width: int) -> Stars:
    """The points a picture this wide would have, seen in a mirror."""
    bits = np.unpackbits(np.ascontiguousarray(s.look).view(np.uint8).reshape(-1, 16), axis=1)[:, MIRROR]
    return Stars(np.stack([width - 1 - s.at[:, 0], s.at[:, 1]], axis=1), np.ascontiguousarray(np.packbits(bits, axis=1)).view(np.uint64))


def in_a_mirror(maps: list[Stars]) -> list[tuple[int, int]]:
    """As candidates, but pairs where one picture shares points with the other one's mirror image."""
    most = POINTS if len(maps) * POINTS < 1_000_000 else POINTS // 2  # (the strongest will do, in a big library)
    plain = [Stars(m.at[:most], m.look[:most]) for m in maps]
    return candidates(plain + [mirrored(m, 0) for m in plain], len(maps))


def candidates(maps: list[Stars], facing: int = 0) -> list[tuple[int, int]]:
    """Pairs of pictures that share points, without comparing every picture with every other: points are sorted by a few
    of their bits, so those that look alike end up next to each other. A kind of point that few pictures have says more
    than one that's everywhere (corners, letters, leaves), and counts for more. With `facing`, the maps from that one on
    are the first ones' mirror images, and only pairs across the mirror count."""
    total = sum(len(m.look) for m in maps)
    if not total or len(maps) < 2:
        return []
    owner = np.repeat(np.arange(len(maps), dtype=np.int64), [len(m.look) for m in maps])
    look = np.concatenate([m.look for m in maps])
    n_bits = int(min(24, max(16, math.ceil(math.log2(total)) + 1)))
    rng, tables = np.random.default_rng(7), []
    for _ in range(TABLES * 2 if total < 2_000_000 else TABLES):
        pick = rng.choice(128, n_bits, replace=False)
        key = np.zeros(total, np.uint32)
        for to, bit in enumerate(pick.tolist()):
            key |= ((look[:, bit // 64] >> np.uint64(bit % 64)) & np.uint64(1)).astype(np.uint32) << np.uint32(to)
        order = np.argsort(key, kind="stable")
        k, o = key[order], owner[order]
        start = np.flatnonzero(np.concatenate([[True], k[1:] != k[:-1]]))
        size = np.diff(np.append(start, total))
        rare = np.repeat((1 / size).astype(np.float32), size)
        few = rare >= 0.01  # (what a hundred share says next to nothing, and there's a great deal of it)
        k, o, rare = k[few], o[few], rare[few]
        found = [(np.zeros(0, np.int64), np.zeros(0, np.float32))]
        for step in range(1, 13):
            hit = np.flatnonzero(k[step:] == k[:-step])
            if not len(hit):
                break
            a, b = o[hit], o[hit + step]
            other = ((a < facing) != (b < facing)) & (a % facing != b % facing) if facing else a != b
            a, b = a[other], b[other]
            if facing:
                a, b = a % facing, b % facing
            found.append((np.minimum(a, b) * len(maps) + np.maximum(a, b), rare[hit[other]]))
        code, worth = (np.concatenate(x) for x in zip(*found, strict=True))
        code, seen, worth = _tally(code, np.ones(len(code), np.float32), worth)
        tells = worth > WORTH / 15
        tables.append((code[tells], seen[tells], worth[tells]))
    # Added up a slice at a time, as most of it comes to nothing and all at once takes gigabytes in a big library.
    kept = []
    for first, last in itertools.pairwise(np.linspace(0, len(maps) ** 2, 17).astype(np.int64).tolist()):
        slices = [[x[slice(*np.searchsorted(t[0], (first, last)))] for x in t] for t in tables]
        code, seen, worth = _tally(*(np.concatenate(x) for x in zip(*slices, strict=True)))
        likely = (seen >= 3) & (worth >= WORTH)
        kept.append((code[likely], worth[likely]))
    code, worth = (np.concatenate(x) for x in zip(*kept, strict=True))
    a, b = code // len(maps), code % len(maps)
    # Only each picture's most promising partners, so ten times the photos is ten times the work, not a hundred.
    keep = np.zeros(len(code), bool)
    for one in (a, b):
        order = np.lexsort((-worth, one))
        start = np.searchsorted(one[order], one[order])  # where each picture's own run begins
        keep[order[np.arange(len(order)) - start < PARTNERS]] = True
    return list(zip(a[keep].tolist(), b[keep].tolist(), strict=True))


def _tally(code: Any, *counts: Any) -> list[Any]:
    """Each different code once, and what its counts add up to."""
    order = np.argsort(code, kind="stable")
    code = code[order]
    start = np.flatnonzero(np.concatenate([[True], code[1:] != code[:-1]])) if len(code) else np.zeros(0, np.int64)
    return [code[start], *(np.add.reduceat(c[order], start) if len(code) else c for c in counts)]


@dataclass
class Placed:
    """Picture b laid over picture a."""

    move: Any  # 2x3: from b's pixels to a's
    points: int  # how many points agree
    inside: float  # how much of b lies within a
    covers: float  # how much of a that is
    scale: float  # a's pixels per pixel of b
    turn: float  # degrees


def partners(a: Stars, b: Stars) -> tuple[Any, Any] | None:
    """The points of a and of b that look like each other more than like any other: (positions in a, positions in b)."""
    if len(a.look) < 8 or len(b.look) < 8:
        return None
    d = np.bitwise_count(a.look[:, 0, None] ^ b.look[None, :, 0])
    d += np.bitwise_count(a.look[:, 1, None] ^ b.look[None, :, 1])
    best_b, i = d.argmin(axis=1), np.arange(len(d))
    near = d[i, best_b]
    if (near <= CLOSE).sum() < 8:
        return None
    ok = (near <= CLOSE) & (d.argmin(axis=0)[best_b] == i)
    return (a.at[ok], b.at[best_b[ok]]) if ok.sum() >= 8 else None


def place(two: tuple[Any, Any] | None, a_size: tuple[int, int], b_size: tuple[int, int]) -> Placed | None:
    """Where b's constellation is in a, from their partners. Sizes are (width, height)."""
    if two is None:
        return None
    pa, pb = two
    move, agree = cv2.estimateAffinePartial2D(pb, pa, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=1500, confidence=0.995)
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


def at_a_glance(a: Any, b: Any, move: Any) -> float:
    """How alike b and the part of a it lies on are, seen small and without their light: 1 is the same, 0 nothing alike.
    Things that share only some shapes or words are told apart by this in a moment, before they're lined up finely."""
    n = 40
    m = np.vstack([move, [0, 0, 1]][: 4 - len(move)]) @ np.diag([b.shape[1] / n, b.shape[0] / n, 1.0])
    f = max(1.0, math.hypot(m[0, 0], m[1, 0]), math.hypot(m[0, 1], m[1, 1]))
    if f > 1:
        a = cv2.resize(a, (max(1, round(a.shape[1] / f)), max(1, round(a.shape[0] / f))), interpolation=cv2.INTER_AREA)
    x = cv2.warpPerspective(a.astype(np.float32), np.diag([1 / f, 1 / f, 1]) @ m, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    y = cv2.resize(b, (n, n), interpolation=cv2.INTER_AREA).astype(np.float32)
    x, y = _even(x, 4), _even(y, 4)
    return float((x * y).mean() / (x.std() * y.std() + 1e-3))


def laid_over(a: Any, b: Any, p: Placed) -> tuple[float, float]:
    """How different b is from the part of a it lies on (grey pictures), with overall brightness and contrast evened out:
    0 is the same. The points only say the scene is the same; this tells a crop from another shot, because a crop fits
    exactly everywhere at once and another shot never does."""
    if at_a_glance(a, b, p.move) < GLANCE:
        return (99.0, 99.0)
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


def tilted(two: tuple[Any, Any] | None, a_size: tuple[int, int], b_size: tuple[int, int]) -> tuple[Any, int, float, float] | None:
    """Where flat picture b appears in a, seen at an angle: a print on a table, a photo on a screen. Gives how b's pixels
    go to a's, how many points agree, how much of b is in view, and how much of a it fills. Sizes are (width, height)."""
    if two is None or len(two[0]) < 12:
        return None
    pa, pb = two
    move, agree = cv2.findHomography(pb, pa, cv2.USAC_MAGSAC, 2.5, maxIters=1500, confidence=0.999)
    if move is None or agree is None or agree.sum() < max(12, 0.25 * len(pa)):
        return None
    (aw, ah), (bw, bh) = a_size, b_size
    quad = cv2.perspectiveTransform(np.array([[[0, 0], [bw, 0], [bw, bh], [0, bh]]], np.float32), move)[0]
    if not cv2.isContourConvex(quad) or np.abs(quad).max() > 5 * SIDE:
        return None
    side = np.hypot(*(np.roll(quad, -1, axis=0) - quad).T)
    if min(side) < 40 or max(side[0] / side[2], side[2] / side[0], side[1] / side[3], side[3] / side[1]) > 2.2:
        return None  # (nobody holds a camera like that)
    # In a copy every point lands within a pixel. In another shot from nearly the same spot, near things have shifted.
    off = np.hypot(*(cv2.perspectiveTransform(pb[None].astype(np.float32), move)[0] - pa).T)
    if np.median(off[off < 25]) > EXACT * math.sqrt(cv2.contourArea(quad) / (bw * bh)):
        return None
    shared = cv2.intersectConvexConvex(np.array([[0, 0], [aw, 0], [aw, ah], [0, ah]], np.float32), quad)[0]
    return move, int(agree.sum()), shared / max(cv2.contourArea(quad), 1e-6), shared / (aw * ah)


def _even(x: Any, wide: float = 14) -> Any:
    """Without the light it was seen in: shade, lamp and tint gone, only the picture's own shapes left."""
    x = x - cv2.GaussianBlur(x, (0, 0), wide)
    return x / np.sqrt(cv2.GaussianBlur(x * x, (0, 0), wide) + 20)


def seen_flat(a: Any, b: Any, move: Any) -> tuple[float, float]:
    """How well flat picture b matches what a shows of it, whatever the light: over all its busy parts, and in the worst
    tenth of them. 1 is perfect."""
    if at_a_glance(a, b, move) < GLANCE:
        return 0.0, 0.0
    n = 192
    bh, bw = b.shape
    m = move @ np.diag([bw / n, bh / n, 1.0])
    y = cv2.GaussianBlur(cv2.resize(b, (n, n), interpolation=cv2.INTER_AREA).astype(np.float32), (0, 0), 1.3)
    src = cv2.GaussianBlur(a.astype(np.float32), (0, 0), 1.0)
    try:
        done = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-5)
        _, fine = cv2.findTransformECC(y, src, m.astype(np.float32), cv2.MOTION_HOMOGRAPHY, done, None, 5)
        corners = np.array([[[0, 0], [n, 0], [n, n], [0, n]]], np.float32)
        if np.abs(cv2.perspectiveTransform(corners, fine.astype(np.float64)) - cv2.perspectiveTransform(corners, m)).max() < 12:
            m = fine
    except cv2.error:
        pass
    x = cv2.warpPerspective(src, m, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    x, y = _even(x)[8:-8, 8:-8], _even(y)[8:-8, 8:-8]
    t = 16
    k = x.shape[0] // t
    tx, ty = (v.reshape(k, t, k, t).transpose(0, 2, 1, 3).reshape(-1, t * t) for v in (x, y))
    tx, ty = tx - tx.mean(axis=1, keepdims=True), ty - ty.mean(axis=1, keepdims=True)
    sx, sy = tx.std(axis=1), ty.std(axis=1)
    busy = sy > 0.35
    if busy.sum() < 15:
        return 0.0, 0.0
    alike = np.sort(((tx * ty).mean(axis=1) / (sx * sy + 1e-3))[busy])
    return float(np.median(alike)), float(alike[len(alike) // 10])


def corners(move: Any, w: int, h: int) -> Any:
    """Where the corners of a picture this size go."""
    return cv2.perspectiveTransform(np.array([[[0, 0], [w, 0], [w, h], [0, h]]], np.float32), np.asarray(move, np.float64))[0]


def bent(move: Any, size: tuple[int, int]) -> bool:
    """Whether a picture was stretched, not only cut and resized: its sides no longer in proportion."""
    q = corners(move, *size)
    top, right, bottom, left = np.hypot(*(np.roll(q, -1, axis=0) - q).T)
    across, down = np.array([top, bottom]) / size[0], np.array([left, right]) / size[1]
    all_four = [*across, *down]
    return bool(max(all_four) / min(all_four) > 1.08)


def finer(a: Any, b: Any, move: Any) -> float:
    """How much more fine detail b has than what a shows of it. An enlarged crop has none; an original has plenty."""
    h, w = b.shape
    x = cv2.warpPerspective(a.astype(np.float32), move, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)

    def fine(v: Any) -> float:
        v = cv2.GaussianBlur(v.astype(np.float32), (0, 0), 0.7)
        return float(np.abs(v - cv2.GaussianBlur(v, (0, 0), 1.6)).mean() / (np.abs(v - cv2.GaussianBlur(v, (0, 0), 8)).mean() + 0.5))

    return fine(b) / (fine(x) + 1e-3)


def framed(a: Any, quad: Any) -> float:
    """Whether the picture found at this spot in a ends there: about 1 when a simply carries on past it, so it was cut
    out of a, and much more when there's an edge all round, so it was put into a (a print, a screen, a collage). 0 if
    there's nothing to go by."""
    h, w = a.shape
    a = cv2.GaussianBlur(a.astype(np.float32), (0, 0), 1.0)
    quad = np.asarray(quad, np.float32)
    middle, jumps = quad.mean(axis=0), []
    for one, two in zip(quad, np.roll(quad, -1, axis=0), strict=True):
        long = float(np.hypot(*(two - one)))
        if long < 24:
            continue
        out = np.array([two[1] - one[1], one[0] - two[0]]) / long
        out = out if (one - middle) @ out > 0 else -out
        along = one + np.linspace(0.06, 0.94, int(long))[:, None] * (two - one)

        def line(far: float, along: Any = along, out: Any = out) -> Any:
            x, y = (along + far * out).T.astype(np.float32)
            seen = (x >= 1) & (y >= 1) & (x <= w - 2) & (y <= h - 2)
            return np.where(seen, cv2.remap(a, x[None], y[None], cv2.INTER_LINEAR)[0], np.nan)

        lines = [line(d) for d in (-12, -8, -4, 4, 8, 12)]
        fits = ~np.isnan(lines).any(axis=0)
        if fits.sum() < 20:
            continue  # (this side is a's own edge)
        across = [float(np.abs(lines[i] - lines[j])[fits].mean()) for i, j in ((2, 3), (0, 2), (3, 5))]
        if max(across) > 2:  # (or else it's flat there, which says nothing)
            jumps.append((across[0] + 1) / (max(across[1:]) + 1))
    return float(np.median(jumps)) if jumps else 0.0
