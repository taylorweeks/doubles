"""Checks a deep search on make_deep.py's files. Usage: python test/deep.py <folder>"""

import os
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from scanner import Memory, Scan  # noqa: E402

folder, memory, t = sys.argv[1], Memory(None), time.time()
r = Scan(memory, lambda **_: None, threading.Event()).run([folder], "deep")
took, t = time.time() - t, time.time()
Scan(memory, lambda **_: None, threading.Event()).run([folder], "deep")
print(f"{r['totals']} in {took:.1f}s (again: {time.time() - t:.1f}s), unreadable {r['skipped']['unreadable']}")
where, note = {}, {}
for g in r["groups"]:
    for f in g["files"]:
        where[f["name"]], note[f["name"]] = g["id"], f["note"]
kinds, wrong, notes = defaultdict(lambda: [0, 0, []]), [], defaultdict(set)
for n in sorted(os.listdir(folder)):
    base, what = n.rsplit(".", 1)[0].split("__")
    orig = next(x for x in os.listdir(folder) if x.startswith(base + "__orig"))
    together = n in where and where[n] == where.get(orig)
    if what.startswith("NEG"):
        k = kinds["not " + what[3:]]
        k[0] += not together
        k[1] += 1
        wrong += [f"{n} ({note[n]})"] if together else []
    elif what != "orig":
        k = kinds[what]
        ok = together and (what != "copy-q80" or not note[n])
        k[0] += ok
        k[1] += 1
        k[2] += [] if ok else [base]
        notes[what].add(note.get(n, ""))
for g in r["groups"]:
    bases = {f["name"].split("__")[0] for f in g["files"]}
    if len(bases) > 1 and not any("collage" in f["name"] for f in g["files"]):
        wrong.append("+".join(sorted(bases)) + ": " + "; ".join(f["note"] for f in g["files"] if f["note"]))
first = [n for n in note if ("__orig" in n and note[n]) or ("REL-" in n and not note[n] and "blackwhite" not in n and "filter" not in n)]
print("not taken for what they are:", first or "none")
SAID = {"crop": "Cropped", "mirroredcrop": "Mirrored and cropped", "mirroredfilter": "Mirrored and edited", "smallcrop": "Cropped", "straightened": "Cropped", "enlargedcrop": "Cropped", "stretched": "Cropped", "screenshot": "A screenshot", "collage": "A screenshot", "print": "A photo of"}
odd = [f"{n}: {t}" for n, t in note.items() if (w := SAID.get(n.rsplit(".", 1)[0].split("REL-")[-1])) and t and not t.startswith(w)]
print("said wrongly:", odd or "none")
for k, (ok, of, missed) in kinds.items():
    print(f"  {k:22} {ok}/{of}  {', '.join(sorted(notes[k]))[:110]}  {'missed: ' + ' '.join(missed) if missed else ''}")
whole = [g["say"] for g in r["groups"] if g["say"]]
print("said of a group:", whole)
print("wrong:", wrong or "none")
found, of = (sum(v[i] for k, v in kinds.items() if not k.startswith("not ")) for i in (0, 1))
print(f"found {found}/{of}")
sys.exit(0 if found >= 0.9 * of and len(wrong) <= 2 and len(whole) == 1 and len(first) <= 1 and len(odd) <= 3 else 1)
