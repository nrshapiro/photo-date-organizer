# photo-date-organizer

Splits the contents of a folder into `yyyy-mm-dd` subfolders by each photo
or video's **capture** date — not its filesystem modified/created date,
which for photos downloaded from Google Photos is often just the download
time, not when the photo was actually taken.

The date comes from, in order of trust:

1. **EXIF `DateTimeOriginal`** (images only)
2. **A date embedded in the filename itself** — Pixel/Google Photos name
   their files `PXL_20260615_143022123.jpg`, `IMG_20260615_...`,
   `VID_20260615_...`, which already carries the real capture date
3. **The file's modified time**, as a last resort

A photo and anything sharing its base filename — a motion-photo video, an
`.xmp` sidecar, a Google-Takeout-style `.json` sidecar — move together,
using whichever one has the most trustworthy date.

**Bonus:** when a photo carries EXIF GPS coordinates, the folder name gets
a recognized-location suffix via an **offline** reverse-geocode (no
network call, no API key needed) — e.g. `2026-06-15 Schenectady New York`.
Photos with no GPS data just get the plain date folder.

Re-running on a folder you've already sorted is safe: it reuses the
existing dated folder (with or without a location suffix) instead of
making a duplicate, and with `--recurse`/"Include subfolders" it won't
re-descend into folders it already created.

**Already organized by year (or any other top-level grouping)?**
`--per-subfolder`/"Each subfolder is its own batch" treats every immediate
subfolder of the folder you point it at as its own independent sort
target, instead of pooling everything into one flat set of date folders.
Point it at a parent of year folders (`Photos/2023/`, `Photos/2024/`, ...)
and each year gets its own photos sorted into `yyyy-mm-dd` folders
*underneath that year* — `Photos/2023/2023-06-15/`,
`Photos/2024/2024-01-02/` — nothing crosses from one year into another.

**Want that year-grouping produced automatically, from a flat mix of
years?** `--organize-by-year`/"Group dated folders by year" (off by
default) nests each `yyyy-mm-dd` folder under a year folder as it sorts —
`2026-06-15` becomes `2026/2026-06-15` — instead of putting it directly
in the folder you pointed the tool at. This is the reverse direction of
`--per-subfolder` above: that one *assumes* the tree is already grouped
by year and sorts within each group; this one *creates* the year
grouping as part of the sort.

Comes in two forms, sharing the same underlying logic:

- **A desktop app** — double-click, choose a folder, click Sort Folder.
  No terminal, no Python.
- **A command-line tool** — for scripted/batch use.

Both are Windows only for now.

---

## For anyone just running this tool

**No Python install needed.** Grab the latest build from this repo's
[Releases page](../../releases/latest) (or the **Actions** tab for the
newest build from `main`, if there isn't a tagged release yet):

- **Desktop app:** `Photo-Date-Organizer-GUI-Windows` →
  `Photo-Date-Organizer-GUI.exe`
- **Command line:** `photo-date-organizer-windows` →
  `photo-date-organizer.exe`

Double-click the GUI to open it. Windows may show a "Windows protected
your PC" SmartScreen warning the first time — this is a well-known false
positive for unsigned PyInstaller apps like this one. Click **More info**,
then **Run anyway**.

In the app: **Browse...** to pick the folder, leave **Dry run** checked
for your first look at what it would do, then click **Sort Folder**.
Uncheck **Dry run** and run again once you're happy with the preview.

### Command line

```
photo-date-organizer "D:\Photos\To Sort"              # preview is NOT the default here --
photo-date-organizer "D:\Photos\To Sort" --dry-run    # use --dry-run explicitly to preview first
photo-date-organizer "D:\Photos\To Sort" --recurse     # also sort subfolders
photo-date-organizer "D:\Photos\To Sort" --no-location # skip the location suffix
photo-date-organizer "D:\Photos" --per-subfolder        # sort each year/album separately (see above)
photo-date-organizer "D:\Photos\To Sort" --organize-by-year # nest each date folder under its year
```

Run `photo-date-organizer --help` for the full flag list.

---

## For development

### Requirements

- Python 3.9+

### Install from source

```bash
pip install -e ".[dev]"
```

This installs both commands — `photo-date-organizer` (CLI) and
`photo-date-organizer-gui` (desktop app) — plus `pytest`, `pyinstaller`,
and `PyQt6` for development/building.

Run the GUI from source directly with:

```bash
photo-date-organizer-gui
```

### Building the executable yourself

Normally you don't need to — GitHub Actions builds both (the CLI exe and
the GUI exe) automatically on every push to `main`, and the results show
up under the **Actions** tab (or **Releases**, for tagged versions). Grab
the build from there rather than building locally, unless you're changing
the code and need to test something.

The build commands themselves (see `.github/workflows/build.yml` for the
exact, current versions):

```powershell
# CLI -- from src/run_photo_date_organizer.py, a thin wrapper (PyInstaller
# needs a plain top-level script; running cli.py directly would break its
# internal relative imports). --collect-data reverse_geocoder bundles that
# package's offline city-lookup data file into the exe.
pyinstaller --onefile --name photo-date-organizer --paths src `
  --collect-data reverse_geocoder src/run_photo_date_organizer.py

# GUI -- same wrapper idea, plus --windowed (no console window)
pyinstaller --onefile --windowed --name Photo-Date-Organizer-GUI --paths src `
  --collect-data reverse_geocoder src/run_photo_date_organizer_gui.py
```

## Releasing a new version

Before tagging, bump the version number in two places so it matches the
tag you're about to create (nothing does this automatically):

- `src/photo_date_organizer/__init__.py` — `__version__ = "X.Y.Z"`
- `pyproject.toml` — `version = "X.Y.Z"`

Then tag that commit `vX.Y.Z` and push the tag — GitHub Actions builds
both artifacts and attaches them to a new Release automatically:

```bash
git tag v1.0.0
git push origin v1.0.0
```

## Development / tests

```bash
pip install -e ".[dev]"
pytest
```
