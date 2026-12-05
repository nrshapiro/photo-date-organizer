"""
Thin top-level wrapper so PyInstaller has a plain script to build from.
cli.py uses relative imports (`from . import core`) that only resolve
when photo_date_organizer is imported as a package -- running cli.py
directly would break those. The build (--paths src) puts src/ on
sys.path so the import below finds the package correctly.
"""
from photo_date_organizer.cli import main

if __name__ == "__main__":
    main()
