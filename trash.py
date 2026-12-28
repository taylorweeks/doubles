"""Moving a file to the Recycle Bin or Trash, and never deleting it outright."""

from __future__ import annotations

import os
import subprocess
import sys

BIN = "Trash" if sys.platform == "darwin" else "Recycle Bin"

went: list[str] = []  # where a Mac put each one


class NotMoved(Exception):
    """Why a file was left where it is."""


def move(path: str) -> None:
    if sys.platform == "win32":
        _windows(path)
    elif sys.platform == "darwin":
        _mac(path)
    else:
        subprocess.run(["gio", "trash", "--", path], check=True, capture_output=True)
    if os.path.lexists(path):
        raise NotMoved(f"It couldn’t be moved to the {BIN}. It may be open in another app.")


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Op(ctypes.Structure):  # SHFILEOPSTRUCTW
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]  # fmt: skip

    DELETE, SILENT, NO_CONFIRM, UNDO, NO_ERROR_BOX, WARN_IF_GONE_FOR_GOOD = 3, 0x4, 0x10, 0x40, 0x400, 0x4000
    FIXED = 3

    def _windows(path: str) -> None:
        path = os.path.abspath(path)
        # Only a computer's own drives have a Recycle Bin. On others Windows would delete for good, so don't ask it to.
        root = os.path.splitdrive(path)[0] + "\\"
        if root.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(root) != FIXED:
            raise NotMoved("This drive has no Recycle Bin (network and USB drives usually don’t), so it was left alone.")
        if len(path) >= 260:
            raise NotMoved("Its folder path is too long for the Recycle Bin.")
        names = ctypes.create_unicode_buffer(path + "\0")  # (a list of names, ended by an empty one)
        op = _Op(wFunc=DELETE, pFrom=ctypes.addressof(names), fFlags=UNDO | SILENT | NO_CONFIRM | NO_ERROR_BOX | WARN_IF_GONE_FOR_GOOD)
        ctypes.windll.ole32.CoInitializeEx(None, 2)
        try:
            code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        finally:
            ctypes.windll.ole32.CoUninitialize()
        if code or op.fAnyOperationsAborted:
            raise NotMoved("Windows couldn’t move it to the Recycle Bin. It may be open in another app.")


def _mac(path: str) -> None:
    from Foundation import NSURL, NSFileManager  # pyright: ignore

    ok, where, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(path), None, None)
    if not ok:
        raise NotMoved(str(error.localizedDescription()) if error else "macOS couldn’t move it to the Trash.")
    went.append(str(where.path()) if where else "")
