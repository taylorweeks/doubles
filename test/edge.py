"""Files that must never be offered, files that changed since the scan, cancelling, and speed with a big library."""

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import numpy as np  # noqa: E402

import app as doubles  # noqa: E402
import files  # noqa: E402
import selftest  # noqa: E402
import trash  # noqa: E402
from scanner import Item, Memory, Scan  # noqa: E402

top = Path(os.path.realpath(tempfile.mkdtemp()))
os.environ["DOUBLES_DATA"] = str(top / "data")
lib = top / "lib"
lib.mkdir()
photo = top / "photo.jpg"
selftest.scene(7).save(photo, quality=92)


def put(*parts: str) -> Path:
    p = lib.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(photo, p)
    return p


def scan(memory: Memory, mode: str = "similar", cancelled: threading.Event | None = None, roots: list[str] | None = None) -> dict:
    return Scan(memory, lambda **_: None, cancelled or threading.Event()).run(roots or [str(lib), str(lib / "Trip")], mode)


good = {put("Trip", "IMG_1.jpg"), put("Backup", "IMG_1 (1).jpg"), put("Backup", "Ünïcode 日本 #1 & 50%.JPG"), put("Raw", "IMG_1.cr2")}
put("Photos Library.photoslibrary", "originals", "X.jpg")
put(".hidden", "h.jpg")
put("$RECYCLE.BIN", "r.jpg")
put("Trip", "._IMG_1.jpg")
(lib / "Trip" / "empty.jpg").write_bytes(b"")
(lib / "Raw" / "IMG_2.nef").write_bytes(photo.read_bytes() + b"x")  # looks the same, but RAW is byte-for-byte only
(lib / "Trip" / "broken.jpg").write_bytes(photo.read_bytes()[:3000])
(lib / "Trip" / "fake.mp4").write_bytes(b"not a video")
os.link(lib / "Trip" / "IMG_1.jpg", lib / "Trip" / "zz_hard.jpg")
try:
    os.symlink(lib / "Trip" / "IMG_1.jpg", lib / "Trip" / "link.jpg")
    os.symlink(lib, lib / "Trip" / "loop", target_is_directory=True)
except OSError:
    print("(no links on this computer)")

memory = Memory(None)
r = scan(memory)
assert len(r["groups"]) == 1 and {f["path"].replace("zz_hard", "IMG_1") for f in r["groups"][0]["files"]} == {str(p) for p in good}, r["groups"]
assert r["groups"][0]["match"] == "exact" and len(r["skipped"]["libraries"]) == 1 and r["skipped"]["unreadable"] == 2, r["skipped"]
assert scan(Memory(None), mode="exact")["groups"][0]["files"][0]["w"] == 1600
print("only the right files are offered: ok")

# removing: never the last copy, never a changed file, never without a Trash
a = doubles.App()


def finish(job: int) -> dict:
    while not (j := a.look_in(job))["done"]:
        time.sleep(0.02)
    assert not j["error"], j
    return j["result"]


gone: list[str] = []
trash.move = lambda path: (gone.append(path), os.remove(path))[0]  # type: ignore[assignment]
found = finish(a.scan([str(lib)], "similar"))["groups"][0]["files"]
everything = finish(a.remove([f["id"] for f in found]))
assert not everything["moved"] and not gone, "removed every copy"
keep, changed, other = found[0], found[1], found[2]
Path(changed["path"]).write_bytes(b"edited since")
said = finish(a.remove([changed["id"], other["id"], "g99-1"]))
assert said["moved"] == [other["id"]] and gone == [other["path"]] and said["failed"][0]["id"] == changed["id"], said
Path(keep["path"]).unlink()
assert not finish(a.remove([found[3]["id"]]))["moved"] and Path(found[3]["path"]).exists(), "removed the last good copy"
print("the last copy and changed files are safe: ok")

# cancelling
many = top / "many"
many.mkdir()
for i in range(300):
    (many / f"{i}.jpg").write_bytes(photo.read_bytes() + bytes([i % 256, i // 256]))
stop = threading.Event()
threading.Timer(0.3, stop.set).start()
t = time.time()
try:
    scan(Memory(None), cancelled=stop, roots=[str(many)])
    raise SystemExit("not cancelled")
except files.Cancelled:
    print(f"cancelled in {time.time() - t - 0.3:.2f}s: ok")

# 60,000 different photos
rng, items = np.random.default_rng(0), []
for i in range(60_000):
    it = Item(files.File(f"p{i}", f"n{i}", "", "jpg", "photo", i, 0, i))
    it.info = {"w": 4032 if i % 3 else 3024, "h": 3024 if i % 3 else 4032, "pages": 1}
    it.sig = {"ph": int(rng.integers(0, 2**64, dtype=np.uint64)), "ways": [int(x) for x in rng.integers(0, 2**64, 8, dtype=np.uint64)], "sd": 40.0, "c8": np.zeros((8, 8, 3), np.uint8)}
    items.append(it)
t = time.time()
Scan(memory, lambda **_: None, threading.Event()).cluster(items)
print(f"comparing 60,000 photos: {time.time() - t:.1f}s")
memory.db.close()
shutil.rmtree(top, ignore_errors=True)
print("ok")
