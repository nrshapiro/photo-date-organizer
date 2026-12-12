"""
cli.py -- command-line entry point for Photo Date Organizer.

    photo-date-organizer "D:\\Photos\\To Sort" --recurse --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, core


def main(argv=None) -> int:
    print(f"Photo Date Organizer v{__version__}")

    ap = argparse.ArgumentParser(
        prog="photo-date-organizer",
        description="Split a folder's photos/videos into yyyy-mm-dd subfolders by capture date.",
    )
    ap.add_argument("folder", type=Path, help="Folder to sort (sorted in place)")
    ap.add_argument("--recurse", action="store_true", help="Also scan subfolders")
    ap.add_argument(
        "--per-subfolder", action="store_true",
        help=(
            "Treat each immediate subfolder of FOLDER as its own sort target "
            "(e.g. a folder of year folders: each year's photos get sorted "
            "into yyyy-mm-dd folders underneath that year, not pooled together)."
        ),
    )
    ap.add_argument(
        "--organize-by-year", action="store_true",
        help=(
            "Nest each yyyy-mm-dd folder under a year folder, e.g. "
            "2026/2026-06-15 instead of 2026-06-15 directly in FOLDER. "
            "Off by default."
        ),
    )
    ap.add_argument(
        "--no-location", action="store_true",
        help="Skip the offline city lookup; use plain yyyy-mm-dd folder names",
    )
    ap.add_argument(
        "--dry-run", action="store_true",
        help="Show what would happen without moving anything",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    if not args.folder.is_dir():
        print(f"Not a folder: {args.folder}", file=sys.stderr)
        return 1

    if not args.no_location and not core._HAVE_GEOCODER:
        print("(reverse_geocoder not installed -- location suffixes disabled)", file=sys.stderr)

    if args.per_subfolder:
        result = core.organize_each_subfolder(
            args.folder, recurse=args.recurse, add_location=not args.no_location,
            dry_run=args.dry_run, organize_by_year=args.organize_by_year,
        )
    else:
        decisions, date_groups = core.plan_run(
            args.folder, recurse=args.recurse, add_location=not args.no_location,
            organize_by_year=args.organize_by_year,
        )
        result = core.execute_run(
            args.folder, decisions, date_groups, dry_run=args.dry_run,
            organize_by_year=args.organize_by_year,
        )

    label = "Would create" if args.dry_run else "Created/used"
    print(f"\n{label} {len(result.folders_created)} date folder(s):")
    for name in sorted(result.counts_by_folder):
        print(f"  {name}  ({result.counts_by_folder[name]} file(s))")

    verb = "Would move" if args.dry_run else "Moved"
    print(f"\n{verb} {result.moved} file(s).")
    if result.errors:
        print(f"{len(result.errors)} error(s):")
        for p, msg in result.errors:
            print(f"  {p.name}: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
