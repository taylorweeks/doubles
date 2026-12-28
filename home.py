"""Doubles putting itself where apps belong, the first time it's opened from a download: into Applications on a Mac, into
the person's programs folder on Windows, with shortcuts and a way to uninstall. It then opens from there."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import updates

MOVED, UNINSTALL = "--moved-from", "--uninstall"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Doubles"


def _here() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    return exe if sys.platform == "win32" else next((p for p in exe.parents if p.suffix == ".app"), None)


def _belongs() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Doubles" / "Doubles.exe"
    everyones = Path("/Applications")
    return (everyones if os.access(everyones, os.W_OK) else Path.home() / "Applications") / "Doubles.app"


def _just_downloaded(it: Path) -> bool:
    """Only a fresh download moves: an app someone has put somewhere themselves stays there."""
    if sys.platform == "win32":
        return any(it.is_relative_to(p) for p in (Path.home() / "Downloads", Path(os.environ.get("TEMP", "C:/none")).resolve()))
    return str(it).startswith("/Volumes/") or "/AppTranslocation/" in str(it) or it.is_relative_to(Path.home() / "Downloads")


def move_in() -> bool:
    """True if it has moved, and the one in place has been opened instead of this one."""
    it, there = _here(), _belongs()
    if it is None or it == there or not _just_downloaded(it):
        return False
    fresh = updates.beside(there, "new")
    old = updates.beside(there, "old")
    try:
        there.parent.mkdir(parents=True, exist_ok=True)
        updates.clear(fresh)
        if sys.platform == "win32":
            shutil.copyfile(it, fresh)  # (only what's in it: not the mark that it was downloaded, already agreed to)
        else:
            subprocess.run(["/usr/bin/ditto", str(it), str(fresh)], check=True, timeout=180)
            subprocess.run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(fresh)], check=False, timeout=60)
        updates.clear(old)
        if there.exists():
            there.rename(old)
        try:
            fresh.rename(there)
        except OSError:
            if old.exists():
                old.rename(there)
            raise
        updates.clear(old)
        if sys.platform == "win32":
            _tell_windows(there)
            subprocess.Popen([str(there), MOVED, str(it)], env=updates.clean_env(), close_fds=True)
        else:
            subprocess.run(["/usr/bin/open", "-n", str(there)], env=updates.clean_env(), check=True, timeout=60)
            # and the disk image it came in is put away, once this one has let go of it
            if not it.is_relative_to(Path.home()):
                subprocess.Popen(["/bin/sh", "-c", 'sleep 3; [ -d "/Volumes/Doubles/Doubles.app" ] && hdiutil detach "/Volumes/Doubles" -quiet'], start_new_session=True)
        return True
    except (OSError, subprocess.SubprocessError):
        updates.clear(fresh)
        return False  # (it simply opens from where it is)


def tidy(download: Path) -> None:
    """The download it moved out of isn't needed any more. The one that was opened from it is still ending."""
    if not _just_downloaded(download) or download.suffix != ".exe" or download == _here():
        return
    for _ in range(40):
        with contextlib.suppress(OSError):
            download.unlink(missing_ok=True)
            return
        time.sleep(0.5)


def _shortcuts() -> list[Path]:
    import ctypes

    out = []
    for folder in (0x02, 0x10):  # the Start menu's programs, and the desktop (wherever OneDrive has put it)
        room = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, folder, None, 0, room) == 0:  # type: ignore[attr-defined]
            out.append(Path(room.value) / "Doubles.lnk")
    return out


def _tell_windows(there: Path) -> None:
    import winreg

    ask = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DOUBLES_LINK);$s.TargetPath=$env:DOUBLES_APP;$s.Save()"
    for link in _shortcuts():
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ask], check=False, timeout=60, **updates.NO_WINDOW,
                       env=updates.clean_env() | {"DOUBLES_LINK": str(link), "DOUBLES_APP": str(there)})  # fmt: skip
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as k:  # type: ignore[attr-defined]
        for name, value in {"DisplayName": "Doubles", "DisplayIcon": str(there), "Publisher": "Doubles", "DisplayVersion": updates.version(),
                            "UninstallString": f'"{there}" {UNINSTALL}'}.items():  # fmt: skip
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)  # type: ignore[attr-defined]


def uninstall(data: Path) -> None:
    """From Windows' own list of apps. Only Doubles goes: its program, shortcuts and what it remembered of its scans."""
    import winreg

    for link in _shortcuts():
        link.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)  # type: ignore[attr-defined]
    if data.name == "Doubles":
        shutil.rmtree(data, ignore_errors=True)
    there = _belongs()
    if _here() == there:  # a program can't delete itself while it runs
        again = f'ping -n 4 127.0.0.1 >nul & rmdir /s /q "{there.parent}"'
        subprocess.Popen(f"cmd /c {again} & {again} & {again}", cwd=os.environ["SystemRoot"], **updates.NO_WINDOW)
