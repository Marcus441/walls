#!/usr/bin/env python3
"""Rate how closely wallpapers conform to base16 colour schemes.

Each image is reduced to a small set of weighted colours. A scheme's score is
based on the average perceptual (OKLab) distance from those colours to the
nearest of the scheme's 16 colours: 100 means every pixel is a palette colour.
"""

import argparse
import io
import math
import os
import re
import sys
import tarfile
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image

SCHEMES_URL = (
    "https://codeload.github.com/tinted-theming/schemes/tar.gz/refs/heads/spec-0.11"
)
CACHE = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "walls"
    / "base16-schemes.tar.gz"
)
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
KEYS = [f"base{i:02X}" for i in range(16)]
COLOR_RE = re.compile(
    r"^\s*(base0[0-9a-f])\s*:\s*[\"']?#?([0-9a-f]{6})\b", re.IGNORECASE | re.MULTILINE
)
FALLOFF = 0.12  # OKLab distance at which the score drops to 37
ACCENT_RADIUS = 0.08  # an accent is "present" if an image colour is this close
ACCENT_MIN_SHARE = 0.001  # ignore colours covering less of the image than this


class SchemeError(Exception):
    pass


def oklab(rgb):
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in (v / 255 for v in rgb)
    )
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
    )


def parse_scheme(text):
    """Return 16 OKLab colours in base00..base0F order, or None if incomplete."""
    found = {k.lower(): v for k, v in COLOR_RE.findall(text)}
    if any(k.lower() not in found for k in KEYS):
        return None
    return [oklab(bytes.fromhex(found[k.lower()])) for k in KEYS]


def download_schemes():
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(SCHEMES_URL, timeout=30) as response:
        data = response.read()
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(CACHE)


def load_schemes(refresh=False):
    if refresh or not CACHE.exists():
        download_schemes()
    schemes = {}
    # Members are read in memory; nothing is extracted to disk.
    with tarfile.open(fileobj=io.BytesIO(CACHE.read_bytes())) as tar:
        for member in tar:
            path = Path(member.name)
            if member.isfile() and path.parent.name == "base16" and path.suffix == ".yaml":
                palette = parse_scheme(tar.extractfile(member).read().decode("utf-8"))
                if palette:
                    schemes[path.stem] = palette
    return schemes


def select_schemes(names=None, refresh=False):
    """Return the named schemes (names or YAML files), or all of them."""
    files = [n for n in names or [] if Path(n).is_file()]
    schemes = {}
    for name in files:
        palette = parse_scheme(Path(name).read_text(encoding="utf-8"))
        if not palette:
            raise SchemeError(f"not a complete base16 scheme: {name}")
        schemes[Path(name).stem] = palette
    if names and len(files) == len(names) and not refresh:
        return schemes
    try:
        available = load_schemes(refresh)
    except (OSError, tarfile.TarError) as error:
        raise SchemeError(f"could not load schemes: {error}") from error
    if not names:
        return available
    for name in names:
        if name not in files:
            if name not in available:
                raise SchemeError(f"unknown scheme: {name}")
            schemes[name] = available[name]
    return schemes


def image_colors(path):
    """Return [(OKLab colour, share of image)]."""
    with Image.open(path) as img:
        img.draft("RGB", (512, 512))  # fast JPEG downscaling
        img = img.convert("RGBA")
        img.thumbnail((256, 256))
        flat = Image.new("RGBA", img.size, "black")
        flat.alpha_composite(img)
    small = flat.convert("RGB").quantize(128, method=Image.Quantize.MEDIANCUT)
    palette = small.getpalette()
    total = small.width * small.height
    return [
        (oklab(palette[i * 3 : i * 3 + 3]), count / total)
        for count, i in small.getcolors()
    ]


def rate(colors, palette):
    """Return (score 0-100, number of the 8 accents present in the image)."""
    distance = sum(
        share * min(math.dist(color, p) for p in palette) for color, share in colors
    )
    visible = [color for color, share in colors if share >= ACCENT_MIN_SHARE]
    accents = sum(
        any(math.dist(color, accent) <= ACCENT_RADIUS for color in visible)
        for accent in palette[8:]
    )
    return 100 * math.exp(-distance / FALLOFF), accents


def is_dark(palette):
    """A scheme is dark if its background is darker than its text."""
    return palette[0][0] < palette[5][0]


def rank(colors, schemes, variant="auto"):
    """Return [(score, accents, scheme name)], best first."""
    if variant == "auto":
        lightness = sum(color[0] * share for color, share in colors)
        # Mid-brightness images can suit either, so only filter the clear cases.
        variant = "dark" if lightness < 0.4 else "light" if lightness > 0.7 else "any"
    return sorted(
        (
            (*rate(colors, palette), name)
            for name, palette in schemes.items()
            if variant == "any" or is_dark(palette) == (variant == "dark")
        ),
        reverse=True,
    )


def load_image(path):
    """Return (path, colours, error) so one bad file does not stop a batch."""
    try:
        return path, image_colors(path), None
    except (OSError, Image.DecompressionBombError) as error:
        return path, None, error


def load_images(paths):
    workers = min(4, os.cpu_count() or 1, len(paths))
    if workers < 2:
        yield from map(load_image, paths)
        return
    with ProcessPoolExecutor(workers) as pool:
        yield from pool.map(load_image, paths)


def find_images(paths):
    for path in paths:
        if path.is_dir():
            yield from sorted(
                p for p in path.rglob("*") if p.suffix.lower() in IMAGE_TYPES
            )
        else:
            yield path


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="images or directories")
    parser.add_argument(
        "-s",
        "--scheme",
        action="append",
        help="scheme name (e.g. nord) or path to a base16 YAML file; repeatable",
    )
    parser.add_argument("-n", "--top", type=int, default=10, help="results to show")
    parser.add_argument(
        "--variant",
        choices=("auto", "dark", "light", "any"),
        default="auto",
        help="schemes to consider without --scheme; auto follows image brightness",
    )
    parser.add_argument(
        "--refresh", action="store_true", help="download the schemes again"
    )
    args = parser.parse_args()

    for path in args.paths:
        if not path.exists():
            parser.error(f"no such file or directory: {path}")

    try:
        schemes = select_schemes(args.scheme, args.refresh)
    except SchemeError as error:
        parser.error(str(error))

    results = []
    for path, colors, error in load_images(list(find_images(args.paths))):
        if error:
            print(f"skipping {path}: {error}", file=sys.stderr)
            continue
        variant = "any" if args.scheme else args.variant
        ranked = [(*result, path) for result in rank(colors, schemes, variant)]
        if args.scheme:
            results += ranked  # rank images against the chosen schemes
        else:
            print(f"\n{path}")
            for score, accents, name, _ in ranked[: args.top]:
                print(f"  {score:5.1f}  accents {accents}/8  {name}")

    for score, accents, name, path in sorted(results, reverse=True)[: args.top]:
        print(f"{score:5.1f}  accents {accents}/8  {name}  {path}")


if __name__ == "__main__":
    main()
