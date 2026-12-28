# Built by .github/workflows/build.yml:  pyinstaller Doubles.spec
import os
import sys

VERSION = os.environ.get("DOUBLES_VERSION", "0.0.0")
WHY = "Doubles looks for duplicate photos and videos in the folders you choose."
mac = sys.platform == "darwin"

with open("version.txt", "w") as f:
    f.write(VERSION)
data = [("ui", "ui"), ("THIRD-PARTY.txt", "."), ("version.txt", ".")]
if os.path.exists("MicrosoftEdgeWebview2Setup.exe"):  # for the few PCs without the web view (window.py)
    data.append(("MicrosoftEdgeWebview2Setup.exe", "."))
a = Analysis(["window.py"], datas=data, hiddenimports=["selftest"],
             excludes=["tkinter", "unittest", "pydoc", "numpy.f2py", "numpy.testing", "PIL.ImageTk", "PIL.ImageQt"])
# OpenCV's own video reader isn't used (PyAV is), and it's big
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]
pyz = PYZ(a.pure)
if mac:
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="Doubles", console=False, icon="Doubles.icns")
    files = COLLECT(exe, a.binaries, a.datas, name="Doubles")
    app = BUNDLE(files, name="Doubles.app", icon="Doubles.icns", bundle_identifier="com.github.taylorweeks.doubles", version=VERSION, info_plist={
        "CFBundleShortVersionString": VERSION, "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.photography",
        **{f"NS{k}UsageDescription": WHY for k in ("DesktopFolder", "DocumentsFolder", "DownloadsFolder", "RemovableVolumes", "NetworkVolumes")},
    })
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="Doubles", console=False, icon="Doubles.ico", upx=False)
