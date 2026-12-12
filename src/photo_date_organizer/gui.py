"""
gui.py -- desktop app for Photo Date Organizer (PyQt6).

Thin wrapper around core.py: lets you pick a folder, choose options,
preview (dry run) or do the real move, with the work done on a
background thread so the window stays responsive.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QTextEdit,
    QVBoxLayout, QWidget,
)

from . import __version__, core


class Worker(QObject):
    progress = pyqtSignal(str)
    finished = pyqtSignal(object)  # core.RunResult
    failed = pyqtSignal(str)

    def __init__(self, folder: Path, recurse: bool, add_location: bool, dry_run: bool,
                 per_subfolder: bool = False, organize_by_year: bool = False):
        super().__init__()
        self.folder = folder
        self.recurse = recurse
        self.add_location = add_location
        self.dry_run = dry_run
        self.per_subfolder = per_subfolder
        self.organize_by_year = organize_by_year

    def run(self):
        try:
            if self.per_subfolder:
                result = core.organize_each_subfolder(
                    self.folder, recurse=self.recurse, add_location=self.add_location,
                    dry_run=self.dry_run, organize_by_year=self.organize_by_year,
                    progress_cb=self.progress.emit,
                )
            else:
                decisions, date_groups = core.plan_run(
                    self.folder, recurse=self.recurse, add_location=self.add_location,
                    organize_by_year=self.organize_by_year, progress_cb=self.progress.emit,
                )
                result = core.execute_run(
                    self.folder, decisions, date_groups, dry_run=self.dry_run,
                    organize_by_year=self.organize_by_year, progress_cb=self.progress.emit,
                )
            self.finished.emit(result)
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Photo Date Organizer v{__version__}")
        self.resize(640, 520)

        title_row = QHBoxLayout()
        title_label = QLabel("Photo Date Organizer")
        title_label.setStyleSheet("font-weight: bold; font-size: 14pt;")
        version_label = QPushButton(f"v{__version__}")
        version_label.setFlat(True)
        version_label.setCursor(Qt.CursorShape.PointingHandCursor)
        version_label.clicked.connect(self.show_about)
        title_row.addWidget(title_label)
        title_row.addStretch()
        title_row.addWidget(version_label)

        blurb = QLabel(
            "Splits photos and videos into yyyy-mm-dd subfolders by capture date "
            "(EXIF first, then filename, then file modified time), and tags the "
            "folder with a recognized location when GPS data is present."
        )
        blurb.setWordWrap(True)

        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Choose the folder to sort...")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self.browse)

        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit)
        folder_row.addWidget(browse_btn)

        self.recurse_cb = QCheckBox("Include subfolders")
        self.per_subfolder_cb = QCheckBox(
            "Each subfolder is its own batch (e.g. a folder of years -- "
            "sorts each one into dated folders underneath itself, not pooled together)"
        )
        self.per_subfolder_cb.toggled.connect(self._on_per_subfolder_toggled)
        self.organize_by_year_cb = QCheckBox(
            "Group dated folders by year (e.g. \"2026/2026-06-15\" instead of "
            "\"2026-06-15\" directly in the folder)"
        )
        self.location_cb = QCheckBox(
            "Add recognized location to folder name "
            "(e.g. \"2026-06-15 Schenectady New York\")"
        )
        self.location_cb.setChecked(core._HAVE_GEOCODER)
        if not core._HAVE_GEOCODER:
            self.location_cb.setEnabled(False)
            self.location_cb.setText(self.location_cb.text() + "  [unavailable]")
        self.dry_run_cb = QCheckBox("Dry run (preview only -- don't move anything yet)")
        self.dry_run_cb.setChecked(True)

        self.run_btn = QPushButton("Sort Folder")
        self.run_btn.clicked.connect(self.start_run)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # indeterminate while running
        self.progress_bar.setVisible(False)

        self.log = QTextEdit()
        self.log.setReadOnly(True)

        layout = QVBoxLayout()
        layout.addLayout(title_row)
        layout.addWidget(blurb)
        layout.addWidget(QLabel("Folder to sort:"))
        layout.addLayout(folder_row)
        layout.addWidget(self.recurse_cb)
        layout.addWidget(self.per_subfolder_cb)
        layout.addWidget(self.organize_by_year_cb)
        layout.addWidget(self.location_cb)
        layout.addWidget(self.dry_run_cb)
        layout.addWidget(self.run_btn)
        layout.addWidget(self.progress_bar)
        layout.addWidget(QLabel("Log:"))
        layout.addWidget(self.log)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        self.thread: QThread | None = None
        self.worker: Worker | None = None

    def show_about(self):
        QMessageBox.information(
            self, "About Photo Date Organizer",
            f"Photo Date Organizer v{__version__}\n\n"
            "Splits photos and videos into yyyy-mm-dd subfolders by capture "
            "date (EXIF first, then filename, then file modified time), "
            "with an optional offline location suffix from EXIF GPS data."
        )

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose folder to sort")
        if folder:
            self.folder_edit.setText(folder)

    def _on_per_subfolder_toggled(self, checked: bool):
        # "Include subfolders" means something slightly different once each
        # top-level subfolder is its own batch -- clarify in place rather
        # than adding a second, easy-to-miss checkbox.
        if checked:
            self.recurse_cb.setText("Include subfolders (within each batch)")
        else:
            self.recurse_cb.setText("Include subfolders")

    def start_run(self):
        folder = Path(self.folder_edit.text().strip())
        if not folder.is_dir():
            QMessageBox.warning(self, "Photo Date Organizer", "Choose a valid folder first.")
            return

        self.log.clear()
        self.run_btn.setEnabled(False)
        self.progress_bar.setVisible(True)

        self.thread = QThread()
        self.worker = Worker(
            folder,
            recurse=self.recurse_cb.isChecked(),
            add_location=self.location_cb.isChecked(),
            dry_run=self.dry_run_cb.isChecked(),
            per_subfolder=self.per_subfolder_cb.isChecked(),
            organize_by_year=self.organize_by_year_cb.isChecked(),
        )
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.start()

    def on_progress(self, message: str):
        self.log.append(message)

    def on_finished(self, result: core.RunResult):
        self.run_btn.setEnabled(True)
        self.progress_bar.setVisible(False)

        dry_run = self.dry_run_cb.isChecked()
        verb_folders = "Would create/use" if dry_run else "Created/used"
        verb_moved = "Would move" if dry_run else "Moved"

        self.log.append("")
        self.log.append(f"{verb_folders} {len(result.folders_created)} date folder(s):")
        for name in sorted(result.counts_by_folder):
            self.log.append(f"  {name}  ({result.counts_by_folder[name]} file(s))")
        self.log.append(f"\n{verb_moved} {result.moved} file(s).")
        if result.errors:
            self.log.append(f"\n{len(result.errors)} error(s):")
            for p, msg in result.errors:
                self.log.append(f"  {p.name}: {msg}")

        if dry_run:
            QMessageBox.information(
                self, "Preview complete",
                f"Preview only -- nothing was moved.\n\n"
                f"{len(result.folders_created)} date folder(s), {result.moved} file(s) would move.\n\n"
                f"Uncheck \"Dry run\" and run again to actually sort the folder."
            )
        else:
            QMessageBox.information(
                self, "Done",
                f"Moved {result.moved} file(s) into {len(result.folders_created)} date folder(s)."
                + (f"\n\n{len(result.errors)} file(s) had errors -- see the log." if result.errors else "")
            )

    def on_failed(self, trace: str):
        self.run_btn.setEnabled(True)
        self.progress_bar.setVisible(False)
        self.log.append("\nSomething went wrong:\n" + trace)
        QMessageBox.critical(self, "Photo Date Organizer", "Something went wrong -- see the log for details.")


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
