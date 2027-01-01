"""Doubles keeping itself current. While it's open it asks its GitHub page whether there's a newer version, downloads it
and tries it out; when it closes, the new one takes its place. Nothing else is ever sent or fetched, and what's in place
isn't touched until the new version has been proven whole and able to open."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Any

import certifi

log = logging.getLogger(__name__)
PAGE = "https://github.com/taylorweeks/doubles/releases/latest"
MANIFEST = "update.json"
FILE = "Doubles.exe" if sys.platform == "win32" else "Doubles.dmg"
EVERY = 3600.0
LARGEST = 1 << 30
HELLO = "--hello"  # asks a build to load all of itself, write its version to a file, and end
NO_WINDOW: dict[str, Any] = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def version() -> str:
    try:
        return (Path(getattr(sys, "_MEIPASS", "")) / "version.txt").read_text("utf-8").strip()
    except OSError:
        return "0.0.0"  # (run from its code: never updates)


def number(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def place() -> Path | None:
    """The app itself, to be replaced: the .exe, or a Mac's .app. None if it can't be, such as when it's still in the
    disk image it came in, or in a folder that can't be written to."""
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    it = exe if sys.platform == "win32" else next((p for p in exe.parents if p.suffix == ".app"), None)
    if it is None or "/AppTranslocation/" in str(it) or str(it).startswith("/Volumes/") or not os.access(it.parent, os.W_OK):
        return None
    return it


def clean_env() -> dict[str, str]:
    """For starting another copy: without what PyInstaller tells its own."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))} | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}


class Updater:
    def __init__(self, folder: Path, page: str = PAGE) -> None:
        self.folder, self.page = folder / "update", page
        self.state = ""  # "", "downloading", "ready", or "by-hand" when there's one that can't be put in place
        self.newer = ""
        self.staged: Path | None = None
        self.refused = ""  # one that came down whole but doesn't open here: not worth fetching every hour
        self.lock = threading.Lock()

    def start(self) -> None:
        """Asks now and then, for as long as the app is open."""
        if version() == "0.0.0":
            return
        if it := place():
            clear(beside(it, "old"))
        ended = threading.Event()

        def often() -> None:
            wait = 3.0
            while not ended.wait(wait):
                try:
                    self.look()
                except Exception as exc:  # (offline, or GitHub is: the next time will do)
                    log.warning("No update: %r", exc)
                wait = EVERY

        threading.Thread(target=often, daemon=True).start()

    def _open(self, name: str) -> Any:
        ask = urllib.request.Request(f"{self.page}/download/{name}", headers={"User-Agent": "Doubles"})
        return urllib.request.urlopen(ask, timeout=30, context=ssl.create_default_context(cafile=certifi.where()))

    def look(self) -> None:
        with self._open(MANIFEST) as r:
            said = json.loads(r.read(100_000))
        new, about = str(said["version"]), said["files"][FILE]
        if number(new) <= number(self.newer or version()) or new == self.refused:
            return
        it = place()
        if it is None:
            self.state, self.newer = "by-hand", new
            return
        staged = beside(it, "new")
        before = self.state, self.newer
        self.state, self.newer = "downloading", new
        try:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder.mkdir(parents=True)
            got = self.folder / FILE
            self._fetch(got, int(about["size"]), str(about["sha256"]))
            with self.lock:  # (one that was waiting makes way only now, so closing can't put half of this in place)
                self.staged = None
            clear(staged)
            self.refused = new
            _unpack(got, staged)
            if hello(staged) != new:
                raise ValueError("The new version doesn't open")
        except BaseException:
            if self.staged:
                self.state, self.newer = before
            else:
                clear(staged)
                self.state = self.newer = ""  # (so the next look tries again)
            raise
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)
        with self.lock:
            self.staged, self.newer, self.state = staged, new, "ready"

    def _fetch(self, to: Path, size: int, sha256: str) -> None:
        h, left = hashlib.sha256(), size
        if not 0 < size < LARGEST:
            raise ValueError("Not a likely size")
        with self._open(FILE) as r, open(to, "xb") as out:
            while part := r.read(1 << 18):
                left -= len(part)
                if left < 0:
                    break
                h.update(part)
                out.write(part)
        if left or h.hexdigest() != sha256:
            raise ValueError("The download isn't whole")

    def finish(self, reopen: bool = False) -> bool:
        """Puts the new version in place, as the last thing this one does. The old one goes back if that fails."""
        with self.lock:
            return self._swap(reopen)

    def _swap(self, reopen: bool) -> bool:
        staged, self.staged = self.staged, None
        it = place()
        if not staged or not it or not staged.exists():
            return False
        old = beside(it, "old")
        clear(old)
        os.rename(it, old)  # (Windows lets a running program be renamed, though not deleted: that's for the next start)
        try:
            os.rename(staged, it)
        except OSError:
            os.rename(old, it)
            return False
        if sys.platform != "win32":
            clear(old)
        if reopen:
            subprocess.Popen([str(it)] if sys.platform == "win32" else ["/usr/bin/open", "-n", str(it)], env=clean_env(), close_fds=True)
        return True


def beside(it: Path, what: str) -> Path:
    return it.with_name(f".{it.stem}-{what}{it.suffix}")


def clear(p: Path) -> None:
    with contextlib.suppress(OSError):
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)


def _unpack(got: Path, to: Path) -> None:
    if sys.platform == "win32":
        shutil.copyfile(got, to)
        return
    at = tempfile.mkdtemp(prefix="doubles-")
    subprocess.run(["/usr/bin/hdiutil", "attach", str(got), "-nobrowse", "-readonly", "-quiet", "-mountpoint", at], check=True, timeout=180)
    try:
        subprocess.run(["/usr/bin/ditto", f"{at}/Doubles.app", str(to)], check=True, timeout=180)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", at, "-force", "-quiet"], check=False, timeout=60)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(to)], check=True, timeout=120)


def hello(it: Path) -> str:
    """The version a build says it is, once it has loaded all of itself."""
    exe = it if sys.platform == "win32" else it / "Contents/MacOS/Doubles"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        said = Path(d) / "hello.txt"
        subprocess.run([str(exe), HELLO, str(said)], env=clean_env(), check=True, timeout=180, **NO_WINDOW)
        return said.read_text("utf-8")
