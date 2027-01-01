"""The Doubles app: one window, drawn by the computer's own web view (Edge's on Windows, Safari's on a Mac), so nothing
else is downloaded. What it does is in app.py; its screens are in ui/. PyInstaller builds this file into Doubles.exe and
Doubles.dmg (.github/workflows/build.yml)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import webview

import home
import updates
from app import APP, App, bundled, data_folder, keep_log, serve

OPENS_SECONDS = 45.0


def say(text: str) -> None:
    """A plain message box, for when the window itself can't open."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, APP, 0x10)
    elif sys.platform == "darwin":
        subprocess.run(["osascript", "-e", "on run argv", "-e", 'display alert "Doubles" message (item 1 of argv)', "-e", "end run", text])


def web_view() -> None:
    """Windows 11 has Edge's web view, and so do most Windows 10 PCs. One that doesn't gets it from Microsoft, by itself."""
    if sys.platform != "win32":
        return
    import winreg

    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{key}"), (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{key}"), (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{key}")):
        try:
            with winreg.OpenKey(root, path) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return
        except OSError:
            pass
    setup = bundled("MicrosoftEdgeWebview2Setup.exe")
    if setup.exists():
        subprocess.run([str(setup), "/silent", "/install"], check=False, timeout=600, **updates.NO_WINDOW)


def leave(app: App) -> None:
    """The last thing the app does, however it's closed."""
    app.leave()
    try:
        app.updater.finish(app.reopen)
    finally:
        os._exit(0)  # (a photo still being read doesn't keep a closed app around)


def when_quit(then: Any) -> None:
    """Cmd+Q, Quit in the Dock and logging out end a Mac app on the spot: open_window never returns, so this is told."""
    if sys.platform != "darwin":
        return
    import AppKit
    import Foundation

    Foundation.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(AppKit.NSApplicationWillTerminateNotification, None, None, lambda _: then())


def open_window(app: App, address: str, work: Any = None, quiet: bool = False) -> None:
    window: Any = webview.create_window(APP, address, width=1240, height=840, min_size=(720, 520), background_color="#191b1c" if app.saved().get("theme") == "dark" else "#f6f7f7")
    shown = threading.Event()
    window.events.shown += lambda: shown.set()

    def pick() -> list[str]:
        return list(window.create_file_dialog(webview.FileDialog.FOLDER, allow_multiple=sys.platform != "win32") or [])

    app.pick = pick
    app.close = window.destroy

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
                say("Doubles couldn’t open its window." + (" It needs Microsoft Edge WebView2, which it couldn’t install by itself. Check your internet connection, then open Doubles again." if sys.platform == "win32" else ""))
            os._exit(1)

    threading.Thread(target=watch, daemon=True).start()
    when_quit(lambda: leave(app))
    try:
        webview.start(work, (window,) if work else None, gui="edgechromium" if sys.platform == "win32" else None, private_mode=False, storage_path=str(app.folder / "window"))
    except Exception as exc:
        if not quiet:
            say(f"Doubles couldn’t open its window: {exc}")
        raise


def main() -> None:
    if home.move_in():
        os._exit(0)
    if len(sys.argv) > 2 and sys.argv[1] == home.MOVED:
        threading.Thread(target=home.tidy, args=(Path(sys.argv[2]),), daemon=True).start()
    keep_log(data_folder())
    app = App()
    _, address = serve(app)
    web_view()
    app.updater.start()
    open_window(app, address)
    leave(app)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == updates.HELLO:  # (everything it needs was loaded to get here)
        Path(sys.argv[2]).write_text(updates.version(), "utf-8")
        sys.exit()
    if len(sys.argv) > 1 and sys.argv[1] == home.UNINSTALL:
        home.uninstall(data_folder())
        sys.exit()
    if len(sys.argv) > 3 and sys.argv[1] in ("--self-test", "--self-test-update", "--self-test-quit"):
        import selftest

        {"--self-test": selftest.self_test, "--self-test-update": selftest.update_test, "--self-test-quit": selftest.quit_test}[sys.argv[1]](Path(sys.argv[2]), Path(sys.argv[3]))
    main()
