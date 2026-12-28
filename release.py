"""Writes update.json, which tells every Doubles out there what the newest version is and how to know its files are whole.
Usage: python release.py <version> <folder to write it in> <file>..."""

import hashlib
import json
import sys
from pathlib import Path

version, folder, *files = sys.argv[1:]
about = {Path(f).name: {"size": Path(f).stat().st_size, "sha256": hashlib.sha256(Path(f).read_bytes()).hexdigest()} for f in files}
(Path(folder) / "update.json").write_text(json.dumps({"version": version, "files": about}, indent=1), "utf-8")
