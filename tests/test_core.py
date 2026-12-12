"""
Regression tests for photo_date_organizer.core, run on every push by
the GitHub Actions workflow -- these catch a date/grouping/location
logic bug before anyone downloads and runs the built exe.
"""

import os
import time
from datetime import datetime
from pathlib import Path

import piexif
import pytest
from PIL import Image

from photo_date_organizer import core


def _to_dms(deg: float):
    deg = abs(deg)
    d = int(deg)
    m_float = (deg - d) * 60
    m = int(m_float)
    s = (m_float - m) * 60
    return ((d, 1), (m, 1), (int(round(s * 100)), 100))


def make_jpg(folder: Path, name: str, dt_str: str | None = None, gps: tuple | None = None) -> Path:
    img = Image.new("RGB", (10, 10), color="red")
    path = folder / name
    if dt_str or gps:
        exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
        if dt_str:
            exif_dict["Exif"][piexif.ExifIFD.DateTimeOriginal] = dt_str.encode()
        if gps:
            lat, lon = gps
            exif_dict["GPS"][piexif.GPSIFD.GPSLatitudeRef] = "N" if lat >= 0 else "S"
            exif_dict["GPS"][piexif.GPSIFD.GPSLatitude] = _to_dms(lat)
            exif_dict["GPS"][piexif.GPSIFD.GPSLongitudeRef] = "E" if lon >= 0 else "W"
            exif_dict["GPS"][piexif.GPSIFD.GPSLongitude] = _to_dms(lon)
        img.save(path, exif=piexif.dump(exif_dict))
    else:
        img.save(path)
    return path


def run(folder: Path, organize_by_year: bool = False, **kwargs):
    decisions, date_groups = core.plan_run(folder, organize_by_year=organize_by_year, **kwargs)
    return core.execute_run(folder, decisions, date_groups, organize_by_year=organize_by_year)


def test_exif_date_and_gps_location(tmp_path):
    # Coordinates near Schenectady, NY.
    make_jpg(tmp_path, "PXL_20260310_000000000.jpg", dt_str="2026:03:12 09:15:00", gps=(42.8032, -73.8993))
    result = run(tmp_path, add_location=True)
    assert result.moved == 1
    assert (tmp_path / "2026-03-12 Schenectady New York" / "PXL_20260310_000000000.jpg").exists()


def test_location_lookup_uses_single_threaded_mode(monkeypatch):
    # Regression test for the "spawns many copies of itself" bug: a
    # PyInstaller-frozen exe on Windows re-launches itself per
    # multiprocessing worker, so reverse_geocoder's default parallel
    # mode (mode=2) must never be used here -- resolve_location() has
    # to call rg.search(..., mode=1) explicitly.
    seen_kwargs = {}

    def fake_search(coords, **kwargs):
        seen_kwargs.update(kwargs)
        return [{"name": "Schenectady", "cc": "US", "admin1": "New York"}]

    monkeypatch.setattr(core.rg, "search", fake_search)
    core._geocode_cache.clear()
    core.resolve_location(42.8032, -73.8993)
    assert seen_kwargs.get("mode") == 1


def test_filename_date_fallback_when_no_exif(tmp_path):
    make_jpg(tmp_path, "PXL_20260315_143022123.jpg")  # no EXIF at all
    result = run(tmp_path, add_location=False)
    assert result.moved == 1
    assert (tmp_path / "2026-03-15" / "PXL_20260315_143022123.jpg").exists()


def test_mtime_fallback_when_no_exif_or_filename_date(tmp_path):
    p = make_jpg(tmp_path, "randomname.jpg")
    t = time.mktime(datetime(2026, 3, 20, 10, 0, 0).timetuple())
    os.utime(p, (t, t))
    result = run(tmp_path, add_location=False)
    assert result.moved == 1
    assert (tmp_path / "2026-03-20" / "randomname.jpg").exists()


def test_json_sidecar_grouped_with_its_photo(tmp_path):
    # Google-Takeout-style sidecar: "photo.jpg.json" (not "photo.json").
    make_jpg(tmp_path, "PXL_20260312_080000000.jpg", dt_str="2026:03:12 08:00:00")
    (tmp_path / "PXL_20260312_080000000.jpg.json").write_text("{}")
    result = run(tmp_path, add_location=False)
    assert result.moved == 2
    dest = tmp_path / "2026-03-12"
    assert (dest / "PXL_20260312_080000000.jpg").exists()
    assert (dest / "PXL_20260312_080000000.jpg.json").exists()


def test_rerun_reuses_existing_dated_folder_without_duplicating(tmp_path):
    make_jpg(tmp_path, "PXL_20260312_080000000.jpg", dt_str="2026:03:12 08:00:00", gps=(42.8032, -73.8993))
    run(tmp_path, add_location=True)

    make_jpg(tmp_path, "PXL_20260312_090000000.jpg")  # same date, filename-only
    result = run(tmp_path, add_location=True)

    assert result.moved == 1
    dated_dirs = [d for d in tmp_path.iterdir() if d.is_dir() and d.name.startswith("2026-03-12")]
    assert len(dated_dirs) == 1  # no duplicate "2026-03-12" vs "2026-03-12 Schenectady New York"
    assert (dated_dirs[0] / "PXL_20260312_090000000.jpg").exists()


def test_recurse_does_not_rescan_already_sorted_folders(tmp_path):
    make_jpg(tmp_path, "PXL_20260312_080000000.jpg", dt_str="2026:03:12 08:00:00")
    run(tmp_path, add_location=False)  # creates tmp_path/2026-03-12/...

    (tmp_path / "subalbum").mkdir()
    make_jpg(tmp_path / "subalbum", "PXL_20260401_100000000.jpg")

    decisions, date_groups = core.plan_run(tmp_path, recurse=True, add_location=False)
    assert sum(len(v) for v in date_groups.values()) == 1  # only the new file, not a re-scan
    result = core.execute_run(tmp_path, decisions, date_groups)
    assert result.moved == 1
    assert (tmp_path / "2026-04-01" / "PXL_20260401_100000000.jpg").exists()


def test_conflicting_filename_is_renamed_not_overwritten(tmp_path):
    dest = tmp_path / "2026-03-12"
    dest.mkdir()
    (dest / "PXL_20260312_080000000.jpg").write_text("existing file -- do not clobber")
    make_jpg(tmp_path, "PXL_20260312_080000000.jpg", dt_str="2026:03:12 08:00:00")

    result = run(tmp_path, add_location=False)
    assert result.moved == 1
    assert (dest / "PXL_20260312_080000000.jpg").read_text() == "existing file -- do not clobber"
    assert (dest / "PXL_20260312_080000000_2.jpg").exists()


def test_per_subfolder_sorts_each_child_independently(tmp_path):
    # A parent folder of years -- each year should get its own photos
    # sorted underneath itself, never pooled with another year's.
    (tmp_path / "2023").mkdir()
    (tmp_path / "2024").mkdir()
    make_jpg(tmp_path / "2023", "PXL_20230615_120000000.jpg")
    make_jpg(tmp_path / "2024", "PXL_20240102_090000000.jpg")

    result = core.organize_each_subfolder(tmp_path, add_location=False)

    assert result.moved == 2
    assert (tmp_path / "2023" / "2023-06-15" / "PXL_20230615_120000000.jpg").exists()
    assert (tmp_path / "2024" / "2024-01-02" / "PXL_20240102_090000000.jpg").exists()
    # Nothing should have been pooled at the parent level.
    assert not any(tmp_path.glob("2023-*")) and not any(tmp_path.glob("2024-*"))


def test_per_subfolder_with_recurse_scans_within_each_child(tmp_path):
    (tmp_path / "2023" / "album").mkdir(parents=True)
    make_jpg(tmp_path / "2023" / "album", "PXL_20230615_120000000.jpg")

    # Without recurse, the nested file isn't found at all.
    result = core.organize_each_subfolder(tmp_path, recurse=False, add_location=False)
    assert result.moved == 0

    result = core.organize_each_subfolder(tmp_path, recurse=True, add_location=False)
    assert result.moved == 1
    assert (tmp_path / "2023" / "2023-06-15" / "PXL_20230615_120000000.jpg").exists()


def test_organize_by_year_nests_dated_folder_under_year(tmp_path):
    make_jpg(tmp_path, "PXL_20260615_120000000.jpg")
    result = run(tmp_path, add_location=False, organize_by_year=True)
    assert result.moved == 1
    assert (tmp_path / "2026" / "2026-06-15" / "PXL_20260615_120000000.jpg").exists()
    # Nothing directly at the top level.
    assert not any(tmp_path.glob("2026-*"))


def test_organize_by_year_off_by_default_stays_flat(tmp_path):
    make_jpg(tmp_path, "PXL_20260615_120000000.jpg")
    result = run(tmp_path, add_location=False)  # organize_by_year defaults to False
    assert result.moved == 1
    assert (tmp_path / "2026-06-15" / "PXL_20260615_120000000.jpg").exists()
    assert not (tmp_path / "2026").exists()


def test_organize_by_year_rerun_reuses_year_and_dated_folder(tmp_path):
    make_jpg(tmp_path, "PXL_20260615_120000000.jpg", gps=(42.8032, -73.8993))
    run(tmp_path, add_location=True, organize_by_year=True)

    make_jpg(tmp_path, "PXL_20260615_150000000.jpg")  # same date, filename-only
    result = run(tmp_path, add_location=True, organize_by_year=True)

    assert result.moved == 1
    year_dirs = [d for d in tmp_path.iterdir() if d.is_dir() and d.name == "2026"]
    assert len(year_dirs) == 1
    dated_dirs = [d for d in year_dirs[0].iterdir() if d.is_dir() and d.name.startswith("2026-06-15")]
    assert len(dated_dirs) == 1  # no duplicate "2026-06-15" vs "...Schenectady New York"
    assert (dated_dirs[0] / "PXL_20260615_150000000.jpg").exists()


def test_organize_by_year_recurse_does_not_rescan_its_own_year_folders(tmp_path):
    make_jpg(tmp_path, "PXL_20260615_120000000.jpg")
    run(tmp_path, add_location=False, organize_by_year=True)  # creates tmp_path/2026/2026-06-15/...

    (tmp_path / "newalbum").mkdir()
    make_jpg(tmp_path / "newalbum", "PXL_20260701_100000000.jpg")

    decisions, date_groups = core.plan_run(
        tmp_path, recurse=True, add_location=False, organize_by_year=True
    )
    assert sum(len(v) for v in date_groups.values()) == 1  # only the new file
