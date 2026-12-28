# Doubles

Finds duplicate photos and videos: exact copies, and look-alikes that were resized, compressed or saved in another format.

| Computer | Download |
|---|---|
| Windows 10 or 11 | [Doubles.exe](../../releases/latest/download/Doubles.exe) |
| Mac (Apple silicon, macOS 14 or later) | [Doubles.dmg](../../releases/latest/download/Doubles.dmg) |

**First open.** The app isn't signed by Microsoft or Apple, so the computer asks once:

- **Windows:** "Windows protected your PC" → **More info** → **Run anyway**.
- **Mac:** open the .dmg and drag Doubles to Applications. Open it, and when the Mac says it can't check it, go to
  **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.

**How it works.** Choose folders and click **Find duplicates**. Exact copies come already marked; look-alikes wait for you
to look. Nothing moves until you confirm. Files then go to the Recycle Bin or Trash, and at least one copy in every group
always stays.

**What it leaves alone.** Apple Photos and other photo libraries (removing files inside one can damage it), files stored
only in iCloud or OneDrive, and drives without a Recycle Bin. Cropped, edited or rotated-and-saved-again photos aren't
matched. Camera RAW files are matched only when they're identical.

**Private.** Your photos never leave your computer, and Doubles itself contacts nothing on the internet. Its window is drawn by
the web view your computer already has: Edge's on Windows, Safari's on a Mac.

## The code

`window.py` is the window, `app.py` what the app does, `scanner.py` a scan (`files.py` lists and hashes, `media.py` reads
photos and videos, `match.py` compares them), `trash.py` the Recycle Bin, and `ui/` the screens. To run it:
`pip install -r requirements.txt`, then `python window.py`.

Each push to `main` builds both apps on real Windows and Mac machines, checks the matching, opens the built app, clicks
through a whole scan and clean-up (`selftest.py`), and publishes the downloads.
