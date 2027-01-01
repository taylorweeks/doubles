# Doubles

Finds duplicate photos and videos: exact copies, resized or converted ones, and edited ones.

## Download

| Computer | Download |
|---|---|
| Windows 10 or 11 | [Doubles.exe](../../releases/latest/download/Doubles.exe) |
| Mac (Apple silicon, macOS 14 or later) | [Doubles.dmg](../../releases/latest/download/Doubles.dmg) |

**First open.** The app isn't signed by Microsoft or Apple, so the computer asks once:

- **Windows:** "Windows protected your PC" → **More info** → **Run anyway**.
- **Mac:** open the .dmg, then open Doubles in it. When the Mac says it can't check it, go to
  **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.

**It puts itself away.** The first time, Doubles moves itself where apps belong and opens from there: into Applications on a
Mac, into your programs folder on Windows, with a Start menu and desktop shortcut.

**How it works.** Choose folders, pick what to find (**Exact**, **Resized** or **Edited**) and click **Scan**. You get one tile
for each photo; click it to see its copies, click a copy to enlarge it (videos play there), and a second one to compare them. Exact copies come
already marked; the rest wait for you to look. To go faster, mark them all at once: exact copies, all copies, or changed
versions too, keeping the best of each. Changed versions that may hold more than the one you're keeping, such as collages and
screenshots, are left for you. Nothing moves until you confirm. Files then go to the Recycle Bin or Trash, and at least one copy in every group
always stays.

**What it leaves alone.** Apple Photos and other photo libraries (removing files inside one can damage it), files stored
only in iCloud or OneDrive, and drives without a Recycle Bin. Camera RAW files are matched only when they're identical.

**Edited** also finds files that hold part of another, or a changed version of it. It says what each one is, and never
marks them by itself:

- **Star maps** match a photo's most distinctive points, so crops, tilts, filters, screenshots and collages are found, mirrored
  or not.
- **Hidden previews** left inside edited photos lead back to the original.
- **Sound**, matched as Shazam does, finds a clip in a longer video and says where. The picture has to agree.
- **Rhythm** (how the picture brightens, darkens and cuts) does the same for silent videos.
- **Photos of prints and screens** are matched to the original, seen at an angle and under any light.
- **Clips** that only overlap, or that together make up a whole longer video, are pointed out.
- **Stills** saved from a video are matched to their moment in it.

**Before you remove anything**, Doubles points out whole folders that are somewhere else too, shows what differs between two
copies, says which app a copy came from when the file says so, and offers to save a date or place that only the copy you're
removing has. That last one adds it to the photo you keep, whose unchanged file goes to the Recycle Bin.

Every scan also tries each photo turned and mirrored, tells a copy from a second shot of the same scene by its **grain**, and
notices when a "bigger" copy was only **enlarged** from a small one.

**Nothing else to install.** Everything Doubles needs is in the one download. Its window is drawn by the web view your
computer already has: Edge's on Windows, Safari's on a Mac.

**Updates.** Doubles checks this page for a newer version every hour while it's open, and puts it in place when you close it.

**Private.** Your photos never leave your computer. Looking for updates is the only thing Doubles goes online for.

## Development

`window.py` is the window, `app.py` what the app does, `scanner.py` a scan (`files.py` lists and hashes, `media.py` reads
photos and videos, `match.py` compares them, `deep.py`, `stars.py`, `grain.py` and `sound.py` do the deep search), `folders.py`,
`differ.py`, `details.py` and `origin.py` help you decide, `trash.py` the Recycle Bin, `home.py` moves it in, `updates.py` keeps it new, and `ui/` the screens. To run it:
`pip install -r requirements.txt`, then `python window.py`. When something goes wrong, `log.txt` says what, beside the settings
(`~/Library/Application Support/Doubles` on a Mac, `%LOCALAPPDATA%\Doubles` on Windows). It never leaves the computer.

To test it: `pip install scikit-image scikit-learn piexif playwright ruff` and `playwright install chromium`, then

```
ruff check --select F,E9 .
python test/edge.py            # files that must not be touched, and things going wrong
python test/ui.py /tmp/ui      # clicks through the screens in a browser
python test/make_samples.py /tmp/photos && python test/make_lookalikes.py /tmp/lookalikes && python test/accuracy.py /tmp/photos /tmp/lookalikes
python test/make_deep.py /tmp/deep && python test/deep.py /tmp/deep
```

Push to `try` to build and test without publishing.

Each push to `main` builds both apps on real Windows and Mac machines, checks the matching, opens the built app, clicks
through a whole scan and clean-up (`selftest.py`), and publishes the downloads.
