"""Checks matching on labelled samples: same text before "__" = same picture, unless what follows starts with NEG.
Usage: python test/accuracy.py <folder>..."""

import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from scanner import Memory, Scan  # noqa: E402


def check(folder: str, mode: str = "similar") -> bool:
    memory, t = Memory(None), time.time()
    r = Scan(memory, lambda **_: None, threading.Event()).run([folder], mode)
    took = time.time() - t
    t = time.time()
    Scan(memory, lambda **_: None, threading.Event()).run([folder], mode)
    again = time.time() - t
    truth = {n: n.split("__")[0] for _, _, fs in os.walk(folder) for n in fs if "__" in n}
    group = {f["name"]: g["id"] for g in r["groups"] for f in g["files"]}
    want, missed, wrong = 0, [], []
    for n, base in truth.items():
        orig = next(k for k in truth if k.startswith(base + "__orig"))
        together = n in group and group[n] == group.get(orig)
        if n.startswith("blank"):
            wrong += [n] if n in group else []
        elif "__NEG" in n:
            wrong += [n] if together else []
        elif n != orig:
            want += 1
            missed += [] if together else [n]
    for g in r["groups"]:
        bases = {truth[f["name"]] for f in g["files"] if f["name"] in truth}
        wrong += ["+".join(sorted(bases))] if len(bases) > 1 else []
    print(f"{r['totals']} in {took:.1f}s (again: {again:.1f}s), unreadable {r['skipped']['unreadable']}")
    print(f"  copies found {want - len(missed)}/{want}", *missed)
    print(f"  wrongly matched {len(wrong)} of {sum('__NEG' in n for n in truth)} second shots", *wrong)
    return len(missed) <= want * 0.02 and len(wrong) <= 2


if __name__ == "__main__":
    sys.exit(0 if all([check(f) for f in sys.argv[1:]]) else 1)
