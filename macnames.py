"""Before packing on a Mac: gives each library's own copy of a shared part its own name. OpenCV, Pillow and PyAV each
bring, say, a libharfbuzz of their own; side by side in one app, a Mac would load one of them for all three."""

import importlib.util
import subprocess
from collections import Counter
from pathlib import Path

MARK = {"cv2": "c", "PIL": "p", "pillow_heif": "h", "av": "a"}  # the first letter becomes this: names keep their length


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


homes = {name: Path(importlib.util.find_spec(name).origin).parent for name in MARK}  # type: ignore[union-attr, arg-type]
parts = {name: {p.name: p for p in (home / ".dylibs").glob("*.dylib")} for name, home in homes.items()}
shared = {n for n, times in Counter(n for own in parts.values() for n in own).items() if times > 1}
for name, home in homes.items():
    new = {n: MARK[name] + n[1:] for n in parts[name] if n in shared}
    for n, now in new.items():
        parts[name][n].rename(parts[name][n].with_name(now))
    for f in [*home.rglob("*.so"), *(home / ".dylibs").glob("*.dylib")]:
        change: list[str] = []
        for line in run("otool", "-L", str(f)).splitlines()[1:]:
            used = line.strip().split(" (")[0]
            leaf = used.rsplit("/", 1)[-1]
            if leaf in new and not used.startswith(("/usr/lib/", "/System/")):
                change += ["-change", used, used[: -len(leaf)] + new[leaf]]
        if f.suffix == ".dylib" and f.name in new.values():
            change += ["-id", f"@rpath/{f.name}"]
        if change:
            run("install_name_tool", *change, str(f))
            run("codesign", "--force", "--sign", "-", str(f))
    print(name, "renamed", len(new), "of", len(parts[name]))
