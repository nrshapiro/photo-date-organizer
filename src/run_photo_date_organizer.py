"""
Thin top-level wrapper so PyInstaller has a plain script to build from.
cli.py uses relative imports (`from . import core`) that only resolve
when photo_date_organizer is imported as a package -- running cli.py
directly would break those. The build (--paths src) puts src/ on
sys.path so the import below finds the package correctly.
"""
import multiprocessing

from photo_date_organizer.cli import main

if __name__ == "__main__":
    # Belt-and-suspenders: core.py now forces reverse_geocoder's
    # single-threaded mode (no multiprocessing), which is the real fix
    # for the "spawns copies of itself" bug on Windows. freeze_support()
    # is still cheap, standard insurance for any PyInstaller-frozen exe
    # that touches multiprocessing anywhere in its dependency tree.
    multiprocessing.freeze_support()
    main()
