"""Where a copy came from, going only by marks that apps and cameras really leave: their name, or their way of naming."""

from __future__ import annotations

import re
from typing import Any

NAMES = [
    (re.compile(r"^(IMG|VID|PTT)-\d{8}-WA\d+|^WhatsApp (Image|Video)", re.I), "WhatsApp"),
    (re.compile(r"^FB_(IMG|VID)_\d+|^\d+_\d+_\d+_[no]\.", re.I), "Facebook"),
    (re.compile(r"^received_\d+", re.I), "Messenger"),
    (re.compile(r"^Snapchat-\d+", re.I), "Snapchat"),
    (re.compile(r"^signal-\d{4}-\d\d-\d\d", re.I), "Signal"),
    (re.compile(r"^(photo|video)_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d", re.I), "Telegram"),
    (re.compile(r"^(Screenshot|Screen Shot|Screen Recording|Screen_Recording|Screenrecorder|Capture d.écran|Bildschirmfoto)", re.I), "Screenshot"),
]
EDITORS = re.compile(r"photoshop|lightroom|snapseed|gimp|picsart|vsco|canva|affinity|pixelmator|instagram|facetune|lightleap|capcut|premiere|final cut|davinci|imovie|handbrake", re.I)


def by_name(name: str) -> str:
    return next((app for form, app in NAMES if form.search(name)), "")


def of(name: str, info: dict[str, Any]) -> str:
    """A few words, or none: most files don't say."""
    software, model = str(info.get("software", "")), str(info.get("model", ""))
    app = by_name(name) or ("Facebook or Instagram" if info.get("fbmd") else "")
    if app == "Screenshot":
        return "Screen recording" if "ecord" in name else "Screenshot"
    if app:
        return f"From {app}"
    if found := EDITORS.search(software):
        word = software if len(software) <= 24 else found[0].title()
        return f"Saved by {word}" + (f", taken with {model}" if model else "")
    if model:
        return f"Taken with {model}"
    return ""
