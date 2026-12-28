"""Giving a photo that's kept the date and place that only a removed copy knows. Only JPEGs, and only ones that hold no
details a camera wrote itself. The picture isn't touched, and the file as it was goes to the Recycle Bin or Trash."""

from __future__ import annotations

import io
import os
import secrets
import struct
from typing import Any

from PIL import Image

import trash

EXIF, GPS = 0x8769, 0x8825
WHEN = (36867, 36868, 36880, 36881, 36882, 37521, 37522)  # taken, digitised, their time zones and fractions
NOTES = 37500  # a camera's private notes: rewriting around them breaks them


def missing(kept: dict[str, Any], gone: dict[str, Any]) -> list[str]:
    """What the kept photo lacks and the other has: "date", "place"."""
    return [word for key, word in (("dated", "date"), ("placed", "place")) if gone.get(key) and not kept.get(key)]


def can(f: dict[str, Any]) -> bool:
    return f["ext"] in ("jpg", "jpeg", "jpe", "jfif") and f["kind"] == "photo" and bool(f.get("plain_jpeg"))


def merged(kept: bytes, gone: Image.Image) -> bytes:
    """The kept JPEG's bytes with the missing details put in. Everything else stays byte for byte."""
    with Image.open(io.BytesIO(kept)) as img:
        if img.format != "JPEG":
            raise ValueError("Not a JPEG")
        ours = img.getexif()
        mine, place = dict(ours.get_ifd(EXIF)), dict(ours.get_ifd(GPS))
        if NOTES in mine:
            raise ValueError("Holds a camera's own notes")
    theirs = gone.getexif()
    other = theirs.get_ifd(EXIF)
    if 36867 not in mine:
        mine |= {k: other[k] for k in WHEN if k in other}
    if not place:
        place = dict(theirs.get_ifd(GPS))
    new = Image.Exif()
    for k, v in ours.items():
        if k not in (EXIF, GPS):
            new[k] = v
    if mine:
        new._ifds[EXIF] = mine
        new[EXIF] = mine
    if place:
        new._ifds[GPS] = place
        new[GPS] = place
    block = new.tobytes()
    if not block.startswith(b"Exif\0\0"):
        block = b"Exif\0\0" + block
    if len(block) > 65_000:
        raise ValueError("Too many details to fit")
    out, at = [kept[:2], b"\xff\xe1", struct.pack(">H", len(block) + 2), block], 2
    while kept[at] == 0xFF and kept[at + 1] not in (0xDA, 0xD9):  # the parts before the picture
        size = 2 + struct.unpack(">H", kept[at + 2 : at + 4])[0]
        part = kept[at : at + size]
        if not (part[1] == 0xE1 and part[4:10] == b"Exif\0\0"):
            out.append(part)
        at += size
    return b"".join(out) + kept[at:]


def rescue(kept: str, gone: str) -> None:
    """Puts what `gone` knows into `kept`. The old file is only let go once the new one is proven to show the same picture."""
    with open(kept, "rb") as f:
        old = f.read()
    with Image.open(gone) as other:
        new = merged(old, other)
    with Image.open(io.BytesIO(old)) as a, Image.open(io.BytesIO(new)) as b:
        if a.tobytes() != b.tobytes() or a.getexif().get(274, 1) != b.getexif().get(274, 1) or not (b.getexif().get_ifd(EXIF) or b.getexif().get_ifd(GPS)):
            raise ValueError("The copy didn't come out the same")
    st = os.stat(kept)
    fresh = f"{kept}.{secrets.token_hex(4)}.tmp"
    try:
        with open(fresh, "xb") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        os.utime(fresh, ns=(st.st_atime_ns, st.st_mtime_ns))
        trash.move(kept)
        os.rename(fresh, kept)
    finally:
        if os.path.exists(fresh) and os.path.exists(kept):
            os.remove(fresh)
