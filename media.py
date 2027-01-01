"""Reading photos (Pillow) and videos (PyAV) as small squares of pixels, and drawing previews."""

from __future__ import annotations

import calendar
import io
import math
import sys
import time
import warnings
from collections.abc import Callable
from typing import Any

import av
import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageOps

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = None  # (see opened)
warnings.filterwarnings("ignore", module="PIL")
av.logging.set_level(av.logging.PANIC)

Pixels = np.ndarray[Any, np.dtype[np.uint8]]
SRGB = ImageCms.createProfile("sRGB")
FRAME = 64
BIGGEST = 500_000_000  # pixels
MAKE, ORIENTATION, WHEN, EXIF, TAKEN, TAKEN_SUB = 271, 274, 306, 0x8769, 36867, 37521


def opened(path: str) -> Image.Image:
    """A photo, unless it would take gigabytes to look at. (A JPEG can be opened at a fraction of its size, so a big
    panorama is fine.) It can still be matched byte for byte."""
    img = Image.open(path)
    if img.format not in ("JPEG", "MPO") and img.width * img.height > BIGGEST:
        img.close()
        raise ValueError(f"Too big to look at: {img.width} x {img.height}")
    return img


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


def _when(text: Any, form: str) -> int:
    try:
        return max(0, calendar.timegm(time.strptime(str(text)[:19], form)))
    except ValueError:
        return 0


def _words(v: Any) -> str:
    return " ".join(str(v or "").replace("\0", " ").split())[:60]


def _square(small: Image.Image, icc: bytes | None, orientation: int) -> Pixels:
    return np.asarray(ImageOps.exif_transpose(_with(to_srgb(small, icc), orientation)).convert("RGB"))


def read_photo(path: str, closer: int = 0) -> tuple[dict[str, Any], Pixels, Any, Pixels | None]:
    """What's known about a photo, and all of it squashed to 128x128 (64x64 for tiny ones; never enlarged). With
    `closer`, also: the photo in grey, that long at most, and the small preview hidden in the file, if it has one."""
    with opened(path) as img:
        exif = img.getexif()
        orientation = exif.get(ORIENTATION, 1)
        w, h = img.size
        if orientation in (5, 6, 7, 8):
            w, h = h, w
        more = exif.get_ifd(EXIF)
        form = "%Y:%m:%d %H:%M:%S"
        shot = _when(more.get(TAKEN, ""), form)
        camera = bool(exif.get(MAKE))
        info = {"w": w, "h": h, "pages": 1 if img.format in ("TIFF", "HEIF", "MPO") else getattr(img, "n_frames", 1),
                "camera": camera, "heic": img.format == "HEIF", "taken": shot or _when(exif.get(WHEN, ""), form),
                "shot": shot if camera else 0, "sub": str(more.get(TAKEN_SUB, "")).strip(), "dated": bool(shot), "placed": bool(exif.get_ifd(0x8825).get(2)),
                "model": _words(exif.get(272)) or _words(exif.get(MAKE)), "software": _words(exif.get(305)),
                "plain_jpeg": img.format == "JPEG" and 37500 not in more,
                "fbmd": b"FBMD" in (img.info.get("photoshop") or {}).get(0x0404, b"") if isinstance(img.info.get("photoshop"), dict) else False}  # fmt: skip
        icc = img.info.get("icc_profile")
        side = 128 if min(w, h) >= 128 else 64
        raw = img.info.get("exif") or b""  # (a HEIC without any says None)
        if img.format in ("JPEG", "MPO"):
            need = max(side * 6, closer)
            img.draft("RGB", (need, need))  # opens big JPEGs at a fraction of their size: much faster
        whole = _apple(path, max(side * 6, closer), (w, h)) if img.format == "HEIF" and sys.platform == "darwin" else None
        if whole:
            icc, orientation = None, 1  # (it comes the right way up, in ordinary colours)
        else:
            whole = flat(img)
        rgb = _square(whole.resize((side, side), Image.Resampling.BOX), icc, orientation)
        if not closer:
            return info, rgb, None, None
        whole.thumbnail((closer, closer), Image.Resampling.BOX, reducing_gap=None)
        near = np.asarray(ImageOps.exif_transpose(_with(whole.convert("L"), orientation)))
        return info, rgb, near, _hidden(raw, w / h, orientation, icc)


def _apple(path: str, side: int, size: tuple[int, int]) -> Image.Image | None:
    """An iPhone photo as macOS itself reads it, `side` long at most: much faster than decoding all of it here. None if
    anything looks off."""
    try:
        import Quartz as Q  # pyright: ignore
        from Foundation import NSURL  # pyright: ignore

        src = Q.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
        got = Q.CGImageSourceCreateThumbnailAtIndex(src, 0, {
            Q.kCGImageSourceCreateThumbnailFromImageAlways: True, Q.kCGImageSourceCreateThumbnailWithTransform: True,
            Q.kCGImageSourceThumbnailMaxPixelSize: side, Q.kCGImageSourceShouldCacheImmediately: True})  # fmt: skip
        w, h = Q.CGImageGetWidth(got), Q.CGImageGetHeight(got)
        if not w or not h or abs(w / h / (size[0] / size[1]) - 1) > 0.02:
            return None
        room = bytearray(w * h * 4)
        c = Q.CGBitmapContextCreate(room, w, h, 8, w * 4, Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB), Q.kCGImageAlphaNoneSkipLast)
        Q.CGContextDrawImage(c, Q.CGRectMake(0, 0, w, h), got)
        Q.CGContextFlush(c)
        return Image.frombuffer("RGBX", (w, h), bytes(room), "raw", "RGBX", 0, 1).convert("RGB")
    except Exception:
        return None


def _hidden(exif: bytes, shape: float, orientation: int, icc: bytes | None) -> Pixels | None:
    """The preview a camera tucks into a photo, as a square. Some editors leave the one of the photo before it was
    edited. None if there is none, or it's too small to tell anything by."""
    start = exif.find(b"\xff\xd8\xff")
    if start < 0:
        return None
    try:
        with Image.open(io.BytesIO(exif[start:])) as t:
            t = flat(t)
            if min(t.size) < 90:
                return None
            a = np.asarray(t.convert("L")).astype(int)
            rows, cols = np.flatnonzero(a.max(axis=1) > 24), np.flatnonzero(a.max(axis=0) > 24)  # (black bars around it)
            if len(rows) < 80 or len(cols) < 80:
                return None
            t = t.crop((int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1))
            return _square(t.resize((64, 64), Image.Resampling.BOX), icc, orientation)
    except (OSError, ValueError, SyntaxError):
        return None


def whole_gray(path: str) -> Pixels:
    """All of a photo at its full size, in grey."""
    with opened(path) as img:
        turn = img.getexif().get(ORIENTATION, 1)
        return np.asarray(ImageOps.exif_transpose(_with(flat(img).convert("L"), turn)))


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


def begins(s: Any) -> float:
    """When a stream starts, in seconds: not always at 0."""
    return float(s.start_time * s.time_base) if s and s.start_time is not None else 0.0


def upright(a: Any, frame: Any) -> Any:
    """A frame's pixels, the way up it's meant to be seen."""
    turn = round(frame.rotation / 90) % 4
    return np.ascontiguousarray(np.rot90(a, turn)) if turn else a


def _frames(box: Any, s: Any, t: float, stop: Callable[[], None]) -> Any:
    """Frames from time t on."""
    start = begins(s)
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
        when = _when(box.metadata.get("creation_time", ""), "%Y-%m-%dT%H:%M:%S")
        return {"w": w, "h": h, "dur": dur, "fps": float(s.average_rate or 0) or 30.0, "codec": s.codec_context.name,
                "audio": len(box.streams.audio) > 0, "taken": when,
                "model": _words(box.metadata.get("com.apple.quicktime.model") or box.metadata.get("com.android.model")),
                "software": _words(box.metadata.get("com.apple.quicktime.software") if not box.metadata.get("com.apple.quicktime.model") else "") or _words(box.metadata.get("encoder"))}  # fmt: skip


def small(frame: Any) -> Pixels:
    """A frame squashed to 64x64."""
    return upright(frame.reformat(width=FRAME, height=FRAME, format="rgb24", interpolation="AREA").to_ndarray(), frame)


def peek_times(dur: float) -> list[float]:
    """One moment to look at first (two, for a length where a copy's might come out as another)."""
    return sorted({2.0 ** math.floor(math.log2(dur * 0.7 * f)) for f in (0.96, 1.04)}) if dur > 0 else []


def video_frames(path: str, times: list[float], stop: Callable[[], None]) -> Pixels:
    """A 64x64 picture for each time."""
    out = []
    with av.open(path) as box:
        s = _video(box)
        for t in times:
            out.append(small(next(_frames(box, s, t, stop))[0]))
    return np.stack(out)


def frames_around(path: str, t: float, span: float, stop: Callable[[], None]) -> list[Pixels]:
    out: list[Pixels] = []
    with av.open(path) as box:
        for frame, at in _frames(box, _video(box), max(0.0, t - span), stop):
            if at > t + span or len(out) >= 60:
                break
            out.append(small(frame))
    return out


def gray_frames(path: str, t: float, span: float, side: int, stop: Callable[[], None], most: int = 12) -> list[tuple[float, Any]]:
    """The frames shown within `span` of time t, in grey, at most `side` long."""
    out: list[tuple[float, Any]] = []
    with av.open(path) as box:
        for frame, at in _frames(box, _video(box), max(0.0, t - span), stop):
            if out and (at > t + span or len(out) >= most):
                break
            f = min(1.0, side / max(frame.width, frame.height))
            g = frame.reformat(width=max(2, round(frame.width * f)), height=max(2, round(frame.height * f)), format="gray", interpolation="AREA").to_ndarray()
            out.append((at, upright(g, frame)))
    return out


# ---- pictures for the screen ----


def preview(path: str, kind: str, dur: float, side: int, at: float | None = None, quality: int = 84) -> bytes:
    if kind == "video":
        with av.open(path) as box:
            s = _video(box)
            try:
                frame = next(_frames(box, s, dur * 0.3 if at is None else at, lambda: None))[0]
            except (StopIteration, av.FFmpegError):
                box.seek(0)
                frame = next(box.decode(s))
            scale = min(1.0, side / max(frame.width, frame.height))
            img = frame.reformat(width=max(1, round(frame.width * scale)), height=max(1, round(frame.height * scale)), format="rgb24").to_image()
            img = img.rotate(frame.rotation, expand=True) if frame.rotation else img
    else:
        with opened(path) as src:
            icc, turned = src.info.get("icc_profile"), src.getexif().get(ORIENTATION, 1)
            if src.format in ("JPEG", "MPO"):
                src.draft("RGB", (side, side))
            img = flat(src)
            img.thumbnail((side, side), Image.Resampling.LANCZOS)
            img = ImageOps.exif_transpose(_with(to_srgb(img, icc), turned))
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()
