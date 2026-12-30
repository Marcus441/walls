#!/usr/bin/env python3
"""Sort wallpapers by resolution, and group them by base16 theme."""

import argparse
import filecmp
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

import theme_match

REPO = Path(__file__).resolve().parent.parent
TARGET_DIR = REPO / "walled_tiers"
THEMES_DIR = REPO / "walled_themes"
IGNORE = {".git", ".github", TARGET_DIR.name, THEMES_DIR.name}

# Minimum width of each tier. The order does not matter.
TIERS = {
    "8k": 7680,
    "5k": 5120,
    "4k": 3840,
    "1440p": 2560,
    "1080p": 1920,
    "low_res": 0,
}


def get_tier(path):
    """Return the highest tier the image qualifies for, or None if unreadable."""
    try:
        with Image.open(path) as img:
            width = img.width
    except (OSError, Image.DecompressionBombError) as error:
        print(f"skipping {path}: {error}", file=sys.stderr)
        return None
    return max((t for t in TIERS if width >= TIERS[t]), key=TIERS.get)


def place(source, dest, action, dry_run):
    """Copy or move source to dest without ever overwriting a file."""
    if dest.exists():
        if action == "move" or not filecmp.cmp(source, dest, shallow=False):
            print(f"skipping {source}: {dest} already exists", file=sys.stderr)
        return False
    print(f"{action} {source} -> {dest}")
    if not dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.move if action == "move" else shutil.copy2)(source, dest)
    return True


def report(counts, verb, dry_run):
    for tier in sorted(TIERS, key=TIERS.get, reverse=True):
        if counts[tier]:
            print(f"{tier}: {counts[tier]}")
    print(f"{counts.total()} images {'would be ' if dry_run else ''}{verb}.")


def import_images(args):
    """Copy new images into <target>/<tier>/<parent folder>/."""
    counts = Counter()
    for path in theme_match.find_images([args.source]):
        folders = path.relative_to(args.source).parts[:-1]
        if IGNORE.intersection(folders):
            continue
        tier = get_tier(path)
        if tier:
            category = folders[-1] if folders else "unsorted"
            dest = args.target / tier / category / path.name
            counts[tier] += place(path, dest, "copy", args.dry_run)
    report(counts, "copied", args.dry_run)


def resort(args):
    """Move images already in <target> whose tier no longer matches TIERS."""
    counts = Counter()
    for path in theme_match.find_images([args.target]):
        current, *rest = path.relative_to(args.target).parts
        if not rest:
            continue
        tier = get_tier(path)
        if tier and tier != current:
            dest = args.target.joinpath(tier, *rest)
            counts[tier] += place(path, dest, "move", args.dry_run)
    report(counts, "moved", args.dry_run)


def group_by_theme(args):
    """Link every image into <output>/<theme>/<tier>/<category>/."""
    schemes = theme_match.select_schemes(args.scheme, args.refresh)
    images = [
        p
        for p in theme_match.find_images([args.target])
        if len(p.relative_to(args.target).parts) > 1
    ]
    links = {}
    counts = Counter()
    for path, colors, error in theme_match.load_images(images):
        if error:
            print(f"skipping {path}: {error}", file=sys.stderr)
            continue
        variant = "any" if args.scheme else "auto"
        score, _, theme = theme_match.rank(colors, schemes, variant)[0]
        if score < args.min_score:
            theme = "unmatched"
        links[args.output / theme / path.relative_to(args.target)] = path
        counts[theme] += 1

    if not args.dry_run:
        # Replace links from an earlier run, but never touch real files.
        if args.output.is_dir():
            for old in args.output.rglob("*"):
                if old.is_symlink():
                    old.unlink()
        for link, path in links.items():
            if link.exists():
                print(f"skipping {link}: not a link", file=sys.stderr)
                continue
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(
                os.path.relpath(path.resolve(), link.parent.resolve())
            )
        for folder, _, _ in os.walk(args.output, topdown=False):
            if not os.listdir(folder):
                os.rmdir(folder)

    for theme, count in counts.most_common():
        print(f"{theme}: {count}")
    print(f"{counts.total()} images {'would be ' if args.dry_run else ''}linked.")


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--target", type=Path, default=TARGET_DIR, help="tier directory"
    )
    common.add_argument(
        "--dry-run", action="store_true", help="show what would happen"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)

    sub = commands.add_parser(
        "import", parents=[common], help="copy new images into tiers (default)"
    )
    sub.add_argument("--source", type=Path, default=Path("."))
    sub.set_defaults(run=import_images)

    sub = commands.add_parser(
        "resort", parents=[common], help="move existing images to the right tier"
    )
    sub.set_defaults(run=resort)

    sub = commands.add_parser(
        "themes", parents=[common], help="group existing images by base16 theme"
    )
    sub.add_argument("--output", type=Path, default=THEMES_DIR)
    sub.add_argument(
        "-s", "--scheme", action="append", help="only use this scheme; repeatable"
    )
    sub.add_argument(
        "--min-score",
        type=float,
        default=70,
        help="weaker matches go in 'unmatched' (default: 70)",
    )
    sub.add_argument("--refresh", action="store_true", help="download schemes again")
    sub.set_defaults(run=group_by_theme)

    args = parser.parse_args(sys.argv[1:] or ["import"])
    for folder in (args.target, getattr(args, "source", args.target)):
        if folder is not args.target or args.run is not import_images:
            if not folder.is_dir():
                parser.error(f"no such directory: {folder}")
    try:
        args.run(args)
    except theme_match.SchemeError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
