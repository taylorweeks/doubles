"""Videos by their sound and their rhythm, to find a clip inside a longer video, however it was cropped or squeezed."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import av
import av.stream
import cv2
import numpy as np

import match
from media import _video

RATE, HOP, WINDOW = 8000, 256, 1024
TICK = HOP / RATE  # 32 ms
BEATS = 5  # looks at the picture per second, for its rhythm


# ---- sound: the loudest notes and the gaps between them, as Shazam does ----


def listen(path: str, stop: Callable[[], None]) -> Any:
    """(n, 2) uint32: pairs of notes near each other, as one number, and when (in ticks). Empty without sound."""
    none = np.zeros((0, 2), np.uint32)
    parts = []
    with av.open(path) as box:
        if not box.streams.audio:
            return none
        s = box.streams.audio[0]
        for other in box.streams:
            if other is not s:
                other.discard = av.stream.Discard.all  # (so the picture isn't even read from the disk)
        turn = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        begin = None
        for frame in box.decode(s):
            stop()
            if begin is None:
                begin = frame.time or 0.0
                v = next(iter(box.streams.video), None)
                zero = float(v.start_time * v.time_base) if v and v.start_time is not None else 0.0
                gap = round((begin - zero) * RATE)
                if 0 < gap < RATE * 60:
                    parts.append(np.zeros(gap, np.int16))
            parts += [f.to_ndarray().ravel() for f in turn.resample(frame)]
        parts += [f.to_ndarray().ravel() for f in turn.resample(None)]
    if not parts:
        return none
    x = np.concatenate(parts).astype(np.float32)
    n = (len(x) - WINDOW) // HOP
    if n < 20 or np.abs(x).max() < 60:
        return none
    hann, found = np.hanning(WINDOW).astype(np.float32), []
    for at in range(0, n, 4000):  # (a few minutes at a time, so a long film needn't fit in memory)
        stop()
        first, last = max(0, at - 16), min(n, at + 4016)
        view = np.lib.stride_tricks.sliding_window_view(x[first * HOP : (last - 1) * HOP + WINDOW], WINDOW)[::HOP]
        loud = np.log(np.abs(np.fft.rfft(view * hann, axis=1))[:, 8:392].astype(np.float32) + 1.0)
        top = cv2.dilate(loud, np.ones((13, 21), np.uint8))
        floor = cv2.blur(loud, (61, 61))
        t, f = np.nonzero((loud == top) & (loud > floor + 1.0) & (loud > 4.5))
        t = t + first
        mine = (t >= at) & (t < at + 4000)
        found.append(np.stack([t[mine], f[mine]], axis=1))
    peaks = np.concatenate(found)
    peaks = peaks[np.lexsort((peaks[:, 1], peaks[:, 0]))]
    out = []
    for step in range(1, 7):  # each note with the next few
        a, b = peaks[:-step], peaks[step:]
        gap = b[:, 0] - a[:, 0]
        ok = (gap >= 1) & (gap < 64)
        out.append(np.stack([(a[ok, 1] << 15 | b[ok, 1] << 6 | gap[ok]).astype(np.uint32), a[ok, 0].astype(np.uint32)], axis=1))
    return np.concatenate(out) if out else none


def shared_sound(marks: list[Any]) -> list[tuple[int, int, float, float]]:
    """(i, j, shift, how sure): j's sound is i's from `shift` seconds in. Compares all at once by sorting the marks."""
    if not any(len(m) for m in marks):
        return []
    code = np.concatenate([m[:, 0] for m in marks])
    when = np.concatenate([m[:, 1] for m in marks]).astype(np.int64)
    who = np.repeat(np.arange(len(marks)), [len(m) for m in marks])
    order = np.argsort(code, kind="stable")
    code, when, who = code[order], when[order], who[order]
    pairs, shifts = [], []
    for step in range(1, 40):
        eq = np.flatnonzero(code[step:] == code[:-step])
        if not len(eq):
            break
        a, b = eq, eq + step
        other = who[a] != who[b]
        a, b = a[other], b[other]
        swap = who[a] > who[b]
        a, b = np.where(swap, b, a), np.where(swap, a, b)
        pairs.append(who[a] * len(marks) + who[b])
        shifts.append(when[a] - when[b])
    if not pairs:
        return []
    pair, shift = np.concatenate(pairs), np.concatenate(shifts)
    order = np.argsort(pair, kind="stable")
    pair, shift = pair[order], shift[order]
    edges = np.flatnonzero(np.diff(pair)) + 1
    out = []
    for p, sh in zip(pair[np.concatenate([[0], edges])], np.split(shift, edges), strict=True):
        if len(sh) < 12:
            continue
        value, seen = np.unique(sh, return_counts=True)
        near = seen + np.where(np.isin(value + 1, value), seen[np.minimum(np.searchsorted(value, value + 1), len(value) - 1)], 0)
        k = int(near.argmax())
        i, j = divmod(int(p), len(marks))
        most = min(len(marks[i]), len(marks[j]))
        if near[k] >= 12 and near[k] >= 0.04 * most:
            out.append((i, j, float(value[k]) * TICK, float(near[k])))
    return out


# ---- the picture's rhythm, and its frames ----


LONG = 300.0  # videos longer than this are only skimmed: about once a second, where they hold a whole picture


def watch(path: str, dur: float, stop: Callable[[], None], closely: bool = True) -> tuple[Any, Any, Any]:
    """Looks through a video: how bright and colourful it is, BEATS times a second (its rhythm; only when watching `closely`), and
    each different picture's fingerprint with when it was shown."""
    n = int(dur * BEATS)
    beat = np.full((n, 3), np.nan, np.float32)
    prints: list[int] = []
    times: list[float] = []
    last = 0
    with av.open(path) as box:
        s = _video(box)
        s.codec_context.options = {"skip_loop_filter": "all"}  # (a rough look will do, and it's quicker)
        if not closely:
            s.codec_context.skip_frame = "NONKEY"
        start = float(s.start_time * s.time_base) if s.start_time is not None else 0.0
        due = 0
        for frame in box.decode(s):
            stop()
            t = (frame.time or 0.0) - start
            if t * BEATS < due:
                continue
            k = int(t * BEATS)
            if k >= n:
                break
            due = k + 1
            rgb = frame.reformat(width=64, height=64, format="rgb24", interpolation="AREA").to_ndarray()
            turn = round(frame.rotation / 90) % 4
            rgb = np.rot90(rgb, turn) if turn else rgb
            mean = rgb.reshape(-1, 3).mean(axis=0)
            beat[k] = (mean.mean(), mean[0] - mean[1], mean[2] - mean[1])
            sig = match.signature(rgb)
            if sig["sd"] >= match.MIN_DETAIL and (not prints or (last ^ sig["ph"]).bit_count() > 6):
                last = sig["ph"]
                prints.append(last)
                times.append(t)
    if not closely:
        beat = beat[:0]
    good = ~np.isnan(beat[:, 0])
    if good.sum() >= 2:
        for c in range(3):
            beat[:, c] = np.interp(np.arange(len(beat)), np.flatnonzero(good), beat[good, c])
    return np.nan_to_num(beat), np.array(prints, np.uint64), np.array(times, np.float32)


def _changes(beat: Any) -> Any:
    d = np.diff(beat, axis=0)
    return d.clip(-8, 8)  # (so one hard cut doesn't outweigh all the rest)


def same_rhythm(a: Any, b: Any) -> list[float]:
    """Where the shorter video b fits in a, going only by how the picture brightens, darkens and cuts: the likeliest
    few places, in seconds. None if b is too short or too even to say."""
    x, y = _changes(a), _changes(b)
    m, n = len(y), len(x)
    if m < 4 * BEATS or m > n:
        return []
    if float(np.abs(y[:, 0]).mean()) < 0.12 or float(y[:, 0].std()) < 0.3:
        return []
    size = cv2.getOptimalDFTSize(n + m)
    top = np.zeros(n - m + 1)
    for c, weight in ((0, 1.0), (1, 0.5), (2, 0.5)):
        fy = np.fft.rfft(y[::-1, c], size)
        top += weight * np.fft.irfft(np.fft.rfft(x[:, c], size) * fy, size)[m - 1 : n]
    w = np.array([1.0, 0.5, 0.5])
    power = np.concatenate([[0], np.cumsum((x**2) @ w)])
    size_x = np.sqrt(np.maximum(power[m:] - power[:-m], 1e-6))
    alike = top / (size_x * np.sqrt(float(((y**2) @ w).sum())) + 1e-6)
    out: list[float] = []
    for _ in range(3):
        k = int(alike.argmax())
        if alike[k] < 0.6:
            break
        out.append(k / BEATS)
        alike[max(0, k - BEATS) : k + BEATS + 1] = 0
    return out


def shared_frames(a: tuple[Any, Any], b: tuple[Any, Any]) -> float | None:
    """How far into a the shorter video b starts, going by pictures both have (fingerprints and times of each)."""
    (pa, ta), (pb, tb) = a, b
    if len(pa) < 3 or len(pb) < 3:
        return None
    pb, tb = pb[:: max(1, len(pb) // 200)], tb[:: max(1, len(tb) // 200)]
    i, j = np.nonzero(np.bitwise_count(pb[:, None] ^ pa[None, :]) <= 7)
    if len(i) < 3:
        return None
    shift = np.sort(ta[j] - tb[i])
    count = np.searchsorted(shift, shift + 0.8) - np.arange(len(shift))
    k = int(count.argmax())
    return float(np.median(shift[k : k + count[k]])) if count[k] >= 3 else None
