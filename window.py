"""The Doubles app: one window, drawn by the computer's own web view (Edge's on Windows, Safari's on a Mac), so nothing
else is downloaded. What it does is in app.py; its screens are in ui/. PyInstaller builds this file into Doubles.exe and
Doubles.dmg (.github/workflows/build.yml)."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any

import webview

from app import APP, App, serve

OPENS_SECONDS = 45.0


def say(text: str) -> None:
    """A plain message box, for when the window itself can't open."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, APP, 0x10)
    elif sys.platform == "darwin":
        import subprocess

        subprocess.run(["osascript", "-e", "on run argv", "-e", 'display alert "Doubles" message (item 1 of argv)', "-e", "end run", text])


def open_window(app: App, address: str, work: Any = None, quiet: bool = False) -> None:
    window: Any = webview.create_window(APP, address, width=1240, height=840, min_size=(720, 520), background_color="#191b1c" if app.saved().get("theme") == "dark" else "#f6f7f7")
    shown = threading.Event()
    window.events.shown += lambda: shown.set()

    def pick() -> list[str]:
        return list(window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=sys.platform != "win32") or [])

    app.pick = pick

    def drop(e: dict[str, Any]) -> None:  # only the app side is told where a dragged folder really is
        with app.lock:
            app.dropped += [f["pywebviewFullPath"] for f in e.get("dataTransfer", {}).get("files", []) if f.get("pywebviewFullPath")]

    def loaded() -> None:
        from webview.dom import DOMEventHandler

        window.dom.document.events.drop += DOMEventHandler(drop, prevent_default=True)

    window.events.loaded += loaded

    def watch() -> None:
        if not shown.wait(OPENS_SECONDS):
            if not quiet:
                say("Doubles couldn’t open its window." + (" It needs Microsoft Edge WebView2, a free download from Microsoft." if sys.platform == "win32" else ""))
            os._exit(1)

    threading.Thread(target=watch, daemon=True).start()
    try:
        webview.start(work, (window,) if work else None, gui="edgechromium" if sys.platform == "win32" else None, private_mode=False, storage_path=str(app.folder / "window"))
    except Exception as exc:
        if not quiet:
            say(f"Doubles couldn’t open its window: {exc}")
        raise


def main() -> None:
    app = App()
    _, address = serve(app)
    open_window(app, address)
    app.cancel()
    os._exit(0)  # (a photo still being read doesn't keep a closed app around)


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] == "--self-test":
        from selftest import self_test

        self_test(Path(sys.argv[2]), Path(sys.argv[3]))
    main()
