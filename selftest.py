"""The built app checked on the machine that builds it (build.yml): its real window opens, and in it a folder of made-up
photos and videos is scanned, looked over and cleaned up, down to finding the removed files in the Recycle Bin or Trash.
Usage: Doubles --self-test <empty folder> <report.json>"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import av
import numpy as np
from PIL import Image, ImageFilter

import media  # noqa: F401  (teaches Pillow to write HEIC)
import trash

MARK = f"doublestest{os.getpid()}"  # in the removed files' names, so they're recognised in the Trash


def scene(seed: int, w: int = 1600, h: int = 1200) -> Image.Image:
    rng = np.random.default_rng(seed)
    a = np.asarray(Image.fromarray(rng.integers(0, 256, (9, 12, 3), np.uint8)).resize((w, h), Image.Resampling.BICUBIC)).copy()
    for _ in range(14):
        x, y, s = rng.integers(0, w - 200), rng.integers(0, h - 200), rng.integers(60, 200)
        a[y : y + s, x : x + s] = rng.integers(0, 256, 3)
    return Image.fromarray(a).filter(ImageFilter.GaussianBlur(1))


def film(path: Path, seed: int, size: tuple[int, int], rate: int, bits: int) -> None:
    wide = scene(seed, 1600, 720)
    with av.open(str(path), "w") as box:
        s = box.add_stream("libx264" if "libx264" in av.codecs_available else "mpeg4", rate=rate)
        s.width, s.height, s.pix_fmt, s.bit_rate = *size, "yuv420p", bits
        for i in range(rate * 6):
            x = round(i / rate * 50)
            f = av.VideoFrame.from_image(wide.crop((x, 0, x + 1280, 720)).resize(size, Image.Resampling.BILINEAR))
            box.mux(s.encode(f))
        box.mux(s.encode(None))


def make(lib: Path) -> None:
    (lib / "Old backup").mkdir(parents=True)
    a, b = scene(1), scene(2)
    a.save(lib / "IMG_1.jpg", quality=93)
    shutil.copy2(lib / "IMG_1.jpg", lib / "Old backup" / f"IMG_1 {MARK} é 日本.jpg")
    a.resize((800, 600)).save(lib / f"small {MARK}.webp", quality=70)
    exif = Image.Exif()
    exif[271] = "Apple"  # (a camera's own photo is kept over a converted copy)
    b.save(lib / "IMG_2.heic", quality=80, exif=exif)
    b.save(lib / f"IMG_2 {MARK}.png")
    c = scene(3)
    c.save(lib / "IMG_3.jpg", quality=92)
    c.crop((200, 150, 1300, 1000)).save(lib / "IMG_3 cropped.jpg", quality=85)
    film(lib / "clip.mp4", 5, (1280, 720), 30, 6_000_000)
    film(lib / f"clip {MARK}.mov", 5, (640, 360), 24, 1_500_000)
    film(lib / "other.mp4", 6, (640, 360), 30, 1_500_000)


def in_bin(lib: Path) -> int:
    """How many of the removed files are in the Recycle Bin (named inside its $I files) or the Trash."""
    if sys.platform == "win32":
        n = 0
        for i in Path(lib.resolve().drive + "\\$Recycle.Bin").glob("*/$I*"):  # (each drive has its own)
            try:
                n += MARK.encode("utf-16-le") in i.read_bytes() and i.with_name("$R" + i.name[2:]).stat().st_size > 0  # (the file itself)
            except OSError:
                pass
        return n
    if sys.platform == "darwin":  # (an app may not list the Trash, but it's told where each file went)
        return sum(MARK in p and "/.Trash" in p for p in trash.went)
    return sum(MARK in n for n in os.listdir(Path.home() / ".local/share/Trash/files"))


def steps(window: Any, lib: Path, out: Path, found: dict[str, Any]) -> None:
    """Fills in `found` as it goes, so a step that fails doesn't hide the ones before it."""

    def wait(script: str, seconds: float = 60) -> Any:
        end = time.time() + seconds
        while time.time() < end:
            try:
                if got := window.evaluate_js(script):
                    return got
            except Exception as exc:
                found["last_error"] = str(exc)[:300]
            time.sleep(0.3)
        raise TimeoutError(script)

    def shot(name: str) -> None:
        try:
            if sys.platform == "win32":
                from PIL import ImageGrab

                ImageGrab.grab().save(out.with_name(name + ".png"))
            elif sys.platform == "darwin":
                os.system(f"/usr/sbin/screencapture -x '{out.with_name(name + '.png')}'")
        except Exception as exc:
            found["no_picture"] = str(exc)

    found["opens"] = bool(wait("document.querySelectorAll('#folders li').length === 1 && !document.getElementById('scan').disabled"))
    found["browser"] = window.evaluate_js("navigator.userAgent")
    shot("1-start")
    window.evaluate_js("document.getElementById('scan').click()")
    eager = "document.querySelectorAll('#list img').forEach((i) => { if (!i.src) i.src = i.dataset.src; })"  # (without waiting for a scroll)
    drawn = "[...document.querySelectorAll('#list img')].every((i) => i.complete && i.naturalWidth > 0)"
    wait("document.querySelectorAll('.card').length > 0", 120)
    window.evaluate_js(eager)
    wait(drawn)
    found["cards"] = window.evaluate_js("document.querySelectorAll('.card').length")
    found["groups"], notes, seen = [], [], 0
    for n in range(found["cards"]):  # each opened in turn, as a list and then as a grid
        if n == 2:
            window.evaluate_js("document.querySelector('[data-view=list]').click()")
            found["list"] = window.evaluate_js("document.getElementById('list').className")
            shot("2-list")
            window.evaluate_js("document.querySelector('[data-view=grid]').click()")
        window.evaluate_js(f"document.querySelectorAll('.cover')[{n}].click()")
        window.evaluate_js(eager)
        wait("document.querySelectorAll('.group').length === 1 && " + drawn)
        one = json.loads(window.evaluate_js("JSON.stringify([document.querySelector('.group .free').textContent, [...document.querySelectorAll('.group .name')].map((n) => n.title), [...document.querySelectorAll('.group .what')].map((n) => n.textContent)])"))
        found["groups"].append([one[0], *one[1]])
        notes += one[2]
        seen += len(one[1])
    found["previews"], found["notes"] = seen, "; ".join(notes)
    found["marked_first"] = window.evaluate_js("document.getElementById('tray-text').textContent")
    shot("2-results")
    # every copy marked in one click, with or without the changed ones; the same click again takes the marks away
    tray = "document.getElementById('tray').hidden ? '' : document.getElementById('tray-text').textContent"
    found["picks"] = []
    for pick in ("changed", "exact", "exact", "each", "copies"):
        if pick == "each":  # "Keep only the best" in every group: all the others go, the cropped one too
            found["one_stays"] = True
            for n in range(found["cards"]):
                window.evaluate_js(f"document.querySelectorAll('.cover')[{n}].click(); document.querySelectorAll('.group .mark').forEach((x) => x.click())")
                found["one_stays"] &= bool(window.evaluate_js("document.querySelectorAll('.group .shot:not(.out)').length === 1"))  # (with every one of them crossed out)
                window.evaluate_js("[...document.querySelectorAll('.group header button')].find((b) => b.textContent === 'Keep only the best').click()")
            found["picks"].append(window.evaluate_js(tray).split(" ")[0])
            continue
        window.evaluate_js(f"document.querySelector('[data-pick={pick}]').click()")
        found["picks"].append(window.evaluate_js(tray).split(" ")[0])
    # a video plays right there, and can be skipped about in
    window.evaluate_js("openGroup(groups.find((g) => g.kind === 'video')); document.querySelector('.shot .frame').click(); document.querySelector('.play').click()")
    try:
        wait("document.querySelector('.pic video').currentTime > 0.3 && document.querySelector('.pic video').videoWidth === 1280", 20)
        window.evaluate_js("document.querySelector('.pic video').currentTime = 4")
        found["plays"] = wait("document.querySelector('.pic video').currentTime > 4.2", 20)
    except TimeoutError:
        found["plays"] = window.evaluate_js("document.getElementById('v-words').textContent || JSON.stringify([...document.querySelectorAll('.pic video')].map((v) => [v.currentTime, v.videoWidth, v.readyState, v.networkState, v.error && v.error.message]))")
    shot("3-video")
    window.evaluate_js("document.getElementById('v-close').click(); openGroup(null)")
    window.evaluate_js("document.querySelectorAll('.cover')[0].click(); document.querySelector('.shot .frame').click()")
    found["one_large"] = wait("document.getElementById('va').naturalWidth > 0 && document.getElementById('second').hidden")
    window.evaluate_js("document.querySelectorAll('#v-strip button')[1].click()")
    wait("document.getElementById('va').naturalWidth > 0 && document.getElementById('vb').naturalWidth > 0")
    window.evaluate_js("document.getElementById('v-diff').click()")
    found["difference"] = wait("document.getElementById('v-words').textContent.endsWith('.') && document.getElementById('v-words').textContent")
    shot("3-compare")
    window.evaluate_js("document.getElementById('theme').click()")
    found["theme"] = wait("document.documentElement.dataset.theme")
    before = sorted(p.name for p in lib.rglob("*.*"))
    window.evaluate_js("document.getElementById('v-close').click(); document.getElementById('remove').click()")
    time.sleep(1)
    found["asks_first"] = sorted(p.name for p in lib.rglob("*.*")) == before
    shot("4-confirm")
    window.evaluate_js("document.getElementById('confirm-yes').click()")
    wait("document.getElementById('done').open")
    found["said"] = window.evaluate_js("document.getElementById('done').innerText")
    shot("5-done")
    found["left"] = sorted(p.name for p in lib.rglob("*.*"))
    found["in_bin"] = in_bin(lib)


KEPT = ["IMG_1.jpg", "IMG_2.heic", "IMG_3 cropped.jpg", "IMG_3.jpg", "clip.mp4", "other.mp4"]
PICKS = ["5", "1", "", "5", "4"]  # how many files each choice marks


def self_test(folder: Path, out: Path) -> None:
    from app import App, serve
    from window import open_window

    lib = folder / "library"
    os.environ["DOUBLES_DATA"] = str(folder / "data")
    make(lib)
    app = App()
    app.settings.write_text(json.dumps({"folders": [str(lib)], "mode": "deep"}), "utf-8")
    _, address = serve(app)

    def work(window: Any) -> None:
        r: dict[str, Any] = {"passed": False}
        try:
            steps(window, lib, out, r)
            r["passed"] = r["left"] == KEPT and r["in_bin"] == 4 and len(r["groups"]) == r["cards"] == 4 and r["list"] == "list" and r["previews"] == 9 and "Cropped" in r["notes"].split("; ") and r["picks"] == PICKS and r["one_stays"] and r["plays"] is True and r["one_large"] and r["theme"] in ("light", "dark") and r["asks_first"]
        except BaseException as exc:
            r["error"] = repr(exc)
            r["seen"] = window.evaluate_js("JSON.stringify([document.body.innerText.slice(0, 600), [...document.querySelectorAll('img')].map((i) => [i.src.split('/').slice(-2).join('/'), i.complete, i.naturalWidth])])")
        out.write_text(json.dumps(r, indent=1, ensure_ascii=False), "utf-8")
        os._exit(0 if r["passed"] else 1)

    open_window(app, address, work, quiet=True)


def quit_test(folder: Path, out: Path) -> None:
    """Cmd+Q on a Mac, with a new version waiting: it should be put in place. This process ends there, so whether it was
    is for build.yml to see. The report only says how far it got."""
    import subprocess

    import AppKit
    from PyObjCTools import AppHelper

    import updates
    from app import App, serve
    from window import open_window

    os.environ["DOUBLES_DATA"] = str(folder / "data")
    it = updates.place()
    assert it
    staged = updates.beside(it, "new")
    subprocess.run(["/usr/bin/ditto", str(it), str(staged)], check=True)
    app = App()
    app.updater.staged, app.updater.state = staged, "ready"
    _, address = serve(app)

    def press() -> None:
        key = AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            AppKit.NSEventTypeKeyDown, (0, 0), AppKit.NSEventModifierFlagCommand, 0, 0, None, "q", "q", False, 12)  # fmt: skip
        out.write_text("Cmd+Q pressed", "utf-8")
        if not AppKit.NSApp.mainMenu().performKeyEquivalent_(key):
            out.write_text("Nothing in the menu answers to Cmd+Q", "utf-8")

    def work(window: Any) -> None:
        time.sleep(3)
        AppHelper.callAfter(press)
        time.sleep(30)
        os._exit(1)

    open_window(app, address, work, quiet=True)
    out.write_text("The window closed, but the app wasn't quit", "utf-8")
    os._exit(1)


def update_test(files: Path, out: Path) -> None:
    """A real update of the built app that's running: from a folder served on this computer, as if it were GitHub, holding
    the download and an update.json. Broken downloads must be refused, and what's in place left alone."""
    import functools
    import http.server
    import threading

    import updates

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def translate_path(self, path: str) -> str:
            return super().translate_path(path.removeprefix("/download"))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(files)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    r: dict[str, Any] = {"passed": False, "place": str(updates.place()), "version": updates.version()}
    page = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        told = json.loads((files / updates.MANIFEST).read_text("utf-8"))
        it, mine = updates.place(), updates.version
        assert it
        updates.version = lambda: "0.0.1"  # (as if this were an old one)
        about = told["files"][updates.FILE]
        for wrong in ({"sha256": "0" * 64}, {"size": about["size"] - 1}):
            (files / updates.MANIFEST).write_text(json.dumps({**told, "files": {updates.FILE: about | wrong}}), "utf-8")
            u = updates.Updater(files / "work", page)
            try:
                u.look()
                raise SystemExit("took a broken download")
            except ValueError:
                assert not u.state and not u.newer and not u.finish()
        (files / updates.MANIFEST).write_text(json.dumps(told), "utf-8")
        u = updates.Updater(files / "work", page)
        u.look()
        updates.version = mine
        r |= {"state": u.state, "newer": u.newer, "swapped": u.finish(), "opens": updates.hello(it)}
        r["passed"] = r["state"] == "ready" and r["swapped"] and r["opens"] == told["version"]
    except BaseException as exc:
        r["error"] = repr(exc)
    out.write_text(json.dumps(r, indent=1), "utf-8")
    os._exit(0 if r["passed"] else 1)
