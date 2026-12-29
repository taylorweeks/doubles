"""Whole folders whose photos and videos are nearly all somewhere else too: one decision instead of thousands."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from typing import Any

LEAST, SHARE = 4, 0.8  # files in it, and how many of them must be elsewhere

SPARE = re.compile(r"(?<![a-z])(backups?|back.?ups?|cop(y|ies)|old|archives?|duplicates?)(?![a-z])", re.I)


def find(groups: list[dict[str, Any]], everything: list[tuple[str, str]], roots: set[str]) -> list[dict[str, Any]]:
    """`everything`: (path, folder) of each file scanned. The most room first; each find counts on the ones before it
    having been cleared, so two folders that mirror each other are never both offered."""
    above: dict[str, list[str]] = {}
    inside: dict[str, int] = defaultdict(int)

    def up(folder: str) -> list[str]:
        """The folder and every one it's in, as far as one that was chosen."""
        if folder not in above:
            parent = os.path.dirname(folder)
            above[folder] = [folder] + ([] if folder in roots or parent == folder else up(parent))
        return above[folder]

    for _, d in everything:
        for a in up(d):
            inside[a] += 1

    def area(f: dict[str, Any]) -> int:
        return f["w"] * f["h"]

    gone: set[str] = set()
    copies = [[f for f in g["files"] if not f["note"]] for g in groups]
    copies = [c for c in copies if len(c) > 1]
    out: list[dict[str, Any]] = []
    while len(out) < 20:
        here: dict[str, list[dict[str, Any]]] = defaultdict(list)
        where: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for c in copies:
            left = [f for f in c if f["id"] not in gone]
            trees = {f["id"]: up(f["dir"]) for f in left}
            for f in left:
                for a in trees[f["id"]]:
                    other = [o for o in left if a not in trees[o["id"]] and area(o) >= 0.98 * area(f)]
                    if other:
                        here[a].append(f)
                        where[a][other[0]["dir"]] += 1
        best = None
        for a, fs in here.items():
            if inside[a] < LEAST or len(fs) < SHARE * inside[a] or any(a == o["dir"] or a.startswith(o["dir"] + os.sep) for o in out):
                continue
            score = (bool(SPARE.search(a)), len(fs) == inside[a], len(fs), -len(a))  # (what sounds like a backup goes first)
            if best is None or score > best[0]:
                best = (score, a, fs)
        if best is None:
            break
        _, a, fs = best
        ids = {f["id"] for f in fs}
        gone |= ids
        paths = {f["path"] for f in fs}
        only = [p for p, d in everything if a in up(d) and p not in paths]
        out.append({"dir": a, "total": inside[a], "ids": sorted(ids), "size": sum(f["size"] for f in fs),
                    "only": only[:200], "where": max(where[a], key=lambda k: where[a][k]), "others": len(where[a]) - 1})  # fmt: skip
    return out
