"""Reading photos (Pillow) and videos (PyAV) as small squares of pixels, and drawing previews."""

from __future__ import annotations

import calendar
import io
import math
import time
import warnings
from collections.abc import Callable
from typing import Any

import av
import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageOps

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = None  # (big panoramas are fine: they're the person's own)
warnings.filterwarnings("ignore", module="PIL")
av.logging.set_level(av.logging.PANIC)

Pixels = np.ndarray[Any, np.dtype[np.uint8]]
SRGB = ImageCms.createProfile("sRGB")
FRAME = 64
MAKE, ORIENTATION, WHEN, EXIF, TAKEN = 271, 274, 306, 0x8769, 36867


def to_srgb(img: Image.Image, icc: bytes | None) -> Image.Image:
    """iPhones and some cameras use wider colours. Convert, so they compare fairly with ordinary copies."""
    if icc and img.mode in ("RGB", "L"):
        try:
            made = ImageCms.profileToProfile(img, ImageCms.ImageCmsProfile(io.BytesIO(icc)), SRGB, outputMode="RGB")
            return made or img
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass
    return img.convert("RGB")


def flat(img: Image.Image) -> Image.Image:
    """Any kind of image as plain RGB (or grey), with see-through parts on mid grey."""
    if img.mode in ("RGB", "L"):
        return img
    if img.mode.startswith("I") or img.mode == "F":  # 16-bit and scientific greys
        a = np.asarray(img, dtype=np.float64)
        top = 65535.0 if a.max() > 255 else 255.0
        return Image.fromarray((a / top * 255).clip(0, 255).astype(np.uint8))
    if img.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in img.info:
        img = img.convert("RGBA")
        back = Image.new("RGBA", img.size, "#808080")
        return Image.alpha_composite(back, img).convert("RGB")
    return img.convert("RGB")


def read_photo(path: str) -> tuple[dict[str, Any], Pixels]:
    """What's known about a photo, and all of it squashed to 128x128 (64x64 for tiny ones; never enlarged)."""
    with Image.open(path) as img:
        exif = img.getexif()
        turned = exif.get(ORIENTATION, 1)
        w, h = img.size
        if turned in (5, 6, 7, 8):
            w, h = h, w
        taken = str(exif.get_ifd(EXIF).get(TAKEN) or exif.get(WHEN) or "")
        try:
            when = calendar.timegm(time.strptime(taken[:19], "%Y:%m:%d %H:%M:%S"))
        except ValueError:
            when = 0
        info = {"w": w, "h": h, "pages": 1 if img.format in ("TIFF", "HEIF", "MPO") else getattr(img, "n_frames", 1),
                "camera": bool(exif.get(MAKE)), "heic": img.format == "HEIF", "taken": when}  # fmt: skip
        icc = img.info.get("icc_profile")
        side = 128 if min(w, h) >= 128 else 64
        if img.format in ("JPEG", "MPO"):
            img.draft("RGB", (side * 6, side * 6))  # opens big JPEGs at a fraction of their size: much faster
        small = flat(img).resize((side, side), Image.Resampling.BOX)
        small = to_srgb(small, icc)
        small = ImageOps.exif_transpose(_with(small, turned))
        return info, np.asarray(small.convert("RGB"))


def _with(img: Image.Image, orientation: int) -> Image.Image:
    img.getexif()[ORIENTATION] = orientation
    return img


# ---- videos ----


def frame_times(dur: float) -> list[float]:
    """When to look at a video, in seconds. Steps are powers of two, so a copy that came out slightly longer or shorter
    is still looked at at the same moments (or at every second one of them)."""
    if dur <= 0:
        return []
    step = 2.0 ** math.floor(math.log2(dur / 4))
    out, t = [], step
    while t < dur - min(0.15, step / 4):
        out.append(t)
        t += step
    return out


def _video(box: Any) -> Any:
    for s in box.streams.video:
        if not int(s.disposition) & 0x400:  # (0x400: a cover picture, not the video)
            s.thread_type = "AUTO"
            return s
    raise ValueError("No video in file")


def _frames(box: Any, s: Any, t: float, stop: Callable[[], None]) -> Any:
    """Frames from time t on."""
    start = float(s.start_time * s.time_base) if s.start_time is not None else 0.0
    box.seek(max(0, int((t + start) / s.time_base)) if s.time_base else 0, stream=s, backward=True)
    for frame in box.decode(s):
        stop()
        if frame.time is None or frame.time - start >= t - 0.001:
            yield frame, (frame.time - start if frame.time is not None else t)


def video_info(path: str) -> dict[str, Any]:
    with av.open(path) as box:
        s = _video(box)
        if box.duration:
            dur = box.duration / av.time_base
        elif s.duration:
            dur = float(s.duration * s.time_base)
        else:
            raise ValueError("Unknown length")
        first = next(box.decode(s))
        w, h = first.width, first.height
        if round(first.rotation / 90) % 2:
            w, h = h, w
        made = str(box.metadata.get("creation_time", ""))
        try:
            when = calendar.timegm(time.strptime(made[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            when = 0
        return {"w": w, "h": h, "dur": dur, "fps": float(s.average_rate or 0) or 30.0, "codec": s.codec_context.name,
                "audio": len(box.streams.audio) > 0, "taken": max(0, when)}  # fmt: skip


def _small(frame: Any) -> Pixels:
    rgb = frame.reformat(width=FRAME, height=FRAME, format="rgb24", interpolation="AREA").to_ndarray()
    turn = round(frame.rotation / 90) % 4
    return np.ascontiguousarray(np.rot90(rgb, turn)) if turn else rgb


def video_frames(path: str, dur: float, stop: Callable[[], None]) -> Pixels:
    """A 64x64 picture for each of frame_times."""
    out = []
    with av.open(path) as box:
        s = _video(box)
        for t in frame_times(dur):
            out.append(_small(next(_frames(box, s, t, stop))[0]))
    return np.stack(out)


def frames_around(path: str, t: float, span: float, stop: Callable[[], None]) -> list[Pixels]:
    out: list[Pixels] = []
    with av.open(path) as box:
        for frame, at in _frames(box, _video(box), max(0.0, t - span), stop):
            if at > t + span or len(out) >= 60:
                break
            out.append(_small(frame))
    return out


# ---- pictures for the screen ----


def preview(path: str, kind: str, dur: float, side: int) -> bytes:
    if kind == "video":
        with av.open(path) as box:
            s = _video(box)
            try:
                frame = next(_frames(box, s, dur * 0.3, lambda: None))[0]
            except (StopIteration, av.FFmpegError):
                box.seek(0)
                frame = next(box.decode(s))
            scale = min(1.0, side / max(frame.width, frame.height))
            img = frame.reformat(width=max(1, round(frame.width * scale)), height=max(1, round(frame.height * scale)), format="rgb24").to_image()
            img = img.rotate(frame.rotation, expand=True) if frame.rotation else img
    else:
        with Image.open(path) as src:
            icc, turned = src.info.get("icc_profile"), src.getexif().get(ORIENTATION, 1)
            if src.format in ("JPEG", "MPO"):
                src.draft("RGB", (side, side))
            img = flat(src)
            img.thumbnail((side, side), Image.Resampling.LANCZOS)
            img = ImageOps.exif_transpose(_with(to_srgb(img, icc), turned))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=84)
    return out.getvalue()


__all__ = ["frame_times", "frames_around", "preview", "read_photo", "video_frames", "video_info"]
