"""
core.py -- Photo Date Organizer core logic.

Splits the contents of a folder into date-named subfolders based on each
file's *capture* date, not its filesystem modified/created date (which,
for photos downloaded from Google Photos, is often just the download
time). The waterfall for deciding a date is:

    1. EXIF DateTimeOriginal / DateTimeDigitized / DateTime (images only)
    2. A date embedded in the filename itself (Pixel's own naming, e.g.
       PXL_20260615_143022123.jpg, or Google Photos' IMG_20260615_...,
       VID_20260615_...)
    3. The file's modified time, as a last resort.

Files that share a base filename (e.g. a photo and its motion-photo
video, or an .xmp/.json sidecar) are kept together and moved as a group,
using whichever of them has the most trustworthy date.

Bonus: if a photo carries EXIF GPS coordinates, this does an *offline*
reverse-geocode (via the `reverse_geocoder` package -- no network call,
no API key) to find the nearest city, and uses it as a " City ST"/
" City CC" suffix on the date folder, e.g. "2026-06-15 Schenectady NY".

This module is the shared logic used by both cli.py (the command-line
tool) and gui.py (the desktop app) -- it has no CLI or GUI dependency
of its own.
"""

from __future__ import annotations

import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

try:
    import reverse_geocoder as rg
    _HAVE_GEOCODER = True
except ImportError:
    _HAVE_GEOCODER = False

# ---------------------------------------------------------------------------
# File types handled. Anything else in the folder is left untouched.
# ---------------------------------------------------------------------------
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".dng", ".webp",
    ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2",
}
VIDEO_EXTS = {".mp4", ".mov", ".3gp", ".m4v"}
SIDECAR_EXTS = {".xmp", ".json"}  # tag along with their base photo/video
HANDLED_EXTS = IMAGE_EXTS | VIDEO_EXTS | SIDECAR_EXTS

# DateTimeOriginal/DateTimeDigitized live in the Exif SubIFD (0x8769), not
# the top-level IFD0 that Image.getexif() returns directly.
_EXIF_SUBIFD = 0x8769
_GPS_IFD = 0x8825
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_DATETIME = 306

# Matches a date (and optionally a time) embedded in a Pixel/Google Photos
# filename, e.g. PXL_20260615_143022123.jpg, IMG_20260615_143022.jpg,
# VID_20260615_143022.mp4, 20260615_143022.jpg.
_FILENAME_DATE_RE = re.compile(
    r"(?:^|[A-Za-z_])(\d{4})(\d{2})(\d{2})[_-]?(\d{2})?(\d{2})?(\d{2})?"
)


@dataclass
class FileDecision:
    path: Path
    capture_dt: Optional[datetime]
    date_source: str  # "exif" | "filename" | "mtime" | "none"
    location: Optional[str] = None  # e.g. "Schenectady New York" or "Paris FR"


@dataclass
class RunResult:
    moved: int = 0
    skipped: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    folders_created: set = field(default_factory=set)
    # folder display name -> number of files placed there
    counts_by_folder: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Date / GPS extraction
# ---------------------------------------------------------------------------

def _read_exif_datetime(path: Path) -> Optional[datetime]:
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None
            sub = exif.get_ifd(_EXIF_SUBIFD)
            raw = (
                sub.get(_TAG_DATETIME_ORIGINAL)
                or sub.get(_TAG_DATETIME_DIGITIZED)
                or exif.get(_TAG_DATETIME)
            )
            if not raw:
                return None
            return datetime.strptime(raw.strip(), "%Y:%m:%d %H:%M:%S")
    except Exception:
        return None


def _read_exif_gps(path: Path) -> Optional[tuple]:
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None
            gps = exif.get_ifd(_GPS_IFD)
            if not gps:
                return None

            def _to_deg(dms, ref):
                d, m, s = (float(x) for x in dms)
                deg = d + m / 60.0 + s / 3600.0
                if ref in ("S", "W"):
                    deg = -deg
                return deg

            lat, lat_ref = gps.get(2), gps.get(1)
            lon, lon_ref = gps.get(4), gps.get(3)
            if lat is None or lon is None:
                return None
            return _to_deg(lat, lat_ref), _to_deg(lon, lon_ref)
    except Exception:
        return None


def _date_from_filename(name: str) -> Optional[datetime]:
    m = _FILENAME_DATE_RE.search(name)
    if not m:
        return None
    year, month, day, hh, mm, ss = m.groups()
    try:
        y, mo, d = int(year), int(month), int(day)
        if not (1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
            return None
        h = int(hh) if hh else 0
        mi = int(mm) if mm else 0
        s = int(ss) if ss else 0
        return datetime(y, mo, d, h, mi, s)
    except ValueError:
        return None


def get_capture_datetime(path: Path) -> tuple:
    """Return (datetime_or_None, source) via the EXIF -> filename -> mtime waterfall."""
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        dt = _read_exif_datetime(path)
        if dt:
            return dt, "exif"
    dt = _date_from_filename(path.name)
    if dt:
        return dt, "filename"
    try:
        return datetime.fromtimestamp(path.stat().st_mtime), "mtime"
    except OSError:
        return None, "none"


_geocode_cache: dict = {}


def resolve_location(lat: float, lon: float) -> Optional[str]:
    """Offline nearest-city lookup -- no network, no API key."""
    if not _HAVE_GEOCODER:
        return None
    key = (round(lat, 3), round(lon, 3))
    if key in _geocode_cache:
        return _geocode_cache[key]
    try:
        # mode=1 forces reverse_geocoder's single-threaded lookup. Its
        # default (mode=2) spawns a multiprocessing worker pool, which
        # under PyInstaller on Windows re-launches the whole frozen exe
        # per worker -- each of which calls this again, spawning more
        # copies recursively. We only ever look up one point at a time
        # here anyway, so the parallel mode bought us nothing.
        result = rg.search((lat, lon), mode=1)[0]
        city = result["name"]
        cc = result["cc"]
        if cc == "US":
            label = f"{city} {result.get('admin1', '')}".strip()
        else:
            label = f"{city} {cc}"
        _geocode_cache[key] = label
        return label
    except Exception:
        return None


def _sanitize_folder_name(name: str) -> str:
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, "")
    return name.strip()


# ---------------------------------------------------------------------------
# Planning (read-only) and execution (moves files)
# ---------------------------------------------------------------------------

def plan_run(
    source: Path,
    recurse: bool = False,
    add_location: bool = True,
    organize_by_year: bool = False,
    progress_cb: Optional[Callable] = None,
):
    """
    Scan `source`, decide a capture date (and optional location) for every
    handled file, and group file-stems by date so that files sharing a
    base filename (RAW+JPEG, a motion-photo video, an .xmp sidecar) move
    together. Does not touch the filesystem.

    organize_by_year must match whatever execute_run() will be called
    with for this same run, so the "already sorted" skip below also
    recognizes this tool's own bare-year container folders (e.g. "2026")
    and doesn't re-descend into them on a later --recurse run.

    Returns (decisions, date_groups) where date_groups maps a "YYYY-MM-DD"
    key (or "Unknown Date") to the list of file paths assigned to it.
    """
    pattern = "**/*" if recurse else "*"

    def _already_sorted_top_level(name: str) -> bool:
        if re.match(r"^\d{4}-\d{2}-\d{2}", name):
            return True
        if organize_by_year and re.match(r"^\d{4}$", name):
            return True
        return False

    files = [
        p for p in source.glob(pattern)
        if p.is_file() and p.suffix.lower() in HANDLED_EXTS
        # never re-descend into folders this tool itself already created
        and not _already_sorted_top_level(p.relative_to(source).parts[0])
    ]

    decisions = []
    for f in files:
        dt, src = get_capture_datetime(f)
        decisions.append(FileDecision(path=f, capture_dt=dt, date_source=src))
        if progress_cb:
            progress_cb(f"Read {f.name}: {src}")

    # Group by (parent folder, effective base name) so siblings travel
    # together: an XMP sidecar shares its stem with its RAW/JPEG (both
    # named "DSC1234.*"), while a Google-Takeout-style JSON sidecar is
    # named after the *whole* original filename ("IMG_1234.jpg.json"),
    # so it needs an extra suffix stripped to reach the same base name.
    def _group_key(p: Path) -> str:
        if p.suffix.lower() == ".json" and len(p.suffixes) >= 2 and p.suffixes[-2].lower() in (IMAGE_EXTS | VIDEO_EXTS):
            return p.with_suffix("").stem
        return p.stem

    by_parent_stem = defaultdict(list)
    for d in decisions:
        by_parent_stem[(d.path.parent, _group_key(d.path))].append(d)

    rank = {"exif": 0, "filename": 1, "mtime": 2, "none": 3}
    date_groups = defaultdict(list)
    for group in by_parent_stem.values():
        best = min(group, key=lambda d: rank[d.date_source])
        date_key = best.capture_dt.strftime("%Y-%m-%d") if best.capture_dt else "Unknown Date"
        for d in group:
            date_groups[date_key].append(d.path)

    if add_location and _HAVE_GEOCODER:
        for date_key, paths in date_groups.items():
            if date_key == "Unknown Date":
                continue
            votes = Counter()
            for p in paths:
                if p.suffix.lower() not in IMAGE_EXTS:
                    continue
                gps = _read_exif_gps(p)
                if gps:
                    label = resolve_location(*gps)
                    if label:
                        votes[label] += 1
            if votes:
                top_label = votes.most_common(1)[0][0]
                path_set = set(paths)
                for d in decisions:
                    if d.path in path_set:
                        d.location = top_label

    return decisions, date_groups


def _folder_name_for_date(dest_root: Path, date_key: str, location: Optional[str]) -> str:
    if date_key == "Unknown Date":
        return "Unknown Date"
    # Reuse an existing dated folder (with or without a location suffix)
    # instead of creating a second folder for the same day on a re-run.
    if dest_root.exists():
        for existing in dest_root.iterdir():
            if existing.is_dir() and existing.name.startswith(date_key):
                return existing.name
    if location:
        return _sanitize_folder_name(f"{date_key} {location}")
    return date_key


def execute_run(
    source: Path,
    decisions,
    date_groups,
    dry_run: bool = False,
    progress_cb: Optional[Callable] = None,
    organize_by_year: bool = False,
) -> RunResult:
    """
    organize_by_year nests each dated folder under a bare-year container
    first, e.g. "2026/2026-06-15" instead of "2026-06-15" directly under
    `source` -- for someone who wants their already-sorted photos grouped
    by year without a separate pass. Off by default: a plain "2026-06-15"
    at the top level is what every earlier version of this tool produces.
    """
    result = RunResult()
    loc_by_path = {d.path: d.location for d in decisions}

    for date_key, paths in sorted(date_groups.items()):
        locations = Counter(loc_by_path[p] for p in paths if loc_by_path.get(p))
        location = locations.most_common(1)[0][0] if locations else None

        if organize_by_year and date_key != "Unknown Date":
            year_dir = source / date_key[:4]
            folder_name = _folder_name_for_date(year_dir, date_key, location)
            dest_dir = year_dir / folder_name
            display_name = f"{date_key[:4]}/{folder_name}"
        else:
            folder_name = _folder_name_for_date(source, date_key, location)
            dest_dir = source / folder_name
            display_name = folder_name

        if not dry_run:
            dest_dir.mkdir(parents=True, exist_ok=True)
        result.folders_created.add(display_name)
        result.counts_by_folder[display_name] = result.counts_by_folder.get(display_name, 0) + len(paths)

        for p in paths:
            if p.parent == dest_dir:
                continue  # already in the right place (e.g. a re-run)
            dest_path = dest_dir / p.name
            if dest_path.exists():
                base, ext = p.stem, p.suffix
                n = 2
                while (dest_dir / f"{base}_{n}{ext}").exists():
                    n += 1
                dest_path = dest_dir / f"{base}_{n}{ext}"
            try:
                if progress_cb:
                    progress_cb(f"Move {p.name} -> {display_name}/")
                if not dry_run:
                    shutil.move(str(p), str(dest_path))
                result.moved += 1
            except Exception as e:
                result.errors.append((p, str(e)))

    return result


def organize_each_subfolder(
    parent: Path,
    recurse: bool = False,
    add_location: bool = True,
    dry_run: bool = False,
    progress_cb: Optional[Callable] = None,
    organize_by_year: bool = False,
) -> RunResult:
    """
    Treat each immediate subfolder of `parent` as its own independent sort
    target, instead of pooling every file under `parent` into one flat set
    of date folders. For a tree organized by year --

        Photos/2023/..., Photos/2024/..., Photos/2025/...

    -- pointing this at Photos/ sorts each year's own photos into
    yyyy-mm-dd folders *underneath that year* (Photos/2023/2026-03-12/,
    Photos/2024/2026-07-04/, ...), never moving a file out of its year.
    `recurse` still controls whether each year is scanned recursively
    within itself (e.g. if a year folder has its own sub-albums).
    """
    aggregate = RunResult()
    children = sorted(p for p in parent.iterdir() if p.is_dir())
    for child in children:
        if progress_cb:
            progress_cb(f"--- {child.name}/ ---")
        decisions, date_groups = plan_run(
            child, recurse=recurse, add_location=add_location,
            organize_by_year=organize_by_year, progress_cb=progress_cb,
        )
        if not date_groups:
            continue
        result = execute_run(
            child, decisions, date_groups, dry_run=dry_run,
            organize_by_year=organize_by_year, progress_cb=progress_cb,
        )
        aggregate.moved += result.moved
        aggregate.errors.extend(result.errors)
        for name in result.folders_created:
            aggregate.folders_created.add(f"{child.name}/{name}")
        for name, count in result.counts_by_folder.items():
            key = f"{child.name}/{name}"
            aggregate.counts_by_folder[key] = aggregate.counts_by_folder.get(key, 0) + count
    return aggregate
