"""Files that must never be offered, files that changed since the scan, cancelling, and speed with a big library."""

import io
import json
import os
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import app as doubles  # noqa: E402
import files  # noqa: E402
import media  # noqa: E402
import selftest  # noqa: E402
import trash  # noqa: E402
from files import File  # noqa: E402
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
bare = top / "bare"  # (photos with nothing written in them, as some apps save them)
bare.mkdir()
Image.open(photo).save(bare / "a.heic", quality=80)
Image.open(photo).resize((800, 600)).save(bare / "b.heic", quality=80)
r = scan(Memory(None), mode="deep", roots=[str(bare)])
assert r["skipped"]["unreadable"] == 0 and len(r["groups"]) == 1, r
print("only the right files are offered: ok")

# removing: never the last copy, never a changed file, never without a Trash
a = doubles.App()


def finish(job: int, of: doubles.App = a) -> dict:
    while not (j := of.look_in(job))["done"]:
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

# a whole folder that's elsewhere too, and the details only a removed copy knows
trash.move = lambda path: os.rename(path, path + ".trashed")  # type: ignore[assignment]
nest = top / "nest"
exif = Image.Exif()
exif._ifds[34665] = {36867: "2021:02:03 04:05:06"}
exif[34665] = {36867: "2021:02:03 04:05:06"}
for i in range(8):
    p = nest / "Pictures" / "Trip" / f"{i}.jpg"
    p.parent.mkdir(parents=True, exist_ok=True)
    selftest.scene(100 + i).save(p, quality=92)
    q = nest / "Old backup" / "x" / f"{i}.jpg"
    q.parent.mkdir(parents=True, exist_ok=True)
    if i < 7:
        shutil.copyfile(p, q)
    else:
        selftest.scene(300).save(q)
selftest.scene(100).resize((800, 600)).save(nest / "dated.jpg", quality=80, exif=exif)
got = finish(a.scan([str(nest)], "similar"))
assert [(os.path.basename(f["dir"]), f["total"], len(f["ids"]), len(f["only"])) for f in got["folders"]] == [("Old backup", 8, 7, 1)], got["folders"]
g = next(g for g in got["groups"] if any(f["name"] == "dated.jpg" for f in g["files"]))
gone_ids = [f["id"] for f in g["files"][1:]]
kept = Path(g["files"][0]["path"])
assert a.rescuable(gone_ids) == 1 and not g["files"][0]["dated"]
before = Image.open(kept).tobytes()
said = finish(a.remove(gone_ids, True))
assert said["rescued"] == 1 and len(said["moved"]) == 2 and not said["failed"], said
assert Image.open(kept).getexif().get_ifd(34665)[36867] == "2021:02:03 04:05:06" and Image.open(kept).tobytes() == before
assert Path(str(kept) + ".trashed").exists()
print("whole folders and rescued dates: ok")

# a newer version arriving while one waits: the waiting one stays good until the new one has come down whole
import updates  # noqa: E402

apps = top / "apps"
apps.mkdir()
here = apps / "Doubles.app"
here.write_text("2.0.1")
updates.place, updates.version, updates.hello = lambda: here, lambda: "2.0.1", lambda it: it.read_text()  # type: ignore[assignment]
updates._unpack = lambda got, to: (during.append((u.state, u.newer, u.staged)), shutil.copyfile(got, to))  # type: ignore[assignment]
u, during, fetched = updates.Updater(top / "data"), [], []


def offer(version: str, whole: bool = True, comes: bool = False) -> None:
    def fetch(to: Path, *_: object) -> None:
        fetched.append((u.state, u.newer, u.staged))
        if not whole and not comes:
            raise ValueError("The download isn't whole")
        to.write_text(version)

    u._open = lambda name: io.BytesIO(json.dumps({"version": version, "files": {updates.FILE: {"size": 1, "sha256": ""}}}).encode())  # type: ignore[method-assign]
    u._fetch = fetch  # type: ignore[method-assign]
    try:
        u.look()
    except ValueError:
        assert not whole


waits = apps / ".Doubles-new.app"
updates.hello = lambda it: "doesn't open"  # type: ignore[assignment]
for _ in range(2):
    offer("2.0.2", whole=False, comes=True)
assert len(fetched) == 1 and not u.state and not waits.exists(), "fetched a broken version twice"
updates.hello, u.refused, fetched[:] = lambda it: it.read_text(), "", []  # type: ignore[assignment]
offer("2.0.2", whole=False)
assert (u.state, u.newer, u.staged) == ("", "", None) and fetched == [("downloading", "2.0.2", None)] and not u.finish()
offer("2.0.2")
assert (u.state, u.newer, u.staged) == ("ready", "2.0.2", waits)
offer("2.0.3", whole=False)
assert (u.state, u.newer, u.staged) == ("ready", "2.0.2", waits) and waits.read_text() == "2.0.2"
offer("2.0.3")
assert during[-1] == ("downloading", "2.0.3", None) and u.finish() and not u.finish() and here.read_text() == "2.0.3" and not waits.exists()
assert set(os.listdir(apps)) == {"Doubles.app", *([".Doubles-old.app"] if sys.platform == "win32" else [])}  # (Windows clears the old one at the next start)
print("a second update while one waits: ok")

# closing the app: never in the middle of a file, and what a scan has worked out so far is kept
slow, six = threading.Event(), top / "six"
six.mkdir()
for i in range(6):
    shutil.copyfile(photo, six / f"{i}.jpg")
trash.move = lambda path: (slow.set(), time.sleep(0.5), os.rename(path, path + ".trashed"))[0]  # type: ignore[assignment]
got = finish(a.scan([str(six)], "exact"))["groups"][0]["files"]
a.remove([f["id"] for f in got[1:]])
assert slow.wait(10)
a.leave()
now = sorted(os.listdir(six))
time.sleep(0.8)
assert len(now) == 6 and sum(n.endswith(".trashed") for n in now) == 1 and now == sorted(os.listdir(six)), "went on after closing"
db = top / "kept.db"
import scanner  # noqa: E402

scanner.SAVE = 0
one = Memory(db)
one.put(File(str(photo), "", "", "", "", 1, 1, 0), "quick", "x")
assert Memory(db).get(File(str(photo), "", "", "", "", 1, 1, 0), "quick") == ("x", b""), "lost if the app closes"
# something that can't be read just now isn't remembered as no match
s, ab = Scan(one, lambda **_: None, threading.Event()), [Item(File(str(photo) + n, "", "", "", "", 1, 1, 0)) for n in "ab"]
assert s.pair("x", *ab, lambda: 1 / 0) == "" and s.pair("x", *ab, lambda: [1]) == [1] == s.pair("x", *ab, lambda: 1 / 0)
one.close()
print("closing at a bad moment: ok")

# one file seen through two folders (a share opened twice) is no copy of itself, in the list or when it comes to removing
apart = files.separate
files.separate = lambda roots: roots  # type: ignore[assignment]
twice = files.find([str(six), str(six)], lambda: None, lambda n: None)[0]
files.separate = apart  # type: ignore[assignment]
assert len(twice) == len({f.path for f in twice}) > 1, twice
b, trash.move = doubles.App(), lambda path: gone.append(path)  # type: ignore[assignment]
f = {"path": str(photo), "name": "", "size": photo.stat().st_size, "mtime": photo.stat().st_mtime_ns, "group": "g", "note": "", "kind": "photo"}
b.files = {"kept": f | {"id": "kept"}, "same": f | {"id": "same"}}
b.groups, gone[:] = {"g": {"files": list(b.files.values())}}, []
said = finish(b.remove(["same"]), b)
assert not gone and not said["moved"] and "very file" in said["failed"][0]["why"], said
assert files.one_file(str(photo), str(top / "nowhere")) and not files.one_file(str(six / "0.jpg"), str(photo))

# no trouble with what's remembered, or with the settings, gets in the way of a scan
pair = top / "pair"
pair.mkdir()
selftest.scene(5).save(pair / "a.jpg")
selftest.scene(5).resize((800, 600)).save(pair / "b.jpg")


def scans(memory: Memory) -> bool:
    r = scan(memory, roots=[str(pair)])
    return len(r["groups"]) == 1 and not r["skipped"]["unreadable"]


full = Memory(top / "full.db")
full.db.execute("PRAGMA max_page_count = 4")  # (a full disk)
assert scans(full)
full.close()
used = Memory(top / "used.db")
assert scans(used)
connect, size = sqlite3.connect, lambda: (top / "used.db").stat().st_size
used.save()
other, was = connect(top / "used.db"), size()
other.execute("BEGIN EXCLUSIVE")
sqlite3.connect = lambda *x, **k: connect(*x, **k, timeout=0.1)  # type: ignore[assignment]
assert scans(Memory(top / "used.db")) and size() == was, "lost what another was using"
sqlite3.connect = connect  # type: ignore[assignment]
other.close()
(pair / "b.jpg").unlink()
scan(used, roots=[str(pair)])
assert used.db.execute("SELECT DISTINCT path FROM known2").fetchall() == [(os.path.realpath(pair / "a.jpg"),)], "remembers what's gone"
used.close()
(top / "bad.db").write_bytes(b"not a database, whatever it's called" * 100)
mended = Memory(top / "bad.db")
mended.put(File("p", "", "", "", "", 1, 1, 0), "x", 1)
mended.close()
assert Memory(top / "bad.db").get(File("p", "", "", "", "", 1, 1, 0), "x") == (1, b"")
b.save(theme="dark")
b.settings.with_suffix(".new").mkdir()  # (so it can't be written)
b.save(theme="light")
assert b.saved()["theme"] == "dark"
huge = top / "huge.png"  # says it's 3 gigapixels, in 70 bytes
huge.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d)) for k, d in ((b"IHDR", struct.pack(">IIBBBBB", 60000, 50000, 8, 2, 0, 0, 0)), (b"IDAT", b""), (b"IEND", b""))))
try:
    media.read_photo(str(huge))
    raise SystemExit("opened a 9 GB picture")
except ValueError as exc:
    assert "Too big" in str(exc)
print("a full disk, a damaged or busy memory, a file seen twice, a huge picture: ok")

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
