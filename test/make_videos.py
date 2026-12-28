"""Makes labelled test videos (see accuracy.py). Usage: python test/make_videos.py <folder>"""

import sys
from pathlib import Path

import av
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).parent.parent))
from selftest import scene  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


def film(name: str, seed: int, size: tuple[int, int] = (1280, 720), rate: int = 30, bits: int = 6_000_000, begin: float = 0, flip: bool = False, zoom: float = 1) -> None:
    """Eight seconds of the camera moving across a scene while something crosses it."""
    wide, thing = scene(seed, 2000, 900), scene(seed + 50, 400, 400).resize((130, 130))
    with av.open(str(out / name), "w") as box:
        s = box.add_stream("mpeg4", rate=rate)
        s.width, s.height, s.pix_fmt, s.bit_rate = *size, "yuv420p", bits
        for i in range(rate * 8):
            t = begin + i / rate
            f = wide.copy()
            f.paste(thing, (round(100 + t * 130), round(300 + 40 * (t % 3))))
            x = round(t * 45)
            f = f.crop((x, 60, x + round(1280 / zoom), 60 + round(720 / zoom))).resize(size, Image.Resampling.BILINEAR)
            box.mux(s.encode(av.VideoFrame.from_image(ImageOps.mirror(f) if flip else f)))
        box.mux(s.encode(None))


for n, seed in enumerate((11, 12, 13)):
    film(f"v{n}__orig.mp4", seed)
    film(f"v{n}__half.mp4", seed, size=(640, 360), bits=1_200_000)
    film(f"v{n}__low.avi", seed, size=(480, 270), bits=500_000)
    film(f"v{n}__fps24.mov", seed, rate=24, bits=4_000_000)
    film(f"v{n}__fps15.mkv", seed, rate=15, bits=3_000_000)
    film(f"v{n}__NEGlater.mp4", seed, begin=1.5)
    film(f"v{n}__NEGflip.mp4", seed, flip=True)
    film(f"v{n}__NEGzoom.mp4", seed, zoom=1.1)
