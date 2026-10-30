#!/usr/bin/env python3
"""Renders the car brand icons Showcase can show in CarPlay.

Each icon/cars/<slug>.svg (from Simple Icons, CC0) becomes a white logo on
the same dark rounded tile as the default Showcase icon, at the two sizes the
iPhone asks for, icon/generated/cars/<slug>-104.png and <slug>-120.png, and
at 240 for Showcase's own screens.
brands.txt lists "slug<TAB>name" in display order for the picker.

Needs rsvg-convert and Pillow. Run it after adding or changing an SVG.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

from PIL import Image, ImageChops, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'icon/cars'
OUT = ROOT / 'icon/generated/cars'
SIZES = (104, 120, 240)   # 104 and 120 for the iPhone, 240 for Showcase's own screens
SCALE = 4                   # draw big, then downsample for clean edges
LOGO_BOX = (0.66, 0.50)     # the logo fits this share of width and height

# Names as the brands write them; anything missing falls back to the SVG title.
NAMES = {'bmw': 'BMW', 'mg': 'MG', 'mini': 'MINI', 'ram': 'RAM', 'skoda': 'Škoda'}


def tile(size):
    """The default icon's tile: a superellipse (n=4 matches its edge to the
    pixel), a grey rim fading downward, and a dark gradient face."""
    big = size * SCALE
    half = big / 2
    mask = Image.new('L', (big, big))
    px = mask.load()
    for y in range(big):
        dy = abs((y + 0.5 - half) / half) ** 4
        if dy >= 1:
            continue
        reach = (1 - dy) ** 0.25 * half
        for x in range(int(half - reach), int(half + reach) + 1):
            if abs((x + 0.5 - half) / half) ** 4 + dy <= 1:
                px[x, y] = 255
    ramp = Image.linear_gradient('L').resize((big, big))
    face = ramp.point(lambda v: 26 - v * 22 // 255)
    rim_shade = ramp.point(lambda v: 74 - v * 30 // 255)
    # Pad before eroding: the filter treats pixels past the border as filled.
    pad = SCALE * 2
    inner = ImageOps.expand(mask, pad).filter(ImageFilter.MinFilter(SCALE * 2 + 1))
    rim = ImageChops.subtract(mask, inner.crop((pad, pad, pad + big, pad + big)))
    face.paste(rim_shade, mask=rim)
    face = Image.merge('RGB', (face,) * 3)
    face.putalpha(mask)
    return face


def logo(svg, box_w, box_h):
    """The SVG in white, as large as fits the box."""
    text = svg.read_text()
    text = re.sub(r'<title>.*?</title>', '', text)
    text = text.replace('<svg ', '<svg fill="#ffffff" ', 1)
    with tempfile.NamedTemporaryFile('w', suffix='.svg') as tmp:
        tmp.write(text)
        tmp.flush()
        png = subprocess.run(['rsvg-convert', '-w', str(box_w * 2), '-h', str(box_w * 2),
                              '--keep-aspect-ratio', tmp.name],
                             capture_output=True, check=True).stdout
    with tempfile.NamedTemporaryFile(suffix='.png') as out:
        out.write(png)
        out.flush()
        image = Image.open(out.name).convert('RGBA')
        image.load()
    image = image.crop(image.getchannel('A').getbbox())
    ratio = min(box_w / image.width, box_h / image.height)
    return image.resize((round(image.width * ratio), round(image.height * ratio)), Image.LANCZOS)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    brands = []
    for svg in sorted(SOURCE.glob('*.svg')):
        slug = svg.stem
        title = re.search(r'<title>(.*?)</title>', svg.read_text())
        brands.append((slug, NAMES.get(slug, title.group(1) if title else slug.title())))
        for size in SIZES:
            big = size * SCALE
            face = tile(size)
            mark = logo(svg, round(big * LOGO_BOX[0]), round(big * LOGO_BOX[1]))
            face.alpha_composite(mark, ((big - mark.width) // 2, (big - mark.height) // 2))
            face.resize((size, size), Image.LANCZOS).save(OUT / f'{slug}-{size}.png', optimize=True)
    # Sort Škoda with the S's, not after Z.
    brands.sort(key=lambda b: unicodedata.normalize('NFD', b[1]).encode('ascii', 'ignore').lower())
    (OUT / 'brands.txt').write_text(''.join(f'{slug}\t{name}\n' for slug, name in brands))
    print(f'{len(brands)} brands into {OUT.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
