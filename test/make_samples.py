"""Makes test photos. Same text before "__" = same photo, unless the part after starts with NEG
(a second shot of the same scene, which must NOT be matched)."""
import io
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pillow_heif, piexif, skimage, sklearn
pillow_heif.register_heif_opener()
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
sk = os.path.dirname(skimage.__file__) + '/data/'; sl = os.path.dirname(sklearn.__file__) + '/datasets/images/'
src = {n.split('.')[0]: sk + n for n in ['astronaut.png','chelsea.png','coffee.png','motorcycle_left.png','motorcycle_right.png','rocket.jpg',
  'hubble_deep_field.jpg','retina.jpg','ihc.png','camera.png','coins.png','brick.png','grass.png','gravel.png','moon.png','page.png']}
src.update(china=sl + 'china.jpg', flower=sl + 'flower.jpg')
W, H = 1600, 1200
def save(im, name, **k): im.save(os.path.join(out, name), **k)
def crop_warp(im, dx=0, dy=0, rot=0, zoom=1.0):
    w, h = im.size
    r = im.rotate(rot, resample=Image.BICUBIC, translate=(dx * w, dy * h)); m = 0.04
    cw, ch = w * (1 - 2 * m) / zoom, h * (1 - 2 * m) / zoom
    return r.crop((int((w - cw) / 2), int((h - ch) / 2), int((w + cw) / 2), int((h + ch) / 2))).resize((w, h), Image.LANCZOS)
rng = random.Random(4)
for n, p in src.items():
    im = Image.open(p).convert('RGB')
    s = max(W / im.width, 1); im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    base = crop_warp(im); ex = piexif.dump({'0th': {piexif.ImageIFD.Make: b'Canon', piexif.ImageIFD.Orientation: 1}, 'Exif': {piexif.ExifIFD.DateTimeOriginal: b'2023:07:04 10:11:12'}})
    w, h = base.size
    save(base, f'{n}__orig.jpg', quality=94, exif=ex)
    save(base, f'{n}__q30.jpg', quality=30)
    save(base.resize((w // 2, h // 2), Image.LANCZOS), f'{n}__half.jpg', quality=80)
    save(base.resize((w // 5, h // 5), Image.BICUBIC), f'{n}__small.jpg', quality=60)
    save(base.resize((160, round(160 * h / w)), Image.BILINEAR), f'{n}__tiny.jpg', quality=70)
    save(base, f'{n}__webp.webp', quality=65)
    save(base, f'{n}__png.png'); save(base, f'{n}__bmp.bmp'); save(base, f'{n}__tif.tif')
    save(base, f'{n}__heic.heic', quality=55); save(base, f'{n}__avif.avif', quality=55)
    save(base.rotate(90, expand=True), f'{n}__exifrot.jpg', quality=88, exif=piexif.dump({'0th': {piexif.ImageIFD.Orientation: 6}}))
    # chat-app style: shrink, crush, enlarge again
    b = io.BytesIO(); base.resize((w // 3, h // 3)).save(b, 'JPEG', quality=45); save(Image.open(b).resize((w * 2 // 3, h * 2 // 3), Image.BICUBIC), f'{n}__chat.jpg', quality=70)
    save(crop_warp(im, dx=.006), f'{n}__NEGshift06.jpg', quality=92)
    save(crop_warp(im, dx=.012, dy=.008), f'{n}__NEGshift12.jpg', quality=92)
    save(crop_warp(im, rot=1.0), f'{n}__NEGrot1.jpg', quality=92)
    save(crop_warp(im, zoom=1.03), f'{n}__NEGzoom3.jpg', quality=92)
    save(base.convert('L').convert('RGB'), f'{n}__NEGbw.jpg', quality=92) if n not in ('camera','coins','brick','grass','gravel','moon','page','retina','hubble_deep_field') else None
    m = base.copy(); bw, bh = w // 9, h // 7   # one thing in the scene moved
    x, y = w // 3, h // 3; patch = base.crop((x, y, x + bw, y + bh)); other = base.crop((w - bw - 60, h - bh - 60, w - 60, h - 60))
    m.paste(patch, (x + bw // 2, y + 10)); m.paste(other, (x - bw // 2, y)); save(m, f'{n}__NEGmoved.jpg', quality=92)
# pages of text: different words, same layout
f = ImageFont.load_default(26)
words = 'the invoice total receipt meeting river blue seven market order number window garden street paper'.split()
for k in range(6):
    pg = Image.new('RGB', (1240, 1754), 'white'); d = ImageDraw.Draw(pg)
    for l in range(38): d.text((110, 110 + l * 40), ' '.join(rng.choice(words) for _ in range(11)), fill='black', font=f)
    save(pg, f'textpage{k}__orig.png'); save(pg.resize((620, 877), Image.LANCZOS), f'textpage{k}__half.jpg', quality=70)
for k, c in enumerate([(0, 0, 0), (3, 3, 4), (250, 250, 250), (120, 130, 140)]): save(Image.new('RGB', (1600, 1200), c), f'blank{k}__orig.jpg')
