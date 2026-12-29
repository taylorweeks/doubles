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
    # many results on a very big screen: more of them come without a scroll, all of them with one, and buttons don't wait
    page.evaluate("""() => { document.getElementById('done').close(); groups = Array.from({ length: 500 }, (_, i) => { const g = { id: 'm' + i, kind: 'photo', match: 'exact', files: [0, 1].map((k) => ({ id: `m${i}-${k}`, name: 'x.jpg', dir: '/x', path: '/x', note: '', variant: 0, size: 9, w: 9, h: 9, kind: 'photo' })) }; return g; }); whole = []; index(); }""")
    page.set_viewport_size({"width": 3400, "height": 1900})
    page.evaluate("refresh()")
    page.wait_for_function("drawn > 60", timeout=5000)
    for _ in range(40):
        page.evaluate("scrollTo(0, 1e9)")
        page.wait_for_timeout(30)
    assert page.evaluate("drawn") == 500, page.evaluate("drawn")
print("ok")
