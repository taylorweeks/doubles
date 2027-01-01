"""What the app does, served to its own window. The screens (ui/) ask over 127.0.0.1, at an address with a secret in it
that's new each start, so no other page or program can use it."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import details
import differ
import files
import media
import trash
import updates
from scanner import Memory, Scan

APP = "Doubles"
SMALL, LARGE = 420, 1800  # how big previews are, in pixels


log = logging.getLogger(__name__)


def keep_log(folder: Path) -> None:
    """What goes wrong is written to log.txt, on this computer only, and never more than a megabyte of it."""
    folder.mkdir(parents=True, exist_ok=True)
    to = RotatingFileHandler(folder / "log.txt", maxBytes=500_000, backupCount=1, encoding="utf-8", delay=True)
    logging.basicConfig(level=logging.WARNING, handlers=[to], format=f"%(asctime)s {updates.version()} %(name)s: %(message)s")
    threading.excepthook = lambda a: log.error("In %s", a.thread, exc_info=(a.exc_type, a.exc_value or a.exc_type(), a.exc_traceback))


def bundled(name: str) -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / name


def data_folder() -> Path:
    if own := os.environ.get("DOUBLES_DATA"):
        return Path(own)
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / APP
    return home / "Library/Application Support" / APP if sys.platform == "darwin" else home / ".local/share/doubles"


class App:
    def __init__(self) -> None:
        self.folder = data_folder()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.settings = self.folder / "settings.json"
        self.pick: Callable[[], list[str]] = list  # window.py's folder chooser
        self.updater = updates.Updater(self.folder)
        self.close: Callable[[], None] = lambda: None  # closes the window (window.py)
        self.reopen = False
        self.job: dict[str, Any] = {"id": 0, "progress": None, "done": True}
        self.cancelled = threading.Event()
        self.groups: dict[str, dict[str, Any]] = {}  # what the last scan found; nothing else can ever be removed
        self.files: dict[str, dict[str, Any]] = {}
        self.dropped: list[str] = []
        self.lock = threading.Lock()
        self.previews = {SMALL: files.Recent(500), LARGE: files.Recent(24)}
        self.moving, self.leaving = threading.Lock(), False  # (see leave and one_move)
        self.drawing = threading.Semaphore(max(2, min(6, os.cpu_count() or 4)))

    # ---- choosing ----
    def saved(self) -> dict[str, Any]:
        try:
            return dict(json.loads(self.settings.read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            return {}

    def save(self, **new: Any) -> None:
        fresh = self.settings.with_suffix(".new")
        with self.lock:
            try:
                fresh.write_text(json.dumps(self.saved() | new), "utf-8")
                fresh.replace(self.settings)
            except OSError as exc:  # (a full disk, say: no reason not to scan)
                log.warning("Settings not saved: %s", exc)

    def set_view(self, view: str) -> None:
        self.save(view="list" if view == "list" else "grid")

    def update(self) -> dict[str, str]:
        return {"newer": self.updater.newer, "state": self.updater.state}

    def use_update(self) -> None:
        """Closes the app and opens the new version; or the page it's on, if it can't put itself in place."""
        if self.updater.state == "ready":
            self.reopen = True
            self.close()
        elif self.updater.state == "by-hand":
            webbrowser.open(updates.PAGE)

    def set_theme(self, theme: str) -> None:
        self.save(theme=theme if theme in ("light", "dark") else "")

    def start_info(self) -> dict[str, Any]:
        saved = self.saved()
        home = Path.home()
        usual = [("Pictures", "Pictures"), ("Videos", "Movies" if sys.platform == "darwin" else "Videos"), ("Downloads", "Downloads"), ("Desktop", "Desktop")]
        return {"platform": sys.platform, "folders": self.check_folders(saved.get("folders", [])), "mode": saved.get("mode", "similar"), "theme": saved.get("theme", ""), "view": "list" if saved.get("view") == "list" else "grid",
                "usual": [{"label": label, "path": str(home / name)} for label, name in usual if (home / name).is_dir()]}  # fmt: skip

    def check_folders(self, names: list[str]) -> list[str]:
        return list(dict.fromkeys(os.path.abspath(n) for n in names if isinstance(n, str) and os.path.isabs(n) and os.path.isdir(n)))

    def pick_folders(self) -> list[str]:
        return self.pick()

    def take_dropped(self) -> list[str]:
        with self.lock:
            got, self.dropped = self.dropped, []
        return got

    # ---- long jobs: started, then asked about, so nothing waits on one request ----
    def _begin(self, work: Callable[[], Any]) -> int:
        with self.lock:
            if not self.job["done"]:
                raise RuntimeError("Doubles is still busy with the last thing you asked for.")
            job = self.job = {"id": self.job["id"] + 1, "progress": None, "done": False, "result": None, "error": None}

        def run() -> None:
            try:
                job["result"] = work()
            except files.Cancelled:
                pass
            except Exception as exc:
                log.exception("A job failed")
                job["error"] = f"Something went wrong: {exc}"
            job["done"] = True

        threading.Thread(target=run, daemon=True).start()
        return job["id"]

    def look_in(self, job: int) -> dict[str, Any]:
        now = self.job
        if now["id"] != job:
            return {"done": True, "result": None, "error": None}
        return dict(now) if now["done"] else {"done": False, "progress": now["progress"]}

    def scan(self, folders: list[str], mode: str) -> int:
        roots = self.check_folders(folders)
        if not roots:
            raise ValueError("Those folders can’t be found any more.")
        if mode not in ("exact", "similar", "deep"):
            raise ValueError("Unknown kind of scan")
        self.save(folders=roots, mode=mode)
        self.cancelled = cancelled = threading.Event()

        def work() -> dict[str, Any]:
            with awake(), closing(Memory(self.folder / "fingerprints.db")) as memory:
                r = Scan(memory, lambda **p: self.job.update(progress=p), cancelled).run(roots, mode)
            self.groups = {g["id"]: g for g in r["groups"]}
            self.files = {f["id"]: f | {"group": g["id"]} for g in r["groups"] for f in g["files"]}
            return r

        return self._begin(work)

    def cancel(self) -> None:
        self.cancelled.set()

    def leave(self) -> None:
        """Before the app closes: a scan stops, and so does moving files, but never in the middle of one."""
        self.cancel()
        self.leaving = True
        self.moving.acquire(timeout=20)

    @contextmanager
    def one_move(self) -> Iterator[None]:
        with self.moving:
            if self.leaving:
                raise files.Cancelled
            yield

    def _rescues(self, ids: list[str]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(kept, going) pairs: photos being kept without the date or place that a plain copy going has."""
        chosen, out = set(ids), []
        for gid in dict.fromkeys(self.files[i]["group"] for i in ids if i in self.files):
            plain = [f for f in self.groups[gid]["files"] if not f["note"] and f["kind"] == "photo"]
            going, kept = [f for f in plain if f["id"] in chosen], [f for f in plain if f["id"] not in chosen]
            if not kept or not going or not details.can(kept[0]):
                continue
            lacks = [(len(details.missing(kept[0], g)), g) for g in going]
            # (only when no copy that's staying knows it either)
            lacks = [(n, g) for n, g in lacks if any(not any(k.get(key) for k in kept) and g.get(key) for key in ("dated", "placed"))]
            if lacks:
                out.append((kept[0], max(lacks, key=lambda x: x[0])[1]))
        return out

    def rescuable(self, ids: list[str]) -> int:
        return len(self._rescues(ids))

    def remove(self, ids: list[str], rescue: bool = False) -> int:
        chosen = {i for i in ids if i in self.files}
        return self._begin(lambda: self._remove(chosen, rescue))

    def _remove(self, chosen: set[str], rescue: bool) -> dict[str, Any]:
        moved, failed, freed, done, rescued = [], [], 0, 0, 0
        for kept, going in self._rescues(sorted(chosen)) if rescue else []:
            try:
                if not (files.unchanged(kept["path"], kept["size"], kept["mtime"]) and files.unchanged(going["path"], going["size"], going["mtime"])):
                    raise ValueError("It changed since the scan")
                with self.one_move():
                    details.rescue(kept["path"], going["path"])
                st = os.stat(kept["path"])
                kept |= {"size": st.st_size, "mtime": st.st_mtime_ns, "dated": True, "placed": kept["placed"] or going["placed"]}
                rescued += 1
            except files.Cancelled:
                raise
            except Exception as exc:
                # what only it knows would be lost, so it stays
                log.warning("Date or place not copied to %s: %r", kept["path"], exc)
                failed.append({"id": going["id"], "name": going["name"], "why": "Its date or place couldn’t be copied over, so it was left alone."})
                chosen = chosen - {going["id"]}
        for gid in dict.fromkeys(self.files[i]["group"] for i in sorted(chosen)):
            g = self.groups[gid]
            # Look at the disk again right before removing: at least one copy must still be there, untouched.
            staying = [f["path"] for f in g["files"] if f["id"] not in chosen and files.unchanged(f["path"], f["size"], f["mtime"])]
            for f in [f for f in g["files"] if f["id"] in chosen]:
                why = ""
                if not staying:
                    why = "The copy you’re keeping has moved or changed since the scan, so this one was left alone."
                elif not files.unchanged(f["path"], f["size"], f["mtime"]):
                    why = "This file has moved or changed since the scan."
                elif any(files.one_file(f["path"], s) for s in staying):
                    why = "This is the very file you’re keeping, seen through another folder."
                else:
                    try:
                        with self.one_move():
                            trash.move(f["path"])
                    except files.Cancelled:
                        raise
                    except trash.NotMoved as exc:
                        why = str(exc)
                    except Exception as exc:
                        why = f"It couldn’t be moved to the {trash.BIN} ({exc})."
                if why:
                    failed.append({"id": f["id"], "name": f["name"], "why": why})
                else:
                    moved.append(f["id"])
                    freed += f["size"]
                    self.files.pop(f["id"])
                done += 1
                self.job["progress"] = {"done": done, "total": len(chosen)}
            g["files"] = [f for f in g["files"] if f["id"] in self.files]
        return {"moved": moved, "failed": failed, "freed": freed, "rescued": rescued}

    # ---- one file ----
    def reveal(self, file: str) -> None:
        path = self.files[file]["path"]
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{path}"')  # (a path can't hold a quote on Windows)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])

    def open(self, file: str) -> None:
        path = self.files[file]["path"]
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])

    def preview(self, file: str, side: int) -> bytes:
        f = self.files[file]

        def draw() -> bytes:
            with self.drawing:
                return media.preview(f["path"], f["kind"], f["dur"], side)

        return self.previews[side]((f["path"], f["mtime"]), draw)

    def differ(self, a: str, b: str) -> dict[str, str]:
        with self.drawing:
            picture, words = differ.show(self.files[a], self.files[b])
        return {"picture": "data:image/jpeg;base64," + base64.b64encode(picture).decode(), "words": words}


class awake:
    """The computer doesn't go to sleep in the middle of a scan."""

    def __enter__(self) -> None:
        self.keeper = None
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # (this thread's, until it says otherwise)
        elif sys.platform == "darwin":
            self.keeper = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])

    def __exit__(self, *_: object) -> None:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        if self.keeper:
            self.keeper.terminate()


ASKED = {"start_info", "check_folders", "pick_folders", "take_dropped", "look_in", "scan", "cancel", "remove", "reveal", "open", "differ", "rescuable", "set_theme", "set_view", "update", "use_update"}
# ('unsafe-eval' is how pywebview talks to the page; only the app's own scripts ever load)
POLICY = "default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'"


def serve(app: App) -> tuple[ThreadingHTTPServer, str]:
    """Starts the app's own server. Returns it and the address of the first screen."""
    secret = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def begin(self, code: int, kind: str, size: int, **more: str) -> None:
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(size), "Cache-Control": "no-store", "Content-Security-Policy": POLICY,
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", **more}.items():  # fmt: skip
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()

        def answer(self, code: int, body: bytes, kind: str) -> None:
            self.begin(code, kind, len(body))
            self.wfile.write(body)

        def asked(self) -> list[str] | None:
            parts = self.path.split("?")[0].split("/")[1:]
            if len(parts) < 2 or not secrets.compare_digest(parts[0].encode(), secret.encode()):
                self.close_connection = True
                self.answer(404, b"", "text/plain")
                return None
            return parts[1:]

        def film(self, path: str) -> None:
            """A video, or the part of it that's asked for: a player reads it in pieces, and skips about in it."""
            size = os.path.getsize(path)
            first, last = 0, size - 1
            kind = {".mov": "video/quicktime", ".webm": "video/webm"}.get(os.path.splitext(path)[1].lower(), "video/mp4")
            part = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if part and any(part.groups()):
                a, b = part.groups()
                first, last = (int(a), min(int(b or last), last)) if a else (max(0, size - int(b)), last)
                if first > last:
                    return self.begin(416, kind, 0, Content_Range=f"bytes */{size}")
                self.begin(206, kind, last - first + 1, Accept_Ranges="bytes", Content_Range=f"bytes {first}-{last}/{size}")
            else:
                self.begin(200, kind, size, Accept_Ranges="bytes")
            while first <= last:
                try:
                    with open(path, "rb") as f:  # (not held open while paused, or Windows couldn't move it to the Recycle Bin)
                        f.seek(first)
                        got = f.read(min(1 << 20, last - first + 1))
                except OSError:
                    got = b""
                if not got:  # (it's gone, or shorter than it was)
                    self.close_connection = True
                    return
                self.wfile.write(got)
                first += len(got)

        def do_GET(self) -> None:
            if not (p := self.asked()):
                return
            try:
                if p[0] in ("small", "large"):
                    return self.answer(200, app.preview(p[1], SMALL if p[0] == "small" else LARGE), "image/jpeg")
                if p[0] == "film" and app.files[p[1]]["kind"] == "video":
                    return self.film(app.files[p[1]]["path"])
                if len(p) == 1 and p[0] in SCREENS:
                    kind = "font/woff2" if p[0].endswith("woff2") else mimetypes.guess_type(p[0])[0] or ""
                    kind = "text/javascript" if p[0].endswith(".js") else kind  # (some PCs' settings get this one wrong)
                    body = (bundled("ui") / p[0]).read_bytes()
                    if p[0] == "index.html" and (theme := app.saved().get("theme")) in ("light", "dark"):
                        body = body.replace(b"<html ", f'<html data-theme="{theme}" '.encode(), 1)  # (so it never flashes the other)
                    return self.answer(200, body, kind)
            except ConnectionError:
                raise
            except Exception as exc:
                log.warning("No %s: %r", "/".join(p), exc)
            self.answer(404, b"", "text/plain")

        def do_POST(self) -> None:
            if not (p := self.asked()):
                return
            sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"[]")
            try:
                if p[0] not in ASKED:
                    raise ValueError("Unknown request")
                said = {"ok": getattr(app, p[0])(*sent)}
            except Exception as exc:
                log.warning("%s: %r", p[0], exc)
                said = {"error": str(exc)}
            self.answer(200, json.dumps(said).encode(), "application/json")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request: Any, client_address: Any) -> None:
            pass  # (the window closing mid-answer)

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/{secret}/index.html"


SCREENS = {"index.html", "style.css", "app.js", "archivo.woff2"}
