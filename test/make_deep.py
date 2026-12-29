"""Makes the hard cases for a deep search. "base__orig", "base__REL-..." (part of it or a changed version: must be linked),
"base__copy-..." (a plain copy) and "base__NEG..." (another shot: must not be). Usage: make_deep.py <folder>"""

import io
import sys
import wave
from pathlib import Path

import av
import cv2
import numpy as np
import piexif
import skimage
import sklearn
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent.parent))
from selftest import scene  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(5)
sk, sl = Path(skimage.__file__).parent / "data", Path(sklearn.__file__).parent / "datasets/images"
NAMES = ["astronaut.png", "chelsea.png", "coffee.png", "motorcycle_left.png", "rocket.jpg", "retina.jpg", "ihc.png", "coins.png", "gravel.png", "china.jpg", "flower.jpg", "hubble_deep_field.jpg"]


def open_(n: str) -> Image.Image:
    im = Image.open(sk / n if (sk / n).exists() else sl / n).convert("RGB")
    f = max(1, 1400 / im.width)
    return im.resize((round(im.width * f), round(im.height * f)), Image.Resampling.LANCZOS)


def expose(im: Image.Image, noise: float = 3.5) -> Image.Image:
    """One press of the shutter: its own grain."""
    a = np.asarray(im).astype(np.float32)
    n = cv2.GaussianBlur(rng.normal(0, 1, a.shape).astype(np.float32), (0, 0), 0.6) * 1.9 * noise * np.sqrt((a + 20) / 128)
    return Image.fromarray((a + n).clip(0, 255).astype(np.uint8))


def hand(im: Image.Image, move: float, depth: float) -> Image.Image:
    """The same scene from a slightly different spot: near things move more than far ones."""
    a = np.asarray(im)
    h, w = a.shape[:2]
    f = cv2.resize(rng.normal(0, 1, (5, 6, 2)).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC) * depth * w
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    s = rng.normal(0, move * w, 2)
    return Image.fromarray(cv2.remap(a, x + f[..., 0] + np.float32(s[0]), y + f[..., 1] + np.float32(s[1]), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))


def cut(im: Image.Image, x: float, y: float, r: float, b: float) -> Image.Image:
    w, h = im.size
    return im.crop((int(x * w), int(y * h), int(r * w), int(b * h)))


def jpeg(im: Image.Image, q: int) -> bytes:
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q)
    return b.getvalue()


def exif(when: str, sub: str = "", thumb: bytes | None = None) -> bytes:
    d: dict = {"0th": {piexif.ImageIFD.Make: b"Canon"}, "Exif": {piexif.ExifIFD.DateTimeOriginal: when.encode()}}
    if sub:
        d["Exif"][piexif.ExifIFD.SubSecTimeOriginal] = sub.encode()
    if thumb:
        d |= {"1st": {piexif.ImageIFD.Compression: 6}, "thumbnail": thumb}
    return piexif.dump(d)


def photographed(im: Image.Image, hard: float) -> Image.Image:
    """Someone takes a photo of a print on a table: at an angle, under a lamp."""
    wide, high = 1600, 1200
    table = np.asarray(scene(int(rng.integers(1_000_000)), wide, high)).astype(np.float32) * 0.5 + 60
    a = np.asarray(im)
    h, w = a.shape[:2]
    f = min(wide * 0.75 / w, high * 0.75 / h)
    q = np.array([[-w, -h], [w, -h], [w, h], [-w, h]]) * f / 2
    t = rng.normal(0, 0.12 * hard)
    q = q @ np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]]) * (1 + rng.uniform(-0.1, 0.1, (4, 1)) * hard) + [wide / 2, high / 2]
    m = cv2.getPerspectiveTransform(np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32), q.astype(np.float32))
    p = cv2.warpPerspective(cv2.GaussianBlur(a, (0, 0), 0.7), m, (wide, high)).astype(np.float32)
    on = cv2.warpPerspective(np.ones((h, w), np.float32), m, (wide, high))[..., None]
    y, x = np.mgrid[0:high, 0:wide] / np.array([[[high]], [[wide]]])
    lamp = np.exp(-(((x - 0.6) / 0.08) ** 2 + ((y - 0.4) / 0.1) ** 2))[..., None] * 80 * hard
    light = (0.95 + 0.5 * hard * ((x - 0.5) * rng.uniform(-0.6, 0.6) + (y - 0.5) * rng.uniform(-0.5, 0.5)))[..., None]
    o = (table * (1 - on) + (p * 0.8 + 25) * on) * light * [1.05, 0.98, 0.85] + lamp
    return expose(Image.fromarray(cv2.GaussianBlur(o.clip(0, 255).astype(np.uint8), (0, 0), 1.2)), 2)


pics = {n.split(".")[0]: open_(n) for n in NAMES}
keys = list(pics)
for i, (n, clean) in enumerate(pics.items()):
    raw = expose(clean, 1.5)
    o = Image.open(io.BytesIO(jpeg(raw, 93)))
    w, h = o.size

    def save(im: Image.Image, what: str, q: int = 82, n: str = n, **k: object) -> None:
        im.save(out / f"{n}__{what}.jpg", quality=q, **k)  # type: ignore[arg-type]

    (out / f"{n}__orig.jpg").write_bytes(jpeg(raw, 93))
    save(o.transpose(Image.Transpose.ROTATE_90), "REL-turned")
    save(o.transpose(Image.Transpose.FLIP_LEFT_RIGHT).resize((w // 2, h // 2)), "REL-mirrored")
    save(cut(o, 0.1, 0.12, 0.85, 0.9), "REL-crop", 78)
    save(cut(o, 0.35, 0.25, 0.8, 0.7).resize((500, round(500 * h / w))), "REL-smallcrop", 75)
    save(cut(o.rotate(4, Image.Resampling.BICUBIC), 0.08, 0.08, 0.92, 0.92), "REL-straightened")
    a = np.asarray(o) / 255.0
    save(Image.fromarray((255 * a**0.75 * np.array([1, 0.94, 0.82])).astype(np.uint8)), "REL-filter")
    save(o.convert("L").convert("RGB"), "REL-blackwhite")
    cut(o, 0.15, 0.1, 0.8, 0.85).transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(out / f"{n}__REL-mirroredcrop.jpg", quality=80)
    f = Image.fromarray((255 * a**1.3 * np.array([0.85, 0.95, 1])).astype(np.uint8)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    save(f, "REL-mirroredfilter")
    # what people do to a crop: blur it, enlarge it, stretch it. These still have the camera's name, the first photo doesn't
    mine = exif(f"2023:01:{i + 1:02d} 10:00:00")
    c = cut(o, 0.3, 0.2, 0.85, 0.75)
    save(Image.fromarray(cv2.GaussianBlur(np.asarray(c), (0, 0), 3)), "REL-blurredcrop", 80, exif=mine)
    save(c.resize((c.width * 2, c.height * 2), Image.Resampling.BICUBIC), "REL-enlargedcrop", 85, exif=mine)
    quad = np.array([[0.05, 0.1], [0.72, 0.03], [0.8, 0.95], [0.02, 0.82]], np.float32) * [w, h]
    move = cv2.getPerspectiveTransform(quad.astype(np.float32), np.array([[0, 0], [900, 0], [900, 1000], [0, 1000]], np.float32))
    save(Image.fromarray(cv2.warpPerspective(np.asarray(o), move, (900, 1000), flags=cv2.INTER_AREA)), "REL-stretched", exif=mine)
    shot = Image.new("RGB", (750, 1600), "black")
    small = o.resize((750, round(750 * h / w)))
    shot.paste(small, (0, 420))
    ImageDraw.Draw(shot).text((40, 30), "12:41", fill="white", font_size=32)
    shot.save(out / f"{n}__REL-screenshot.png")
    # an editor cropped it hard and added a frame of colour, but left the camera's little preview
    t = o.copy()
    t.thumbnail((160, 160))
    painted = Image.fromarray((255 * (np.asarray(cut(o, 0.55, 0.55, 0.75, 0.75).resize((900, 700))) / 255.0) ** 2).astype(np.uint8))
    save(painted, "REL-hiddenpreview", 80, exif=exif("2024:05:06 07:08:09", thumb=jpeg(t, 80)))
    save(photographed(o, 1.0 if i % 2 else 1.6), "REL-print", 85)
    save(hand(clean, 0.012, 0.006), "NEGnextshot", 92)
    save(cut(hand(clean, 0.01, 0.008), 0.08, 0.08, 0.9, 0.9), "NEGnextshotcloser", 92)
    save(Image.open(out / f"{n}__NEGnextshotcloser.jpg").transpose(Image.Transpose.FLIP_LEFT_RIGHT), "NEGnextshotmirrored", 92)
    if i < 6:  # a tripod: two shots that differ in nothing but grain, or in what the camera wrote down
        clean = scene(900 + i, 1400, 1000)
        g = expose(clean, 3.5)
        (out / f"{n}T__orig.jpg").write_bytes(jpeg(g, 94))
        save(expose(clean, 3.5), "NEGtripod", 94, n=n + "T")
        save(Image.open(io.BytesIO(jpeg(g, 94))), "copy-q80", 80, n=n + "T")
        s = expose(scene(950 + i, 1400, 1000), 0.3)
        Image.open(io.BytesIO(jpeg(s, 93))).save(out / f"{n}S__orig.jpg", quality=93, exif=exif("2024:01:01 10:00:00", "10"))
        s.save(out / f"{n}S__NEGburst.jpg", quality=92, exif=exif("2024:01:01 10:00:00", "35"))
board = Image.new("RGB", (1200, 900), "white")
for k, n in enumerate(keys[:4]):
    t = pics[n].copy()
    t.thumbnail((560, 410))
    board.paste(t, (20 + (k % 2) * 590, 20 + (k // 2) * 440))
board.save(out / f"{keys[0]}__REL-collage.jpg", quality=85)
low = open_("camera.png").resize((700, 700), Image.Resampling.LANCZOS)
low.save(out / "cameraE__orig.jpg", quality=92)
low.resize((2100, 2100), Image.Resampling.BICUBIC).save(out / "cameraE__REL-enlarged.jpg", quality=85)


# ---- videos ----
def tune(seed: int, secs: int) -> bytes:
    r, sr = np.random.default_rng(seed), 22050
    x, t = np.zeros(sr * secs, np.float32), 0.0
    while t < secs - 1:
        f = r.choice([110, 147, 196, 262, 330, 392, 440, 523, 659, 880]) * 2 ** r.integers(0, 2)
        k = np.arange(sr // 2) / sr
        at = int(t * sr)
        x[at : at + len(k)] += (sum(np.sin(2 * np.pi * f * o * k) / o for o in (1, 2, 3)) * np.exp(-k * 4))[: len(x) - at]
        t += r.uniform(0.12, 0.6)
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x / np.abs(x).max() * 20000).astype(np.int16).tobytes())
    return b.getvalue()


def film(name: str, seeds: range, song: int | None, begin: float = 0, secs: float = 999, size: tuple[int, int] = (960, 540),
         view: tuple[float, float, float, float] = (0, 0, 1, 1), bits: int = 5_000_000, rate: int = 25, codec: str = "mpeg4", tint: float = 1) -> None:  # fmt: skip
    r = np.random.default_rng(seeds[0])
    plan = [(scene(s, 1500, 800), r.uniform(4, 9), r.uniform(-1, 1), r.uniform(0.6, 1.2)) for s in seeds]
    whole = sum(p[1] for p in plan)
    end = min(whole, begin + secs)
    with av.open(str(out / name), "w") as box:
        s = box.add_stream(codec, rate=rate)
        c = s.codec_context
        c.width, c.height, c.pix_fmt, c.bit_rate = *size, "yuv420p", bits
        sound = None
        if song is not None:
            sound = box.add_stream("aac", rate=22050)
        for i in range(int((end - begin) * rate)):
            t = left = begin + i / rate
            for im, long, drift, light in plan:
                if left < long:
                    break
                left -= long
            x = 270 + 220 * np.sin(drift * left)
            f = np.asarray(im.transform((960, 540), Image.Transform.AFFINE, (1, 0, x, 0, 1, 100 + 40 * np.cos(left)), Image.Resampling.BILINEAR)).astype(np.float32)
            f = Image.fromarray((f * (light + 0.15 * np.sin(t * 1.7)) * tint).clip(0, 255).astype(np.uint8))
            f = cut(f, *view).resize(size, Image.Resampling.BICUBIC)
            box.mux(s.encode(av.VideoFrame.from_image(f)))
        box.mux(s.encode(None))
        if sound:
            with av.open(io.BytesIO(tune(song or 0, 70))) as src:
                for frame in src.decode(audio=0):
                    if begin <= frame.time < end:
                        frame.pts = round((frame.time - begin) * 22050)
                        box.mux(sound.encode(frame))
                box.mux(sound.encode(None))


film("filmA__orig.mp4", range(100, 107), 1)
film("filmA__REL-clip.mp4", range(100, 107), 1, 12.3, 11, (480, 270), bits=900_000)
film("filmA__REL-tallclip.mov", range(100, 107), 1, 20.7, 9, (324, 540), (0.2, 0, 0.54, 1), 1_500_000, tint=0.85)
film("filmA__REL-mutedclip.mkv", range(100, 107), None, 8, 14, (640, 360), bits=1_200_000, rate=30)
film("filmA__REL-mutedcropped.mp4", range(100, 107), None, 15, 12, (640, 400), (0.1, 0.05, 0.8, 0.8), 1_500_000)
film("filmB__orig.mp4", range(200, 206), 2)
film("filmC__orig.mp4", range(300, 306), 9)  # the same song under two different films
film("filmD__orig.mp4", range(400, 406), 9)
film("filmB__REL-cropped.mp4", range(200, 206), 2, size=(640, 480), view=(0.125, 0, 0.8, 0.9), bits=2_000_000)
film("filmE__orig.mp4", range(500, 505), 12)
film("filmE__REL-piece1.mp4", range(500, 505), 12, 0, 16, (640, 360), bits=1_500_000)
film("filmE__REL-piece2.mp4", range(500, 505), 12, 14, 99, (640, 360), bits=1_500_000)
film("filmF__orig.mp4", range(600, 606), 13, 0, 22)
film("filmF__REL-overlap.mp4", range(600, 606), 13, 12, 18, (640, 360), bits=1_500_000)
with av.open(str(out / "filmB__orig.mp4")) as box:
    for f in box.decode(video=0):
        if f.time and f.time >= 9.4:
            f.to_image().save(out / "filmB__REL-still.png")
            break
with av.open(str(out / "filmA__orig.mp4")) as box:
    for f in box.decode(video=0):
        if f.time and f.time >= 30.1:
            f.to_image().resize((640, 360)).save(out / "filmA__REL-still.jpg", quality=80)
            break
