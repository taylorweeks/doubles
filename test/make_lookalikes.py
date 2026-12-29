"""Makes pictures that look nearly the same but aren't: screens of one chat, pages of one document, moments of one scene.
None may be taken for a copy of another (see accuracy.py). Usage: python test/make_lookalikes.py <folder>"""

import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from skimage import data

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
dice, rng, font = random.Random(4), np.random.default_rng(9), ImageFont.load_default
WORDS = "the of and to in is you that it he was for on are as with his they at be this have from or one had by word but not what all were we when your can said there use an each which she do how their if will up other about out many".split()


def words(n: int) -> str:
    return " ".join(dice.choice(WORDS) for _ in range(n))


def blank(size: tuple[int, int], colour: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    im = Image.new("RGB", size, colour)
    return im, ImageDraw.Draw(im)


for k in range(8):
    im, d = blank((1170, 2532), "white")  # a chat
    d.rectangle((0, 0, 1170, 260), fill="#f4f4f6")
    d.ellipse((520, 90, 650, 220), fill="#aaaabb")
    y = 320
    while y < 2250:
        mine, n, w = dice.random() < 0.5, dice.randint(1, 3), dice.randint(400, 800)
        x = 1130 - w if mine else 40
        d.rounded_rectangle((x, y, x + w, y + 40 + 60 * n), 40, fill="#0a84ff" if mine else "#e9e9eb")
        for j in range(n):
            d.text((x + 30, y + 20 + 60 * j), words(w // 130), fill="white" if mine else "black", font=font(42))
        y += 64 + 60 * n
    im.save(out / f"chat{k}__orig.png")
    im, d = blank((1654, 2339), "white")  # a page
    d.text((180, 120), "Quarterly report", fill="black", font=font(44))
    for j in range(44):
        d.text((180, 220 + 44 * j), words(15 if (j + 1) % 9 else dice.randint(3, 10)), fill="#111111", font=font(32))
    im.save(out / f"page{k}__orig.jpg", quality=92)
    im, d = blank((1170, 2532), "#3a7bd5")  # an app with other numbers in it
    d.text((470, 380), f"{dice.randint(38, 96)}°", fill="white", font=font(190))
    for j in range(10):
        d.rounded_rectangle((50, 900 + j * 150, 1120, 1030 + j * 150), 24, fill="#5b95e5")
        d.text((640, 938 + j * 150), f"{dice.randint(35, 60)}°   {dice.randint(60, 99)}°", fill="white", font=font(50))
    im.save(out / f"weather{k}__orig.png")
    im, d = blank((1920, 1080), "#12263a")  # a slide
    d.rectangle((0, 0, 1920, 24), fill="#f4b860")
    d.text((120, 110), words(5).title(), fill="white", font=font(84))
    for j in range(5):
        d.text((190, 320 + 120 * j), words(8), fill="#ddddee", font=font(50))
    im.save(out / f"slide{k}__orig.jpg", quality=92)
    im, d = blank((1200, 1200), "white")  # a logo in another colour
    d.ellipse((200, 200, 1000, 1000), fill=tuple(np.random.default_rng(k).integers(40, 220, 3).tolist()))
    d.rectangle((520, 380, 680, 820), fill="white")
    im.save(out / f"logo{k}__orig.jpg", quality=92)

# two moments of one scene, squeezed as chat apps do: only something small has moved
for name, a in {"astronaut": data.astronaut(), "coffee": data.coffee(), "cat": data.chelsea(), "rocket": data.rocket(), "moon": np.stack([data.moon()] * 3, axis=-1)}.items():
    im = Image.fromarray(a).resize((1200, round(1200 * a.shape[0] / a.shape[1])))
    for part in (0.05, 0.08, 0.12, 0.2):
        s = int(1200 * part)
        thing = Image.fromarray(np.asarray(im.crop((600, 300, 600 + s, 300 + s)).rotate(90))[:, :, ::-1])
        for k, x in enumerate((0.15, 0.65)):
            o = im.copy()
            o.paste(thing, (int(1200 * x), 250))
            seen = np.asarray(o) + rng.normal(0, 3, (o.height, o.width, 1))
            Image.fromarray(seen.clip(0, 255).astype(np.uint8)).save(out / f"{name}{part}{k}__orig.jpg", quality=60)
