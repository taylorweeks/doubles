"""What two copies don't share, drawn so it can be seen: before anything is removed, what would be lost."""

from __future__ import annotations

import io
from typing import Any

import cv2
import numpy as np
from PIL import Image

import match
import media
import stars

SIDE = 1100
INK = np.array([200, 32, 42], np.float32)


def _picture(f: dict[str, Any], t: float | None) -> Any:
    if f["kind"] == "video":
        return np.asarray(Image.open(io.BytesIO(media.preview(f["path"], "video", f["dur"], SIDE, t))).convert("RGB"))
    return np.asarray(Image.open(io.BytesIO(media.preview(f["path"], "photo", 0, SIDE, quality=95))).convert("RGB"))


def _jpeg(a: Any) -> bytes:
    out = io.BytesIO()
    Image.fromarray(a.clip(0, 255).astype(np.uint8)).save(out, "JPEG", quality=88)
    return out.getvalue()


def _faded(a: Any) -> Any:
    g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float32)[..., None]
    return np.repeat(g * 0.45 + 130, 3, axis=2)


def show(a: dict[str, Any], b: dict[str, Any]) -> tuple[bytes, str]:
    """A picture of what differs, and that in words. `a` is the best copy, `b` the other."""
    if a["kind"] != b["kind"]:
        raise ValueError("One is a photo and the other a video.")
    t = 0.3 * min(a["dur"], b["dur"]) if a["kind"] == "video" else None
    if t is not None and not match.same_length(a["dur"], b["dur"]):
        raise ValueError("These videos aren’t the same length.")
    pa, pb = _picture(a, t), _picture(b, t)
    if b["way"] != a["way"]:
        pa = np.ascontiguousarray(match.turned(pa, b["way"]))
    facing = [f["note"].startswith("Mirrored") and not f["way"] for f in (a, b)]
    if any("ropped" in n or n.startswith(("A screenshot", "A photo of")) for n in (a["note"], b["note"])):
        return _where(pa, pb, facing[0] != facing[1])
    if facing[0] != facing[1]:
        pa = np.ascontiguousarray(pa[:, ::-1])
    h, w = min(pa.shape[0], pb.shape[0]), min(pa.shape[1], pb.shape[1])
    x, y = (cv2.resize(p, (w, h), interpolation=cv2.INTER_AREA) for p in (pa, pb))
    fx, fy = (cv2.GaussianBlur(p.astype(np.float32), (0, 0), 1.2) for p in (x, y))
    d = np.abs(fx - fy).max(axis=2)
    seen = np.clip((d - 9) / 26, 0, 1)
    part = float((d > 14).mean())
    out = _jpeg(_faded(y) * (1 - seen[..., None]) + INK * seen[..., None])
    small = min(b["w"] * b["h"], a["w"] * a["h"]) < 0.98 * max(b["w"] * b["h"], a["w"] * a["h"])
    size = " One is bigger, so it has more fine detail." if small else ""
    if part < 0.0005:
        return out, "No visible difference." + size
    if part < 0.01:
        return out, "Only tiny differences, shown in red." + size
    return out, f"About {max(1, round(part * 100))}% of the picture looks different, shown in red." + size


def _where(a: Any, b: Any, mirror: bool) -> tuple[bytes, str]:
    """Which part of one is in the other: the rest of it is faded."""
    ga, gb = (stars.fit(cv2.cvtColor(p, cv2.COLOR_RGB2GRAY)) for p in (a, b))
    sa, sb = stars.find(ga), stars.find(gb)
    if mirror:  # (b's points move, so where they're found in a is right as it is)
        sb, gb = stars.mirrored(sb, gb.shape[1]), np.ascontiguousarray(gb[:, ::-1])
        b = np.ascontiguousarray(b[:, ::-1])
    options = []
    for big, g, sg, h, sh in ((a, ga, sa, gb, sb), (b, gb, sb, ga, sa)):
        if p := stars.tilted(stars.partners(sg, sh), g.shape[::-1], h.shape[::-1]):
            options.append((min(p[2], 0.97), p[1], big, g, h, p[0]))
    if not options:
        raise ValueError("Where they overlap couldn’t be worked out.")
    _, _, big, g, h, move = max(options, key=lambda o: o[:2])
    f = big.shape[1] / g.shape[1]
    quad = cv2.perspectiveTransform(np.array([[[0, 0], [h.shape[1], 0], [h.shape[1], h.shape[0]], [0, h.shape[0]]]], np.float32), move)[0] * f
    mask = np.zeros(big.shape[:2], np.float32)
    cv2.fillPoly(mask, [quad.astype(np.int32)], 1.0)
    out = np.where(mask[..., None] > 0, big, _faded(big)).astype(np.float32)
    cv2.polylines(out, [quad.astype(np.int32)], True, INK.tolist(), max(2, round(big.shape[1] / 300)), cv2.LINE_AA)
    return _jpeg(out), f"The outlined part is what both show: {max(1, round(float(mask.mean()) * 100))}% of the larger view."
