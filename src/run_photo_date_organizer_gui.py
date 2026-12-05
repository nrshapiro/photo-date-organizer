"""Thin top-level wrapper for PyInstaller -- see run_photo_date_organizer.py."""
import multiprocessing

from photo_date_organizer.gui import main

if __name__ == "__main__":
    # See run_photo_date_organizer.py -- same belt-and-suspenders reasoning.
    multiprocessing.freeze_support()
    main()
