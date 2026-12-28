"""What the app does, served to its own window. The screens (ui/) ask over 127.0.0.1, at an address with a secret in it
that's new each start, so no other page or program can use it. Doubles itself never contacts anything else."""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import files
import media
import trash
from scanner import Memory, Scan

APP = "Doubles"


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
        self.pick: Callable[[], list[str]] = lambda: []  # window.py's folder chooser
        self.job: dict[str, Any] = {"id": 0, "progress": None, "done": True}
        self.cancelled = threading.Event()
        self.groups: dict[str, dict[str, Any]] = {}  # what the last scan found; nothing else can ever be removed
        self.files: dict[str, dict[str, Any]] = {}
        self.dropped: list[str] = []
        self.lock = threading.Lock()
        self.previews: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
        self.drawing = threading.Semaphore(max(2, min(6, os.cpu_count() or 4)))

    # ---- choosing ----
    def start_info(self) -> dict[str, Any]:
        try:
            saved = json.loads(self.settings.read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        home = Path.home()
        usual = [("Pictures", "Pictures"), ("Movies", "Movies") if sys.platform == "darwin" else ("Videos", "Videos"), ("Downloads", "Downloads"), ("Desktop", "Desktop")]
        return {"platform": sys.platform, "folders": self.check_folders(saved.get("folders", [])), "mode": saved.get("mode", "similar"),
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
        self.settings.write_text(json.dumps({"folders": roots, "mode": mode}), "utf-8")
        self.cancelled = cancelled = threading.Event()

        def work() -> dict[str, Any]:
            memory = Memory(self.folder / "fingerprints.db")
            with awake():
                r = Scan(memory, lambda **p: self.job.update(progress=p), cancelled).run(roots, mode)
            self.groups = {g["id"]: g for g in r["groups"]}
            self.files = {f["id"]: f | {"group": g["id"]} for g in r["groups"] for f in g["files"]}
            return r

        return self._begin(work)

    def cancel(self) -> None:
        self.cancelled.set()

    def remove(self, ids: list[str]) -> int:
        chosen = {i for i in ids if i in self.files}
        return self._begin(lambda: self._remove(chosen))

    def _remove(self, chosen: set[str]) -> dict[str, Any]:
        moved, failed, freed, done = [], [], 0, 0
        for gid in dict.fromkeys(self.files[i]["group"] for i in sorted(chosen)):
            g = self.groups[gid]
            # Look at the disk again right before removing: at least one copy must still be there, untouched.
            safe = any(f["id"] not in chosen and files.unchanged(f["path"], f["size"], f["mtime"]) for f in g["files"])
            for f in [f for f in g["files"] if f["id"] in chosen]:
                why = ""
                if not safe:
                    why = "The copy you’re keeping has moved or changed since the scan, so this one was left alone."
                elif not files.unchanged(f["path"], f["size"], f["mtime"]):
                    why = "This file has moved or changed since the scan."
                else:
                    try:
                        trash.move(f["path"])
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
        return {"moved": moved, "failed": failed, "freed": freed}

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
        key = (f["path"], f["mtime"], side)
        with self.lock:
            if key in self.previews:
                self.previews.move_to_end(key)
                return self.previews[key]
        with self.drawing:
            made = media.preview(f["path"], f["kind"], f["dur"], side)
        with self.lock:
            self.previews[key] = made
            while len(self.previews) > 500:
                self.previews.popitem(last=False)
        return made


class awake:  # noqa: N801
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


ASKED = {"start_info", "check_folders", "pick_folders", "take_dropped", "look_in", "scan", "cancel", "remove", "reveal", "open"}
# ('unsafe-eval' is how pywebview talks to the page; only the app's own scripts ever load)
POLICY = "default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"


def serve(app: App) -> tuple[ThreadingHTTPServer, str]:
    """Starts the app's own server. Returns it and the address of the first screen."""
    secret = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def answer(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "Content-Security-Policy": POLICY,
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}.items():  # fmt: skip
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def asked(self) -> list[str] | None:
            parts = self.path.split("?")[0].split("/")[1:]
            if len(parts) < 2 or not secrets.compare_digest(parts[0].encode(), secret.encode()):
                self.close_connection = True
                self.answer(404, b"", "text/plain")
                return None
            return parts[1:]

        def do_GET(self) -> None:  # noqa: N802
            if not (p := self.asked()):
                return
            try:
                if p[0] in ("small", "large"):
                    return self.answer(200, app.preview(p[1], 420 if p[0] == "small" else 1800), "image/jpeg")
                if len(p) == 1 and p[0] in SCREENS:
                    kind = "font/woff2" if p[0].endswith("woff2") else mimetypes.guess_type(p[0])[0] or ""
                    kind = "text/javascript" if p[0].endswith(".js") else kind  # (some PCs' settings get this one wrong)
                    return self.answer(200, (bundled("ui") / p[0]).read_bytes(), kind)
            except ConnectionError:
                raise
            except Exception:
                pass
            self.answer(404, b"", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            if not (p := self.asked()):
                return
            sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"[]")
            try:
                if p[0] not in ASKED:
                    raise ValueError("Unknown request")
                said = {"ok": getattr(app, p[0])(*sent)}
            except Exception as exc:
                said = {"error": str(exc)}
            self.answer(200, json.dumps(said).encode(), "application/json")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request: Any, client_address: Any) -> None:
            pass  # (the window closing mid-answer)

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/{secret}/index.html"


SCREENS = {"index.html", "style.css", "app.js", "archivo.woff2"}
