"""Two things hidden in a photo's finest detail: its grain, and whether its size is honest."""

from __future__ import annotations

import io
from typing import Any

import cv2
import numpy as np
from PIL import Image, JpegImagePlugin

from files import Recent


def _speckle(g: Any) -> tuple[Any, Any]:
    """The finest detail, and where the picture itself is smooth (so all of it there is grain)."""
    g = g.astype(np.float32)
    calm = cv2.GaussianBlur(g, (0, 0), 2.0)
    fine = g - cv2.GaussianBlur(g, (0, 0), 1.2)
    slope = cv2.magnitude(cv2.Sobel(calm, cv2.CV_32F, 1, 0), cv2.Sobel(calm, cv2.CV_32F, 0, 1))
    return fine, cv2.dilate(slope, np.ones((5, 5), np.uint8))


def _ncc(a: Any, b: Any) -> tuple[float, tuple[float, float]]:
    """How alike the grain of two grey pictures is, and how much of it each has."""
    fa, sa = _speckle(a)
    fb, sb = _speckle(b)
    slope = np.maximum(sa, sb)
    smooth = (slope <= np.percentile(slope[::4, ::4], 40)) & (np.abs(a.astype(np.int16) - 128) < 118) & (np.abs(b.astype(np.int16) - 128) < 118)
    if smooth.sum() < 15_000:
        return 0.5, (0.0, 0.0)
    x, y = fa[smooth], fb[smooth]
    vx, vy = float(x.std()), float(y.std())
    return float(((x - x.mean()) * (y - y.mean())).mean() / (vx * vy + 1e-6)), (vx, vy)


def _middle(img: Image.Image, most: int = 1024) -> Image.Image:
    """The middle of a big photo, cut where JPEG's own 16-pixel blocks start."""
    w, h = img.size
    cw, ch = min(w, most), min(h, most)
    x, y = (w - cw) // 32 * 16, (h - ch) // 32 * 16
    return img.crop((x, y, x + cw, y + ch)) if (cw, ch) != (w, h) else img


def two_shots(path_a: str, path_b: str, kept: Recent) -> bool:
    """Whether two photos that look the same are two presses of the shutter. Light falls on a sensor at random, so every
    shot has its own speckle, even from a tripod. Surfaces (grass, cloth) have fine detail too, which two shots do
    share, so the copy is re-enacted: a JPEG says how it was squeezed, and the finer photo squeezed the same way comes
    out as the copy itself, speckle and all, if that is what it is. Unsure counts as no.

    Only good files of one kind and size can say, as a camera leaves a burst: squeezing or resizing a photo makes specks of its own."""
    a, b = Image.open(path_a), Image.open(path_b)
    if a.format != b.format or a.size != b.size or min(a.size) < 400 or a.getexif().get(274, 1) != b.getexif().get(274, 1):
        return False
    squeeze = [sum(next(iter(i.quantization.values()))) if getattr(i, "quantization", None) else 0 for i in (a, b)]  # type: ignore[attr-defined]
    if max(squeeze) > 1900:  # (about quality 75)
        return False
    if squeeze[0] > squeeze[1]:
        a, b, squeeze = b, a, squeeze[::-1]
    made, part = (kept((i.filename, mode), lambda i=i, mode=mode: _middle(i.convert(mode))) for i, mode in ((a, "RGB"), (b, "L")))  # type: ignore[attr-defined]
    if squeeze[1]:
        out, sampling = io.BytesIO(), JpegImagePlugin.get_sampling(b)
        made.save(out, "JPEG", qtables=b.quantization, subsampling=sampling if sampling >= 0 else 2)  # type: ignore[attr-defined]
        made = Image.open(out)
    alike, (x, y) = _ncc(np.asarray(made.convert("L")), np.asarray(part))
    # Both have as much grain, and it isn't the same. (Two copies of one lost original share more than this.)
    return x >= 0.6 and 0.8 < y / x < 1.25 and alike < (0.22 if squeeze[1] else 0.06)


def enlarged(big: Any, small: Any) -> bool:
    """Whether the bigger of two copies (grey, whole) holds nothing the smaller one doesn't: it was made from a small
    one. Enlarging adds pixels but no detail. Unsure counts as no."""
    h, w = big.shape
    bh, bw = small.shape
    if min(bh, bw) < 128 or w < 1.2 * bw:
        return False
    big, small = big.astype(np.float32), small.astype(np.float32)
    left = 9e9
    for how in (cv2.INTER_CUBIC, cv2.INTER_LANCZOS4, cv2.INTER_LINEAR):
        d = big - cv2.resize(small, (w, h), interpolation=how)
        d -= cv2.GaussianBlur(d, (0, 0), 2.5 * w / bw)
        left = min(left, float(d.std()))
    halved = cv2.resize(small, (bw // 2, bh // 2), interpolation=cv2.INTER_AREA)
    fine = float((small - cv2.resize(halved, (bw, bh), interpolation=cv2.INTER_CUBIC)).std())
    return fine > 1.5 and left / fine < 0.37
