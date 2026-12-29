"""The self-test's steps in a browser, for a computer pywebview can't open a window on. Usage: python test/ui.py <folder>"""

import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import selftest  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

folder = Path(sys.argv[1])
shutil.rmtree(folder, ignore_errors=True)
os.environ["DOUBLES_DATA"] = str(folder / "data")
lib = Path(sys.argv[2]) if len(sys.argv) > 2 else folder / "library"
if len(sys.argv) <= 2:
    selftest.make(lib)
from app import App, serve  # noqa: E402

app = App()
app.settings.write_text(json.dumps({"folders": [str(lib)], "mode": "deep"}))
_, address = serve(app)
with sync_playwright() as p:
    page = p.chromium.launch().new_page(viewport={"width": 1240, "height": 840})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(address)
    page.evaluate_js = page.evaluate  # type: ignore[attr-defined]
    r: dict = {}
    selftest.steps(page, lib, folder / "report.json", r)
    print(json.dumps(r, indent=1, ensure_ascii=False), "\npage errors:", errors)
    # nobody without the secret gets in
    bad = page.request.get(address.rsplit("/", 2)[0] + "/wrong/index.html").status
    out = page.request.post(address.rsplit("/", 1)[0] + "/_remove", data="[[]]").json()
    print("wrong secret:", bad, "| private function:", out)
    assert r["left"] == selftest.KEPT and r["in_bin"] == 4 and r["picks"] == selftest.PICKS and r["one_stays"] and r["plays"] is True and not errors and bad == 404 and "error" in out
print("ok")
