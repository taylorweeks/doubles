"""A whole scan: list, exact copies, then look-alikes. Fingerprints are kept (SQLite), so a second scan is fast."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

import deep
import files as disk
import folders
import grain
import match
import media
import origin
import stars
from files import Cancelled, File

log = logging.getLogger(__name__)
SAVE = 5.0  # seconds between saving what's been worked out, so closing the app in a long scan loses next to nothing
OLD = ("part", "part 2", "mirror")  # checks that work differently now: their answers are of no use
KEEP_BYTES = 256_000_000  # memory for detailed pixels, so most photos are opened only once
Report = Callable[..., None]


class Memory:
    """What earlier scans worked out, by path. Only used while a file's size and time are unchanged. It saves time and
    nothing else, so no trouble with it (a full disk, a damaged file) may ever fail a scan."""

    def __init__(self, path: Path | None) -> None:
        self.lock, self.saved, self.writes = threading.Lock(), time.monotonic(), True
        try:
            try:
                self.db = self._open(path)
            except sqlite3.OperationalError:  # (only in use, or can't be reached)
                raise
            except sqlite3.DatabaseError as exc:  # damaged: start again, it only costs time
                log.warning("Starting to remember afresh: %r", exc)
                path.unlink()  # type: ignore[union-attr]
                self.db = self._open(path)
        except (sqlite3.Error, OSError) as exc:
            log.warning("Nothing is remembered this time: %r", exc)
            self.db = self._open(None)

    def _open(self, path: Path | None) -> sqlite3.Connection:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        try:
            self._prepare(db)
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _prepare(self, db: sqlite3.Connection) -> None:
        db.execute("CREATE TABLE IF NOT EXISTS known2 (path TEXT, what TEXT, size INT, mtime INT, info TEXT, data BLOB, PRIMARY KEY (path, what))")
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            db.execute("DROP TABLE IF EXISTS known")
            db.executemany("DELETE FROM known2 WHERE what LIKE ? || '|%'", [(o,) for o in OLD])
            db.execute("PRAGMA user_version = 1")
            db.commit()

    def get(self, f: File, what: str) -> tuple[Any, bytes] | None:
        try:
            with self.lock:
                row = self.db.execute("SELECT info, data FROM known2 WHERE path=? AND what=? AND size=? AND mtime=?", (f.path, what, f.size, f.mtime)).fetchone()
        except sqlite3.Error:
            return None
        return (json.loads(row[0]), row[1]) if row else None

    def _write(self, work: Callable[[], None]) -> None:
        with self.lock:
            if self.writes:
                try:
                    work()
                except sqlite3.Error as exc:
                    log.warning("No more is remembered: %r", exc)
                    self.writes = False

    def put(self, f: File, what: str, info: Any, data: bytes = b"") -> None:
        def work() -> None:
            self.db.execute("REPLACE INTO known2 VALUES (?,?,?,?,?,?)", (f.path, what, f.size, f.mtime, json.dumps(info), data))
            if time.monotonic() - self.saved > SAVE:
                self.db.commit()
                self.saved = time.monotonic()

        self._write(work)

    def tidy(self, found: list[File], roots: list[str]) -> None:
        """Forgets what's gone from these folders, or has changed: it can't be asked for again."""

        def work() -> None:
            self.db.execute("CREATE TEMP TABLE here (path TEXT PRIMARY KEY, size INT, mtime INT)")
            self.db.executemany("INSERT INTO here VALUES (?,?,?)", ((f.path, f.size, f.mtime) for f in found))
            for root in roots:
                start = root.rstrip(os.sep)
                self.db.execute("DELETE FROM known2 WHERE path > ? AND path < ? AND NOT EXISTS (SELECT 1 FROM here WHERE here.path = known2.path AND here.size = known2.size AND here.mtime = known2.mtime)",
                                (start + os.sep, start + chr(ord(os.sep) + 1)))  # fmt: skip
            self.db.execute("DROP TABLE here")

        self._write(work)

    def value(self, f: File, what: str, make: Callable[[], Any]) -> Any:
        """Something about a file: remembered, or else worked out now and kept."""
        if known := self.get(f, what):
            return known[0]
        made = make()
        self.put(f, what, made)
        return made

    def array(self, f: File, what: str, form: Any, shape: tuple[int, ...], make: Callable[[], Any]) -> Any:
        """The same, for numbers by the thousand."""
        if known := self.get(f, what):
            return np.frombuffer(known[1], form).reshape(shape)
        made = make()
        self.put(f, what, None, made.tobytes())
        return made

    def save(self) -> None:
        self._write(self.db.commit)

    def close(self) -> None:
        self.save()
        self.db.close()


class Item:
    """One distinct content: ten identical copies are looked at once, through the first of them."""

    def __init__(self, f: File) -> None:
        self.files = [f]
        self.rep = f
        self.kind = f.kind
        self.info: dict[str, Any] = {}
        self.sig: dict[str, Any] = {}
        self.gray: Any = None
        self.detailed = False  # its gray is remembered
        self.frames: Any = None
        self.peek: Any = None
        self.stars: Any = None  # a deep search's
        self.hidden = b""
        self.flip = False  # seen in a mirror (only while deep.py compares it)
        self.way = 0  # how it's turned beside the best copy (match.TURNS)
        self.note = ""  # how it's more, or less, than a plain copy
        self.say = ""  # something about its whole group

    def __repr__(self) -> str:
        return self.rep.path


class Scan:
    def __init__(self, memory: Memory, report: Report, cancelled: threading.Event) -> None:
        self.memory, self.cancelled = memory, cancelled
        self._report, self._last = report, 0.0
        self.unreadable = 0
        self.kept = 0
        self.near = disk.Recent(1000)  # photos in grey, big enough to lay another over (about 0.2 MB each)
        self.middles = disk.Recent(24)  # what grain.py looks at, of the best copies (up to 3 MB each)
        self.cpus = os.cpu_count() or 4

    def stop(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled

    def report(self, phase: str, done: int, total: int = 0) -> None:
        now = time.monotonic()
        if phase and (now - self._last > 0.1 or done == 0):
            self._last = now
            self._report(phase=phase, done=done, total=total)

    def in_turn(self, phase: str, items: list[Any], work: Callable[[Any], Any], lanes: int = 0) -> Iterator[tuple[Any, Any]]:
        """Each item with what `work` makes of it: several at once, but handed over in order, so what's decided from
        them never depends on which was done first."""

        def one(it: Any) -> Any:
            self.stop()
            return work(it)

        self.report(phase, 0, len(items))
        waiting, done = deque[Any](), 0
        with ThreadPoolExecutor(lanes or max(2, self.cpus)) as pool:
            for n, it in enumerate(items, 1):
                waiting.append((it, pool.submit(one, it)))
                while waiting and (n == len(items) or len(waiting) > 256 or waiting[0][1].done()):
                    first, made = waiting.popleft()
                    yield first, made.result()
                    done += 1
                    self.report(phase, done, len(items))

    def each(self, phase: str, items: list[Any], work: Callable[[Any], None], lanes: int = 0, hide: bool = True) -> None:
        """Every item, several at once. One that can't be read is left out; and counted, the first time."""

        def careful(it: Any) -> bool:
            try:
                work(it)
            except Cancelled:
                raise
            except Exception as exc:  # whatever a damaged file does to a decoder
                log.warning("%s, %r: %r", work.__name__, it, exc)
                if not hide:
                    (it if isinstance(it, File) else it.rep).bad = True
                    return True
            return False

        self.unreadable += sum(bad for _, bad in self.in_turn(phase, items, careful, lanes))

    def run(self, roots: list[str], mode: str) -> dict[str, Any]:
        """`mode`: exact copies only; similar ones too; or deep, for parts and changed versions as well."""
        self.deep = mode == "deep"
        try:
            self.report("listing", 0)
            found, skipped = disk.find(roots, self.stop, lambda n: self.report("listing", n))
            photos = sum(f.kind == "photo" for f in found)
            self.exact(found)
            items: list[Item] = []
            by_hash: dict[str, Item] = {}
            for f in found:
                if f.bad:
                    continue
                if f.hash and f.hash in by_hash:
                    by_hash[f.hash].files.append(f)
                    continue
                items.append(Item(f))
                if f.hash:
                    by_hash[f.hash] = items[-1]
            groups = [[it] for it in items]
            if mode != "exact":
                self.look(items)
                groups = self.cluster(items)
                if self.deep:
                    groups = self.join(groups, deep.Deep(self, groups).run())
            if not skipped["unreadableFolders"]:  # (what's in those may well still be there)
                self.memory.tidy(found, disk.separate(roots))
            made = self.finish([g for g in groups if len(g) > 1 or len(g[0].files) > 1])
            return {"groups": made, "folders": folders.find(made, [(f.path, f.dir) for f in found if not f.bad], set(disk.separate(roots))), "totals": {"photos": photos, "videos": len(found) - photos}, "skipped": skipped | {"unreadable": self.unreadable}}
        finally:
            self.memory.save()

    # ---- exact copies ----
    def exact(self, found: list[File]) -> None:
        def together(fs: Iterable[File], key: Callable[[File], Any]) -> list[File]:
            by = defaultdict(list)
            for f in fs:
                by[key(f)].append(f)
            return [f for g in by.values() if len(g) > 1 for f in g]

        quick: dict[int, str] = {}

        def first(f: File) -> None:
            quick[id(f)] = self.memory.value(f, "quick", lambda: disk.quick_hash(f))

        lanes = min(4, self.cpus)
        sized = together(found, lambda f: f.size)
        self.each("exact", sized, first, lanes, hide=False)
        likely = together((f for f in sized if not f.bad), lambda f: (f.size, quick[id(f)]))
        total, read, lock = sum(f.size for f in likely), 0, threading.Lock()

        def add(n: int) -> None:
            nonlocal read
            with lock:
                read += n
                self.report("verify", read, total)

        def whole(f: File) -> None:
            if known := self.memory.get(f, "full"):
                f.hash = known[0]
                add(f.size)
            else:
                f.hash = disk.full_hash(f, self.stop, add)
                self.memory.put(f, "full", f.hash)

        self.each("", likely, whole, lanes, hide=False)  # (its progress is in bytes: add)

    # ---- fingerprints ----
    def photo(self, it: Item) -> None:
        known = self.memory.get(it.rep, "photo")
        points = self.memory.get(it.rep, "stars") if self.deep else None
        if known and (points or not self.deep):
            it.info, sig = known[0]
            it.sig = sig | {"c8": np.frombuffer(known[1], np.uint8).reshape(8, 8, 3)}
        else:
            it.info, rgb, near, hidden = media.read_photo(it.rep.path, stars.SIDE if self.deep else 0)
            it.sig = match.signature(rgb) | {"ways": match.all_ways(rgb)}
            self.memory.put(it.rep, "photo", [it.info, {k: it.sig[k] for k in ("ph", "sd", "ways")}], it.sig["c8"].tobytes())
            if self.kept < KEEP_BYTES:
                it.gray = match.gray(rgb)
                self.kept += it.gray.nbytes
            if self.deep:
                self.near(it.rep.path, lambda: near)
                it.stars, it.hidden = stars.find(near), b"" if hidden is None else hidden.tobytes()
                self.memory.put(it.rep, "stars", len(it.hidden), it.hidden + it.stars.pack())
        if points:
            it.hidden, it.stars = points[1][: points[0]], stars.Stars.unpack(points[1][points[0] :])

    def video(self, it: Item) -> None:
        it.info = self.memory.value(it.rep, "video", lambda: media.video_info(it.rep.path))

    def peek(self, it: Item) -> None:
        it.peek = self.shown(it, "peek", media.peek_times)

    def frames(self, it: Item) -> None:
        it.frames = self.shown(it, "frames", media.frame_times)

    def shown(self, it: Item, what: str, times: Callable[[float], list[float]]) -> Any:
        return self.memory.array(it.rep, what, np.uint8, (-1, 64, 64, 3), lambda: media.video_frames(it.rep.path, times(it.info["dur"]), self.stop))

    def look(self, items: list[Item]) -> None:
        self.each("photos", [i for i in items if i.kind == "photo" and i.rep.ext in disk.PHOTO], self.photo, hide=False)
        videos = [i for i in items if i.kind == "video"]
        self.each("videos", videos, self.video, hide=False)
        # only videos with a possible partner of the same length need their frames read
        by_length = sorted((v for v in videos if v.info), key=lambda v: v.info["dur"])

        def partners(may: Callable[[Item, Item], bool]) -> list[Item]:
            want: dict[int, Item] = {}
            for i, a in enumerate(by_length):
                for b in by_length[i + 1 :]:
                    if not match.same_length(a.info["dur"], b.info["dur"]):
                        break
                    if (id(a) not in want or id(b) not in want) and may(a, b):
                        want |= {id(a): a, id(b): b}
            return list(want.values())

        def same_shape(a: Item, b: Item) -> bool:
            return abs(math.log(a.info["w"] / a.info["h"] * b.info["h"] / b.info["w"])) <= match.V_SHAPE

        def might(a: Item, b: Item) -> bool:
            ta, tb = media.peek_times(a.info["dur"]), media.peek_times(b.info["dur"])
            if not same_shape(a, b) or a.peek is None or b.peek is None:
                return False
            both = [t for t in ta if t in tb]
            return not both or any(match.alike_scene(a.peek[ta.index(t)], b.peek[tb.index(t)]) for t in both)

        # a look at one moment first, then at all of them only for videos that might be the same
        self.each("frames", partners(same_shape), self.peek, max(1, self.cpus // 2 + 1), hide=False)
        self.each("frames", partners(might), self.frames, max(1, self.cpus // 2 + 1), hide=False)

    def detail(self, it: Item) -> Any:
        """A photo's grey 128x128 pixels, kept between scans for the few that look like another."""
        if not it.detailed:
            if known := self.memory.get(it.rep, "gray"):
                n = math.isqrt(len(known[1]))
                it.gray = np.frombuffer(known[1], np.uint8).reshape(n, n)
            else:
                it.gray = match.gray(media.read_photo(it.rep.path)[1]) if it.gray is None else it.gray
                self.memory.put(it.rep, "gray", None, it.gray.tobytes())
            it.detailed = True
        return it.gray

    # ---- look-alikes ----
    def cluster(self, items: list[Item]) -> list[list[Item]]:
        for it in items:
            it.rep.info = it.info

        def best_first(its: Iterable[Item]) -> list[Item]:
            return sorted(its, key=lambda i: match.rank(i.rep))

        pics = best_first(i for i in items if i.sig and i.sig["sd"] >= match.MIN_DETAIL and min(i.info["w"], i.info["h"]) >= match.MIN_SIDE)
        clips = best_first(i for i in items if i.frames is not None and len(i.frames))
        total, out, placed = len(pics) + len(clips), [], set[int]()
        ph = np.array([p.sig["ph"] for p in pics], np.uint64)
        shape = np.array([math.log(p.info["w"] / p.info["h"]) for p in pics])
        lengths = np.array([c.info["dur"] for c in clips])

        def like(i: int) -> Any:
            rest, found = ph[i + 1 :], []
            for way, mine in enumerate(pics[i].sig["ways"]):
                near = np.flatnonzero(np.bitwise_count(rest ^ np.uint64(mine)) <= match.HASH) + i + 1
                want = -shape[i] if match.TURNS[way][0] % 2 else shape[i]
                found.append(near[np.abs(shape[near] - want) <= match.SHAPE])
            return list(dict.fromkeys(np.concatenate(found).tolist()))

        def same_photo(a: Item, b: Item) -> bool:
            if a.info["pages"] != b.info["pages"] or match.other_shot(a.info, b.info):
                return False
            side = min(a.info["w"], a.info["h"], b.info["w"], b.info["h"])
            try:
                ga, gb = self.detail(a), self.detail(b)
            except (OSError, ValueError):
                return False
            for way, mine in enumerate(a.sig["ways"]):
                if (mine ^ b.sig["ph"]).bit_count() <= match.HASH and match.same_colours(match.turned(a.sig["c8"], way), b.sig["c8"]) \
                        and match.same_photo(match.turned(ga, way), gb, side):  # fmt: skip
                    b.way = way
                    return True
            return False

        # The best copy leads, and everything in a group is compared with it directly, so a group can never drift from
        # photo to photo into something unrelated.
        for its, candidates, same, before in (
            (pics, like, same_photo, 0),
            (clips, lambda i: np.flatnonzero(np.abs(lengths[i + 1 :] - lengths[i]) <= 1.5) + i + 1, self.same_video, len(pics)),
        ):
            taken = np.zeros(len(its), bool)
            for i, lead in enumerate(its):
                self.stop()
                self.report("comparing", before + i, total)
                if taken[i]:
                    continue
                group = [lead]
                for j in candidates(i):
                    if not taken[j] and same(lead, its[j]):
                        taken[j] = True
                        group.append(its[j])
                placed.update(id(g) for g in group)
                out.append(group)
        out = self.closer(out)
        return out + [[it] for it in items if id(it) not in placed]

    # ---- a closer look at the finest detail, only for photos that already match ----
    def pair(self, what: str, a: Item, b: Item, work: Callable[[], Any]) -> Any:
        """The answer about two files, remembered between scans."""
        key = f"{what}|{b.rep.path}|{b.rep.size}|{b.rep.mtime}"
        try:
            return self.memory.value(a.rep, key, lambda: work() or "")
        except Cancelled:
            raise
        except Exception as exc:  # (as in each; but not remembered, as it may be readable next time)
            log.warning("%s, %r and %r: %r", what, a, b, exc)
            return ""

    def one_shot(self, a: Item, b: Item) -> bool:
        """False if the grain shows they're two presses of the shutter."""
        if a.way != b.way or (a.info["w"], a.info["h"]) != (b.info["w"], b.info["h"]):
            return True
        return not self.pair("grain", a, b, lambda: grain.two_shots(a.rep.path, b.rep.path, self.middles))

    def closer(self, groups: list[list[Item]]) -> list[list[Item]]:
        """Second shots out of the groups, and enlarged copies off the top of them."""
        done = [g for g in groups if len(g) == 1 or g[0].kind != "photo"]
        todo = [g for g in groups if len(g) > 1 and g[0].kind == "photo"]
        while todo:
            other: set[int] = set()

            def check(two: tuple[Item, Item], other: set[int] = other) -> None:
                if not self.one_shot(*two):
                    other.add(id(two[1]))

            self.each("closer", [(g[0], it) for g in todo for it in g[1:]], check)
            again = []
            for g in todo:
                done.append([it for it in g if id(it) not in other])
                if left := [it for it in g if id(it) in other]:
                    (again if len(left) > 1 else done).append(left)  # (they may be copies of each other)
            todo = again

        def honest(g: list[Item]) -> None:
            for _ in g:
                top = g[0]
                less = next((it for it in g[1:] if it.way == top.way and it.info["w"] * 1.2 <= top.info["w"]), None)
                if less is None or (top.info["camera"] and not less.info["camera"]):
                    return
                if not self.pair("enlarged", top, less, lambda a=top, b=less: grain.enlarged(media.whole_gray(a.rep.path), media.whole_gray(b.rep.path))):
                    return
                top.info["real"] = less.info["w"] * less.info["h"]
                top.note = "Enlarged from a smaller photo"
                g.sort(key=lambda it: match.rank(it.rep))

        self.each("closer", [g for g in done if len(g) > 1 and g[0].kind == "photo"], honest)
        for g in done:
            for it in g[1:]:
                if it.way != g[0].way:
                    it.note = match.TURNS[it.way][2] or it.note or "Turned"
        return done

    def join(self, groups: list[list[Item]], links: list[deep.Link]) -> list[list[Item]]:
        """Groups that hold a part or a changed version of another go in with it."""
        belongs = deep.settle(links)
        for n in {x.parent for x in links if x.span}:
            if deep.whole_of(links, groups[n][0].info["dur"], n):
                groups[n][0].say = "The clips together make up the whole longer video"
        for child in belongs:
            for it in groups[child]:
                it.note = deep.facing(child, belongs)
        whole: dict[int, list[Item]] = {}
        for n in sorted(range(len(groups)), key=lambda n: n in belongs):
            top = n
            while top in belongs:
                top = belongs[top][0]
            whole.setdefault(top, []).extend(groups[n])
        return list(whole.values())

    def same_video(self, a: Item, b: Item) -> bool:
        said = match.compare_videos(a.info, b.info, a.frames, b.frames)
        if isinstance(said, bool):
            return said
        many, few = (a, b) if a.info["fps"] >= b.info["fps"] else (b, a)
        span = min(0.2, max(0.1, 1.6 / few.info["fps"]))
        at = media.frame_times(few.info["dur"])
        try:
            for t in said:
                want = match.gray(few.frames[at.index(t)])
                near = media.frames_around(many.rep.path, t, span, self.stop)
                if not any(match.within(match.difference(match.gray(g), want), match.V_FRAME) for g in near):
                    return False
        except Cancelled:
            raise
        except Exception:
            return False
        return True

    # ---- for the screen ----
    def finish(self, clusters: list[list[Item]]) -> list[dict[str, Any]]:
        def known(it: Item) -> None:
            if not it.info and it.rep.ext not in disk.PHOTO_EXACT:  # an exact-only scan hasn't looked inside yet
                it.info = media.read_photo(it.rep.path)[0] if it.kind == "photo" else media.video_info(it.rep.path)

        self.each("comparing", [it for c in clusters for it in c], known)
        groups = []
        for c in clusters:
            listed = []
            for variant, it in enumerate(c):
                for f in it.files:
                    f.info = it.info
                    listed.append(((bool(it.note), *match.rank(f)), variant, f, it.note, it.way))
            listed.sort(key=lambda x: x[0])
            fs = [{"path": f.path, "name": f.name, "dir": f.dir, "ext": f.ext, "kind": f.kind, "size": f.size, "mtime": f.mtime, "date": f.date * 1000,
                   "w": f.info.get("w", 0), "h": f.info.get("h", 0), "dur": f.info.get("dur", 0), "taken": f.info.get("taken", 0) * 1000, "variant": v, "note": note, "more": deep.holds_more(note), "way": way,
                   "from": origin.of(f.name, f.info), **{k: f.info.get(k, False) for k in ("dated", "placed", "plain_jpeg")}}
                  for _, v, f, note, way in listed]  # fmt: skip
            groups.append({"kind": fs[0]["kind"], "match": "related" if any(f["note"] for f in fs) else "exact" if len(c) == 1 else "similar", "files": fs, "say": next((it.say for it in c if it.say), "")})
        groups.sort(key=lambda g: (-sum(f["size"] for f in g["files"][1:]), g["files"][0]["path"]))
        for n, g in enumerate(groups, 1):
            g["id"] = f"g{n}"
            for i, f in enumerate(g["files"]):
                f["id"] = f"g{n}-{i}"
        return groups
