"""Deep search: files that hold part of another, or a changed version of it. Each find is a link from one group of copies
to another, with what it is in words. None of them is a plain duplicate, so none is ever marked by itself."""

from __future__ import annotations

import copy
import itertools
import math
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

import match
import media
import sound
import stars
from files import Recent

if TYPE_CHECKING:
    from scanner import Item, Scan

FLAT = (0.87, 0.70)  # a photo of a photo: how alike all of it is, and the worst tenth (stars.seen_flat)
PART, EDIT = (3.5, 9.0), (2.5, 4.5)  # (whole, worst tiles) for a part of a photo, and for all of it changed
FRAME = (4.5, 13.0)  # a video's frames are squeezed harder
STILL = (3.5, 9.0)
FINER = 1.3  # how much more detail than that an original has (stars.finer)
COLLAGE = "A screenshot or collage with this photo in it"
PRINT = "A photo of a print or a screen"
OVERLAPS = "Overlaps the longer video"
MIRRORED = {"Cropped": "Mirrored and cropped", "Cropped and tilted": "Mirrored, cropped and tilted", "Cropped and stretched": "Mirrored, cropped and stretched", "Edited version": "Mirrored and edited"}
FRAMED = 1.6  # past this, a picture found inside another has an edge around it (stars.framed)
CLOSELY = 1200.0  # seconds of videos with sound that are still watched closely, when there are silent ones


@dataclass
class Link:
    child: int  # which group of copies
    parent: int
    note: str
    sure: float
    span: tuple[float, float] | None = None  # which seconds of the longer video this is


def clock(s: float) -> str:
    m, s = divmod(round(max(0.0, s)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Deep:
    def __init__(self, scan: Scan, groups: list[list[Item]]) -> None:
        self.scan, self.groups = scan, groups
        self.links: list[Link] = []
        self.lock = threading.Lock()
        self.frames = Recent(4000)  # the star maps of moments in videos

    def run(self) -> list[Link]:
        lead = [(n, g[0]) for n, g in enumerate(self.groups)]
        photos = [(n, it) for n, it in lead if it.kind == "photo" and it.stars is not None]
        videos = [(n, it) for n, it in lead if it.kind == "video" and it.info]
        self.parts(photos)
        self.hidden(photos)
        if videos:
            self.clips(videos)
            self.stills(photos, videos)
        return self.links

    def add(self, child: int, parent: int, note: str, sure: float, span: tuple[float, float] | None = None) -> None:
        with self.lock:
            self.links.append(Link(child, parent, note, sure, span))

    def near(self, it: Item) -> Any:
        """A photo in grey, big enough to lay another over it."""
        got = self.scan.near(it.rep.path, lambda: media.read_photo(it.rep.path, stars.SIDE)[2])
        return np.ascontiguousarray(got[:, ::-1]) if it.flip else got

    @staticmethod
    def nearer(it: Item) -> Any:
        """The same, twice as big."""
        got = media.read_photo(it.rep.path, 2 * stars.SIDE)[2]
        return np.ascontiguousarray(got[:, ::-1]) if it.flip else got

    # ---- crops, tilts, screenshots, collages and filters ----
    def parts(self, photos: list[tuple[int, Item]]) -> None:
        self.scan.report("parts", 0)
        photos = sorted(photos, key=lambda p: match.rank(p[1].rep))  # the best first, so others are said to be from it
        pairs = stars.candidates([it.stars for _, it in photos])  # (in that order too)
        family, joined = list(range(len(self.groups))), set[int]()

        def head(n: int) -> int:
            while family[n] != n:
                n = family[n]
            return n

        def compare(a: Item, b: Item) -> Any:
            """[whether b is the one that belongs to a, what it is, how sure], or nothing."""
            two = stars.partners(a.stars, b.stars)
            return "" if two is None else straight(a, b, two) or at_an_angle(a, b, two) or ""

        def cut_out(a: Item, b: Item, move: Any) -> bool:
            """b was found within a. Whether it was cut out of a, or put into it: see if a carries on past b's edges."""
            (w, h), wide = stars.fitted(b.info), stars.fitted(a.info)[0]
            quad = stars.corners(move, w, h)
            if stars.framed(self.near(a), quad) >= FRAMED:
                return False
            if math.sqrt(cv2.contourArea(quad) / (w * h)) * (a.info["w"] / wide) / (b.info["w"] / w) >= 0.65:
                return True
            # b is bigger than a shows it. Either it was enlarged, or a holds a small copy whose edges can't be told
            # (black on black, or one texture on another). An enlarged one has no more detail for its size.
            big, small = self.nearer(a), self.nearer(b)
            up = np.diag([big.shape[1] / wide, big.shape[0] / stars.fitted(a.info)[1], 1]) @ move @ np.diag([w / small.shape[1], h / small.shape[0], 1])
            return stars.finer(big, small, up) < FINER

        def at_an_angle(a: Item, b: Item, two: tuple[Any, Any]) -> Any:
            """Whether one is a photo of the other: of a print, or of a screen."""
            size = stars.fitted
            for swapped in (False, True):
                p = stars.tilted(two, size(a.info), size(b.info))
                if p and p[2] > 0.93 and 0.05 < p[3] < 0.93:
                    how = stars.seen_flat(self.near(a), self.near(b), p[0])
                    if how[0] >= FLAT[0] and how[1] >= FLAT[1]:
                        if cut_out(a, b, p[0]):
                            return [not swapped, "Cropped and stretched" if stars.bent(p[0], size(b.info)) else "Cropped", p[1]]
                        if p[3] > 0.1:
                            return [swapped, PRINT, p[1]]
                a, b, two = b, a, two[::-1]
            return None

        def straight(a: Item, b: Item, two: tuple[Any, Any]) -> Any:
            size, swapped = stars.fitted, False
            p = stars.place(two, size(a.info), size(b.info))
            if p is None:
                return ""
            if p.inside < 0.95 or p.covers > p.inside:  # b doesn't lie within a: perhaps a within b
                a, b, swapped = b, a, True
                p = stars.place(two[::-1], size(a.info), size(b.info))
                if p is None or p.inside < 0.95:
                    return ""
            how_far = stars.laid_over(self.near(a), self.near(b), p)
            if p.covers >= 0.9:  # the same view: a changed copy, or another shot that happens to line up
                if not match.within(how_far, EDIT) or not (a.flip or b.flip or self.scan.one_shot(a, b)):
                    return ""
                return [(match.rank(a.rep) < match.rank(b.rep)) != swapped, "Edited version", p.points]
            if not match.within(how_far, PART):
                return ""
            if cut_out(a, b, np.vstack([p.move, [0, 0, 1]])):
                return [not swapped, "Cropped" if abs(p.turn) < 1 else "Cropped and tilted", p.points]
            return [swapped, COLLAGE, p.points]

        def compare_mirrored(a: Item, b: Item) -> Any:
            b = copy.copy(b)
            b.stars, b.flip = stars.mirrored(b.stars, stars.fitted(b.info)[0]), True
            said = compare(a, b)
            return said and [said[0], MIRRORED.get(said[1], said[1]), said[2]]

        def compared(pair: tuple[int, int], what: str = "part 3", how: Callable[[Item, Item], Any] = compare) -> Any:
            a, b = photos[pair[0]][1], photos[pair[1]][1]
            if match.other_shot(a.info, b.info) or a.info["pages"] != b.info["pages"]:
                return ""
            return self.scan.pair(what, a, b, lambda: how(a, b))

        def join(pair: tuple[int, int], said: Any) -> None:
            child, parent = (photos[k][0] for k in (pair[::-1] if said[0] else pair))
            if said[1] == PRINT and parent in joined:  # (one is of an original, not of a crop)
                return
            self.add(child, parent, said[1], said[2])
            one, two = sorted((head(child), head(parent)))
            if child not in joined and one != two:  # (a collage of four photos doesn't make them one family: a child joins its first parent's)
                joined.add(child)
                family[two] = one

        def go_through(phase: str, pairs: list[tuple[int, int]], of: Callable[[int], int], *how: Any) -> None:
            """Compares pairs, but for those whose families (`of`) are the same by then."""

            def apart(pair: tuple[int, int]) -> bool:
                return of(photos[pair[0]][0]) != of(photos[pair[1]][0])

            for pair, said in self.scan.in_turn(phase, pairs, lambda p: apart(p) and compared(p, *how)):
                if said and apart(pair):
                    join(pair, said)

        go_through("parts", pairs, head)
        # A file found to be from two others: those two should then be the same photo, unless it's a collage. Compare them
        # as well. With two such files in common they are, even if one was changed too much to tell by itself.
        came: dict[int, set[int]] = {}
        for x in self.links:
            if x.note != COLLAGE:
                came.setdefault(x.child, set()).add(x.parent)
        shared = Counter(frozenset(two) for of in came.values() for two in itertools.combinations(of, 2))
        place = {n: k for k, (n, _) in enumerate(photos)}
        for two in shared.keys() - {frozenset((x.child, x.parent)) for x in self.links}:
            self.scan.stop()
            first, second = sorted(place[n] for n in two)
            if said := compared((first, second)):
                join((first, second), said)
            elif shared[two] >= 2 and not match.other_shot(photos[first][1].info, photos[second][1].info):
                self.add(photos[second][0], photos[first][0], "Edited version", 1.0)
        # What isn't together by now may be, across a mirror. (Each is compared with all of the other family, not only the
        # first to match, so a mirrored crop is said to be from the original and not from another mirrored copy.)
        before = [head(n) for n in range(len(family))]
        self.scan.report("mirrors", 0)
        go_through("mirrors", stars.in_a_mirror([it.stars for _, it in photos]), before.__getitem__, "mirror 2", compare_mirrored)

    # ---- the preview hidden inside an edited photo ----
    def hidden(self, photos: list[tuple[int, Item]]) -> None:
        prints = np.array([it.sig["ph"] for _, it in photos], np.uint64)
        for n, it in photos:
            self.scan.stop()
            if not it.hidden:
                continue
            rgb = np.frombuffer(it.hidden, np.uint8).reshape(64, 64, 3)
            sig, g = match.signature(rgb), match.gray(rgb)
            if sig["sd"] < match.MIN_DETAIL or match.within(match.difference(g, match.shrink(self.scan.detail(it), 64)), (8.0, 22.0)):
                continue  # (nothing to see, or simply this photo itself)
            found = []
            for k in np.flatnonzero(np.bitwise_count(prints ^ np.uint64(sig["ph"])) <= match.HASH):
                other = photos[k]
                if other[0] == n or match.other_shot(it.info, other[1].info) or match.chroma(sig["c8"], other[1].sig["c8"]) > match.CHROMA:
                    continue
                d = match.difference(g, match.shrink(self.scan.detail(other[1]), 64))
                if match.within(d, (6.0, 14.0)):
                    found.append((d[0], other[0]))
            if found:
                self.add(n, min(found)[1], "Edited version", 50.0)

    # ---- clips from longer videos ----
    def clips(self, videos: list[tuple[int, Item]]) -> None:
        marks: dict[int, Any] = {}
        looks: dict[int, Any] = {}
        memory, stop = self.scan.memory, self.scan.stop

        def hear(v: tuple[int, Item]) -> None:
            if v[1].info["audio"]:
                marks[v[0]] = memory.array(v[1].rep, "sound", np.uint32, (-1, 2), lambda: sound.listen(v[1].rep.path, stop))

        def see(v: tuple[int, Item]) -> None:
            closely = v[0] in close
            if (known := memory.get(v[1].rep, "looks")) and (known[0][0] or not closely):
                beats, prints = known[0]
                d = known[1]
                looks[v[0]] = (np.frombuffer(d[: beats * 12], np.float32).reshape(-1, 3), np.frombuffer(d[beats * 12 : beats * 12 + prints * 8], np.uint64),
                               np.frombuffer(d[beats * 12 + prints * 8 :], np.float32))  # fmt: skip
            else:
                got = looks[v[0]] = sound.watch(v[1].rep.path, v[1].info["dur"], stop, closely)
                memory.put(v[1].rep, "looks", [len(got[0]), len(got[1])], b"".join(x.tobytes() for x in got))

        self.scan.each("sound", videos, hear)
        # Sound already finds the clips of videos that have it, so those are only skimmed. Silent ones are watched
        # closely; the others too if that's quick, as a clip may have lost its sound.
        quiet = {n for n, _ in videos if len(marks.get(n, ())) < 12}
        close = {n for n, it in videos if n in quiet and it.info["dur"] <= sound.LONG}
        rest = [(n, it) for n, it in videos if n not in quiet and it.info["dur"] <= sound.LONG]
        if close and sum(it.info["dur"] for _, it in rest) <= CLOSELY:
            close |= {n for n, _ in rest}
        self.scan.each("rhythm", videos, see, max(1, self.scan.cpus // 2))
        self.looks = looks
        at = dict(videos)
        order = [n for n, _ in videos]
        maybe: dict[tuple[int, int], list[float]] = {}
        for i, j, shift, _ in sound.shared_sound([marks.get(n, np.zeros((0, 2), np.uint32)) for n in order]):
            maybe.setdefault((order[i], order[j]), []).append(shift)
        for i, a in enumerate(order):
            stop()
            for b in order[i + 1 :]:
                if (a not in quiet and b not in quiet) or a not in looks or b not in looks:
                    continue
                longer, shorter = (a, b) if at[a].info["dur"] >= at[b].info["dur"] else (b, a)
                flip = -1 if longer != a else 1
                s = sound.shared_frames(looks[longer][1:], looks[shorter][1:])
                for t in ([] if s is None else [s]) + sound.same_rhythm(looks[longer][0], looks[shorter][0]):
                    maybe.setdefault((a, b), []).append(flip * t)

        def check(pair: tuple[int, int]) -> None:
            a, b = pair
            ways = []
            for shift in maybe[pair]:
                if at[a].info["dur"] >= at[b].info["dur"] or match.same_length(at[a].info["dur"], at[b].info["dur"]):
                    ways.append((a, b, shift))
                if at[b].info["dur"] > at[a].info["dur"] or match.same_length(at[a].info["dur"], at[b].info["dur"]):
                    ways.append((b, a, -shift))  # (either could be the cropped one)
            for pa, pb, s in ways:
                long, short = at[pa].info["dur"], at[pb].info["dur"]
                first, last = max(0.0, -s), min(short, long - s)  # the part of the shorter one that's in the longer
                if last - first < max(3.0, 0.15 * short) and last - first < short - 1:
                    continue
                if not (seen := self.scan.pair(f"clip {s:.1f}", at[pa], at[pb], lambda pa=pa, pb=pb, s=s, r=(first, last): self.same_picture(at[pa], at[pb], s, r))):
                    continue
                cropped = seen < 0.88
                if s < -1 or s + short > long + 1:
                    self.add(pb, pa, f"{OVERLAPS}: shares its {clock(s + first)} to {clock(s + last)}", 60.0 + last - first, None if cropped else (s, s + short))
                elif match.same_length(long, short):
                    self.add(pb, pa, "The same video, cropped" if cropped else "The same video, edited", 100.0)
                else:
                    self.add(pb, pa, f"{clock(s)} to {clock(s + short)} of the longer video{', cropped' if cropped else ''}", 100.0 + short, None if cropped else (s, s + short))
                return

        self.scan.each("clips", list(maybe), check)

    def same_picture(self, a: Item, b: Item, shift: float, within: tuple[float, float]) -> float | None:
        """Whether b's picture is a's from `shift` seconds in (a shared song isn't enough), and how much of it b shows."""
        stop, (first, last) = self.scan.stop, within
        good, telling, covers = 0, 0, []

        def seen(it: Item, at: float, g: Any) -> stars.Stars:
            return self.frames((it.rep.path, at), lambda: stars.find(g, stars.SIDE))

        for part in (0.15, 0.35, 0.5, 0.65, 0.85):
            t = first + (last - first) * part
            mine = media.gray_frames(b.rep.path, t, 0.0, stars.SIDE, stop, 1)[0]
            sb = seen(b, *mine)
            if len(sb.look) < 12:
                continue
            telling += 1
            best = None
            want = mine[0] + shift
            near = media.gray_frames(a.rep.path, want, 0.14, stars.SIDE, stop)
            near.sort(key=lambda f: abs(f[0] - want))
            for at, g in [near[0], *[max(side, key=lambda f: abs(f[0] - want)) for side in ([f for f in near[1:] if f[0] < want], [f for f in near[1:] if f[0] > want]) if side]]:
                p = stars.place(stars.partners(seen(a, at, g), sb), g.shape[::-1], mine[1].shape[::-1])
                if p is None:
                    break  # (not even the same scene)
                if p.inside > 0.93 and match.within(stars.laid_over(g, mine[1], p), FRAME):
                    best = p
                    break
            if best:
                good += 1
                covers.append(best.covers)
            if telling - good >= (2 if not good else 3):
                return None
        return float(np.median(covers)) if good >= 2 and good >= 0.6 * telling else None

    # ---- photos that are really a moment of a video ----
    def stills(self, photos: list[tuple[int, Item]], videos: list[tuple[int, Item]]) -> None:
        shown = [(n, it) for n, it in videos if n in self.looks and len(self.looks[n][1])]
        # a camera's own photo is never one, even beside its Live Photo video
        pics = [(n, it) for n, it in photos if not it.info["camera"] and it.sig["sd"] >= match.MIN_DETAIL]
        if not shown or not pics:
            return
        prints = np.concatenate([self.looks[n][1] for n, _ in shown])
        times = np.concatenate([self.looks[n][2] for n, _ in shown])
        whose = np.repeat(np.arange(len(shown)), [len(self.looks[n][1]) for n, _ in shown])

        def look(pic: tuple[int, Item]) -> None:
            n, it = pic
            apart = np.bitwise_count(prints ^ np.uint64(it.sig["ph"]))
            tried: set[int] = set()
            for k in np.argsort(apart, kind="stable")[:40]:
                v = int(whose[k])
                if apart[k] > 12 or len(tried) >= 4:
                    return
                if v in tried:
                    continue
                tried.add(v)
                vn, video = shown[v]
                shape = it.info["w"] / it.info["h"] * video.info["h"] / video.info["w"]
                if not 0.97 < shape < 1.03:
                    continue
                if at := self.scan.pair("still", it, video, lambda k=k, video=video: self.moment(it, video, float(times[k]))):
                    self.add(n, vn, f"A still from the video, at {clock(at)}", 80.0)
                    return

        self.scan.each("stills", pics, look, max(1, self.scan.cpus // 2))


    def moment(self, it: Item, video: Item, about: float) -> float | None:
        """When a video shows just this photo, near a given time."""
        reach = 0.7  # (a skimmed video was only looked at about once a second)
        mine, best = self.near(it), None
        for t, g in media.gray_frames(video.rep.path, about, reach, stars.SIDE, self.scan.stop, 50):
            d = stars.laid_over(g, mine, stars.whole(g.shape, mine.shape))
            if match.within(d, STILL) and (best is None or d[1] < best[0]):
                best = (d[1], max(t, 0.001))
        return best[1] if best else None


def whole_of(links: list[Link], dur: float, parent: int) -> bool:
    """Whether several clips, laid end to end or overlapping, make up all of a longer video."""
    spans = sorted(x.span for x in links if x.parent == parent and x.span)
    reached = 0.0
    for first, last in spans:
        if first > reached + 0.7:
            return False
        reached = max(reached, last)
    return len(spans) >= 2 and reached >= dur - 0.7 and all(b - a < 0.95 * dur for a, b in spans)


def holds_more(note: str) -> bool:
    """Whether a file with this note shows something that the one it goes with doesn't."""
    return note == COLLAGE or note.startswith(OVERLAPS)


def facing(child: int, belongs: dict[int, tuple[int, str]]) -> str:
    """What a file is beside the best copy, at the top of its family: a crop of a mirrored copy is mirrored too, and a
    mirrored crop of one isn't."""
    plain = {v: k for k, v in MIRRORED.items()}
    note = belongs[child][1]
    base, turns = plain.get(note, note), 0
    while child in belongs:
        child, said = belongs[child]
        turns += said in plain
    return MIRRORED.get(base, base) if turns % 2 else base


def settle(links: list[Link]) -> dict[int, tuple[int, str]]:
    """For each group that belongs to another: which, and why. A crop of a crop is said to be from the first photo if it
    fits there too; otherwise the surest link wins. None goes in circles."""
    parent: dict[int, tuple[int, str]] = {}
    children = {x.child for x in links}
    for x in sorted(links, key=lambda x: (x.parent in children, -x.sure, x.child, x.parent)):
        top = x.parent
        while top in parent:
            top = parent[top][0]
        if x.child in parent or top == x.child:
            continue
        parent[x.child] = (x.parent, x.note)
    return parent


