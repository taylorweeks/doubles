"""Deciding whether two photos or videos are the same picture. All of it works on small squares of pixels.
The limits were set by measuring re-saved copies against second shots of the same scene (test/accuracy.py)."""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

from files import File
from media import frame_times

HASH, SHAPE, CHROMA, PATCH, MIN_SIDE, MIN_DETAIL = 10, math.log(1.025), 9.0, 14.0, 64, 5.0
NORMAL, SMALL = (3.5, 9.0), (8.5, 16.0)  # (whole picture, worst tiles); a copy under 256 px has lost detail
MOVED = 8.0  # one tile this many times worse than most: something moved there. (Of 675 copies, none was over 5.8; other shots, 9.7 and up)
V_FRAME, V_SCENE, V_CHROMA, V_SHAPE, V_DETAIL = (7.0, 26.0), 35.0, 10.0, math.log(1.03), 4.0

_x = np.arange(32)
_COS = np.cos((2 * _x[None, :] + 1) * np.arange(8)[:, None] * math.pi / 64)


def gray(rgb: Any) -> Any:
    return (rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)).round().astype(np.uint8)


def shrink(a: Any, n: int) -> Any:
    f = a.shape[0] // n
    return a if f == 1 else a.reshape(n, f, n, f, *a.shape[2:]).mean(axis=(1, 3), dtype=np.float32)


def fingerprint(g: Any) -> int:
    """64 bits from the broad shapes in a grey 32x32 picture."""
    waves = (_COS @ g @ _COS.T).ravel()
    bits = waves > np.median(waves[1:])
    bits[0] = False
    return int(np.packbits(bits).view(">u8")[0])


def signature(rgb: Any) -> dict[str, Any]:
    """A photo's fingerprint, how much detail it has, and its colours."""
    g = shrink(gray(rgb), 32)
    return {"ph": fingerprint(g), "sd": float(g.std()), "c8": shrink(rgb, 8).round().astype(np.uint8)}


# The eight ways a picture can be turned and mirrored: (quarter turns, mirrored, what to call it)
TURNS = [(0, False, ""), (1, False, "Turned on its side"), (2, False, "Upside down"), (3, False, "Turned on its side"),
         (0, True, "Mirrored"), (1, True, "Mirrored and turned"), (2, True, "Mirrored and upside down"), (3, True, "Mirrored and turned")]  # fmt: skip


def turned(a: Any, way: int) -> Any:
    quarter, mirrored, _ = TURNS[way]
    a = np.rot90(a, quarter)
    return a[:, ::-1] if mirrored else a


def all_ways(rgb: Any) -> list[int]:
    """The fingerprints a picture has turned and mirrored each way, the way it is first."""
    g = shrink(gray(rgb), 32)
    return [fingerprint(turned(g, w)) for w in range(len(TURNS))]


def other_shot(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether a camera wrote down that these are two presses of the shutter, moments apart."""
    if not (a.get("shot") and b.get("shot")):
        return False
    apart = abs(a["shot"] - b["shot"])
    if apart == 0:
        return bool(a.get("sub") and b.get("sub") and a["sub"] != b["sub"])
    return apart < 1800  # (further apart is a clock set differently, or changed later: it says nothing)


def _tiles(a: Any, b: Any) -> Any:
    """How different two grey squares are in each of 16x16 tiles, the least first."""
    d = a.astype(np.float32) - b.astype(np.float32)
    d -= min(6.0, max(-6.0, float(d.mean())))
    return np.sort(shrink(np.abs(d), 16), axis=None)


def difference(a: Any, b: Any) -> tuple[float, float]:
    """How different two grey squares are: over the whole picture, and in the most-changed tiles. The tiles separate a
    re-saved copy (tiny differences everywhere) from a second shot (big ones where something moved)."""
    tiles = _tiles(a, b)
    return float(tiles.mean()), float(tiles[-3:].mean())


def chroma(a: Any, b: Any) -> float:
    """Colour difference, ignoring brightness (keeps black-and-white versions apart)."""
    a, b = a.astype(np.float32), b.astype(np.float32)
    return float(np.abs((a - a[..., 1:2]) - (b - b[..., 1:2]))[..., (0, 2)].mean())


def same_colours(a: Any, b: Any) -> bool:
    """Not only on the whole (a red logo and a blue one on white are mostly white), but in the most-changed eighth too."""
    a, b = a.astype(np.float32), b.astype(np.float32)
    off = np.abs((a - a[..., 1:2]) - (b - b[..., 1:2]))[..., (0, 2)].mean(axis=-1)
    return float(off.mean()) <= CHROMA and float(np.sort(off, axis=None)[-8:].mean()) <= PATCH


def within(d: tuple[float, float], limit: tuple[float, float]) -> bool:
    return d[0] <= limit[0] and d[1] <= limit[1]


def same_photo(a: Any, b: Any, side: int) -> bool:
    n = min(a.shape[0], b.shape[0])
    tiles = _tiles(shrink(a, n), shrink(b, n))
    whole, worst = float(tiles.mean()), float(tiles[-3:].mean())
    if side < 256:
        return within((whole, worst), SMALL)
    return within((whole, worst), NORMAL) and float(tiles[-1]) <= MOVED * (float(np.median(tiles)) + 0.5)


def same_length(a: float, b: float) -> bool:
    return abs(a - b) <= min(1.5, max(0.25, 0.01 * max(a, b)))


def alike_scene(x: Any, y: Any) -> bool:
    """Whether two frames could show the same moment, give or take a fraction of a second."""
    return difference(gray(x), gray(y))[0] <= V_SCENE and chroma(shrink(x, 8), shrink(y, 8)) <= V_CHROMA


def compare_videos(a: dict[str, Any], b: dict[str, Any], fa: Any, fb: Any) -> bool | list[float]:
    """The same, not the same, or the moments worth a closer look: a copy with another frame rate can land a fraction of
    a second off, which in fast action looks different until the neighbouring frames are checked too."""
    if not same_length(a["dur"], b["dur"]) or abs(math.log(a["w"] / a["h"] * b["h"] / b["w"])) > V_SHAPE:
        return False
    ta, tb = frame_times(a["dur"]), frame_times(b["dur"])
    telling, look = 0, []
    for i, t in enumerate(ta):
        if t not in tb:
            continue
        x, y = fa[i], fb[tb.index(t)]
        gx, gy = gray(x), gray(y)
        d = difference(gx, gy)
        if d[0] > V_SCENE or chroma(shrink(x, 8), shrink(y, 8)) > V_CHROMA:
            return False
        if not within(d, V_FRAME):
            look.append(t)
        telling += bool(gx.std() >= V_DETAIL or gy.std() >= V_DETAIL)  # black or blank frames prove nothing
    if telling < min(2, len(ta)) or not telling:
        return False
    return look or True


# Newer formats need less space for the same quality, so size is weighed by format.
WORTH = {"av1": 2.0, "libdav1d": 2.0, "hevc": 1.7, "vp9": 1.6, "libvpx-vp9": 1.6, "h264": 1.0, "prores": 0.3, "dnxhd": 0.3}
COPYISH = re.compile(r"( |_|-)?(\(\d+\)|copy|copie|kopie|copia|edited|duplicate)( ?\d+)?$", re.I)


def pixels(f: File) -> int:
    """How much picture there really is: an enlarged copy counts as what it was made from."""
    return f.info.get("real") or f.info.get("w", 0) * f.info.get("h", 0)


def rank(f: File) -> tuple[Any, ...]:
    """Sorts the best copy first: most pixels, then the camera's own file, then least compressed, plainest name,
    oldest. (Pixels in steps of about 2%, so a rounded-off size doesn't decide.)"""
    i = f.info
    px = pixels(f)
    video = f.kind == "video"
    return (
        -round(math.log(px) / 0.04) if px else 1,
        bool(i.get("real")),
        -(2 * bool(i.get("camera")) + bool(i.get("camera") and i.get("heic"))),
        not i.get("audio") if video else False,
        -f.size * (WORTH.get(i.get("codec", ""), 0.6) if video else 1),
        bool(COPYISH.search(f.name.rsplit(".", 1)[0])),
        round(f.date / 2),
        len(f.path),
        f.path,
    )
