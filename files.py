"""Finding photos and videos in folders, and spotting byte-for-byte copies."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Photos we can look inside, so resized / re-saved copies can be matched.
PHOTO = set("jpg jpeg jpe jfif png webp gif tif tiff bmp heic heif hif avif".split())
# Camera originals and layered files: byte-for-byte matching only. A RAW and its JPEG are never offered as duplicates.
PHOTO_EXACT = set("cr2 cr3 crw nef nrw arw srf sr2 dng raf orf rw2 pef srw x3f psd jxl jp2".split())
VIDEO = set("mp4 mov m4v avi mkv webm wmv mpg mpeg 3gp 3g2 mts m2ts flv vob ogv asf".split())

# Libraries managed by other apps. Removing a file from inside one damages the library.
MANAGED = re.compile(
    r"\.(photoslibrary|migratedphotolibrary|photolibrary|aplibrary|lrdata|lrlibrary|cocatalogdb|fcpbundle|imovielibrary|app)$",
    re.I,
)
SKIP = {"$recycle.bin", "system volume information", "@eadir", "#recycle"}
SKIP_AT_DRIVE_ROOT = {"windows", "program files", "program files (x86)", "programdata"}
# iCloud / OneDrive files that exist only online. Reading one would download it.
WINDOWS_ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000  # OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS
MAC_DATALESS = 0x40000000
CHUNK = 64 * 1024


class Cancelled(Exception):
    pass


@dataclass(eq=False, repr=False)
class File:
    path: str
    name: str
    dir: str
    ext: str
    kind: str
    size: int
    mtime: int  # nanoseconds: also how a changed file is noticed
    date: float
    hash: str = ""
    bad: bool = False
    info: dict[str, Any] = field(default_factory=dict[str, Any])

    def __repr__(self) -> str:  # (as the log has it)
        return self.path


class Recent:
    """The last few things made, so they needn't be made again."""

    def __init__(self, most: int) -> None:
        self.most, self.held, self.lock = most, OrderedDict[Any, Any](), threading.Lock()

    def __call__(self, key: Any, make: Callable[[], Any]) -> Any:
        with self.lock:
            if key in self.held:
                self.held.move_to_end(key)
                return self.held[key]
        made = make()  # (two at once may both make it, which costs less than waiting)
        with self.lock:
            self.held[key] = made
            if len(self.held) > self.most:
                self.held.popitem(last=False)
        return made


def kind_of(name: str) -> tuple[str, str]:
    ext = os.path.splitext(name)[1][1:].lower()
    return ext, "photo" if ext in PHOTO or ext in PHOTO_EXACT else "video" if ext in VIDEO else ""


def online_only(st: os.stat_result) -> bool:
    if sys.platform == "win32":
        return bool(st.st_file_attributes & WINDOWS_ONLINE_ONLY)
    return bool(getattr(st, "st_flags", 0) & MAC_DATALESS)


def separate(roots: list[str]) -> list[str]:
    """Without folders that sit inside another chosen one, so nothing is listed twice."""
    out: list[str] = []
    key = (lambda p: p) if sys.platform == "linux" else str.lower  # type: ignore[assignment]
    for root in sorted({os.path.realpath(r) for r in roots}, key=len):
        if not any(Path(key(root)).is_relative_to(key(o)) for o in out):
            out.append(root)
    return out


def find(roots: list[str], stop: Callable[[], None], found: Callable[[int], None]) -> tuple[list[File], dict[str, Any]]:
    files: list[File] = []
    skipped: dict[str, Any] = {"cloud": 0, "unreadableFolders": [], "libraries": []}
    seen: set[tuple[int, ...]] = set()
    todo: list[str] = []
    for root in separate(roots):
        (skipped["libraries"] if MANAGED.search(root) else todo).append(root)
    while todo:
        stop()
        folder = todo.pop()
        drive_root = sys.platform == "win32" and os.path.dirname(folder) == folder
        try:
            with os.scandir(folder) as entries:
                listed = list(entries)
        except OSError:
            skipped["unreadableFolders"].append(folder)
            continue
        for e in listed:
            low = e.name.lower()
            try:
                if e.is_symlink() or e.is_junction():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name.startswith(".") or low in SKIP or (drive_root and low in SKIP_AT_DRIVE_ROOT):
                        continue
                    if MANAGED.search(e.name):
                        if not low.endswith(".app"):
                            skipped["libraries"].append(e.path)
                        continue
                    todo.append(e.path)
                    continue
                ext, kind = kind_of(e.name)
                if not kind or e.name.startswith("."):  # ("._x.jpg" files are a Mac's notes about x.jpg, not photos)
                    continue
                st = os.stat(e.path, follow_symlinks=False)  # (the entry's own doesn't say which file it is on Windows)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode) or not st.st_size:
                continue
            if online_only(st):
                skipped["cloud"] += 1
                continue
            # One file can have two names, or be seen through two folders (a share opened twice). It's no copy of itself:
            # removing "one" would lose it. (Size and time are for drives that number their files badly.)
            which = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
            if st.st_ino and which in seen:
                continue
            seen.add(which)
            born = getattr(st, "st_birthtime", 0) or st.st_mtime
            files.append(File(e.path, e.name, folder, ext, kind, st.st_size, st.st_mtime_ns, min(born, st.st_mtime)))
        found(len(files))
    files.sort(key=lambda f: f.path)
    return files, skipped


def quick_hash(f: File) -> str:
    """The first, middle and last 64 KB: rules out most files of the same size without reading them whole."""
    h = hashlib.sha256()
    with open(f.path, "rb") as src:
        for pos in (0, f.size // 2, max(0, f.size - CHUNK)):
            src.seek(pos)
            h.update(src.read(CHUNK))
    return h.hexdigest()


def full_hash(f: File, stop: Callable[[], None], read: Callable[[int], None]) -> str:
    h = hashlib.sha256()
    with open(f.path, "rb", buffering=0) as src:
        while part := src.read(1 << 20):
            stop()
            h.update(part)
            read(len(part))
    return h.hexdigest()


def one_file(a: str, b: str) -> bool:
    """Whether two paths lead to the same file; or may do, if it can't be told."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return True


def unchanged(path: str, size: int, mtime: int) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return st.st_size == size and st.st_mtime_ns == mtime
