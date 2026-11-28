# global_settings.py
# Global Settings window for Ladd Video Editor, and the global settings
# store (globalsettings.db) that every module uses.
# ASCII only.

import os
import sqlite3
import sys
import threading
from PySide6.QtWidgets import (
    QMainWindow, QLabel, QVBoxLayout, QWidget, QPushButton,
    QLineEdit, QCheckBox, QApplication, QComboBox, QToolButton, QFormLayout,
    QHBoxLayout, QFileDialog
)
from PySide6.QtCore import Qt


# ---------------------------------------------------------- settings DB
# The one global settings store of the app: a SQLite key-value table
# (settings: key TEXT PRIMARY KEY, value TEXT) in globalsettings.db next
# to the code files. Every module reads and writes it through
# _get_global_setting / _set_global_setting here.
# On the first use in a process the file is created if missing and every
# key in GLOBAL_DEFAULTS that has no row yet gets its default (INSERT OR
# IGNORE: existing values are never changed). The defaults are the same
# fallback values the getters across the app use, so a fresh file gives
# the same behavior as no row at all. Keys that only hold state (current
# project, window geometry, open windows, ...) are not seeded: an absent
# row reads as the caller's default ("").

GLOBAL_DEFAULTS = (
    ("dark_mode", "0"),
    ("FootageManager_IconMaxWidthPx", "64"),
    ("FootageManager_IconMaxHeightPx", "64"),
    ("playercontrols_alignment", "left"),
    ("SequencePlayer_TicCenterLengthPixels", "10"),
    ("SequencePlayer_TicsOuterLengthPixels", "6"),
    ("previewJPEG_quality", "90"),
    ("previewFrameCap", "120"),
    ("UndoStackMax", "50"),
    ("Pixel Snap-To", "2"),
    ("Snap to Grid", "1"),
    ("previewBatchSeconds", "1"),
    ("previewGpuBatchFrames", "8"),
    ("previewBurstFrames", "15"),
    ("previewIdleMs", "250"),
)

_DB_LOCK = threading.Lock()
_DB_READY = [None]      # path checked (schema + defaults) in this process


def _global_db_path():
    # globalsettings.db in the folder that holds the code files
    import app_paths
    return os.path.join(app_paths.data_dir(),
                        "globalsettings.db")


def _ensure_global_db():
    # Create the file / settings table if missing and add any missing
    # default (first call per process, or again if the file was removed).
    # Returns the path.
    path = _global_db_path()
    if _DB_READY[0] == path and os.path.isfile(path):
        return path
    with _DB_LOCK:
        conn = sqlite3.connect(path)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
            conn.executemany("INSERT OR IGNORE INTO settings (key, value) "
                             "VALUES (?, ?)", GLOBAL_DEFAULTS)
            conn.commit()
        finally:
            conn.close()
        _DB_READY[0] = path
    return path


def _set_global_setting(key, value):
    _ensure_global_db()
    conn = sqlite3.connect(_global_db_path())
    try:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                     (key, value))
        conn.commit()
    finally:
        conn.close()


def _get_global_setting(key, default=None):
    # Stored value, or default when the key has no row
    _ensure_global_db()
    conn = sqlite3.connect(_global_db_path())
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?",
                           (key,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    return row[0] if row else default


def apply_dark_mode(enabled):
    app = QApplication.instance()
    if app is None:
        return
    import workspace
    if workspace.enabled():
        # the unified window has its own look (theme.py)
        import theme
        theme.apply(bool(enabled))
        return
    if enabled:
        style = """
            QMainWindow, QWidget, QDialog {
                background-color: black;
                color: rgb(250, 250, 250);
            }
            QMenuBar {
                background-color: rgb(120, 120, 120);
                color: rgb(250, 250, 250);
            }
            QMenuBar::item {
                background-color: rgb(140, 140, 140);
                color: rgb(250, 250, 250);
            }
            QMenuBar::item:selected {
                background-color: rgb(160, 160, 160);
            }
            QMenu {
                background-color: rgb(140, 140, 140);
                color: rgb(250, 250, 250);
            }
            QMenu::item:selected {
                background-color: rgb(160, 160, 160);
            }
            QLineEdit, QTextEdit, QPlainTextEdit {
                background-color: rgb(30, 30, 30);
                color: rgb(250, 250, 250);
                border: 1px solid rgb(80, 80, 80);
            }
            QPushButton {
                background-color: rgb(60, 60, 60);
                color: rgb(250, 250, 250);
                border: 1px solid rgb(100, 100, 100);
                padding: 4px 12px;
            }
            QPushButton:hover {
                background-color: rgb(80, 80, 80);
            }
            QCheckBox {
                color: rgb(250, 250, 250);
            }
            QLabel {
                color: rgb(250, 250, 250);
            }
            QStatusBar {
                background-color: rgb(40, 40, 40);
                color: rgb(250, 250, 250);
            }
            QHeaderView::section {
                background-color: rgb(60, 60, 60);
                color: rgb(250, 250, 250);
                border: 1px solid rgb(80, 80, 80);
                padding: 4px;
            }
            QTableWidget {
                background-color: black;
                color: rgb(250, 250, 250);
                gridline-color: rgb(60, 60, 60);
            }
            QTableWidget::item {
                background-color: black;
                color: rgb(250, 250, 250);
            }
            QTableWidget::item:selected {
                background-color: rgb(50, 50, 50);
            }
        """
        app.setStyleSheet(style)
    else:
        app.setStyleSheet("")
    # Windows title bars follow the theme (no-op elsewhere)
    try:
        from dark_titlebar import set_dark_titlebars
        set_dark_titlebars(bool(enabled))
    except Exception:
        pass


class GlobalSettingsWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Global Settings")
        self.resize(520, 220)
        self.setMinimumWidth(480)

        central = QWidget()
        layout = QVBoxLayout(central)

        # FLAVE for Mac: the projects folder (project_dirs); elsewhere the
        # original "folder projects start in"
        self._projects_root_row = sys.platform == "darwin"
        if self._projects_root_row:
            import project_dirs
            folder_label = QLabel("Projects folder (each new project gets its own "
                                  "folder inside it):")
        else:
            folder_label = QLabel("Folder new and opened projects start in:")
        layout.addWidget(folder_label)

        self.folder_edit = QLineEdit()
        if self._projects_root_row:
            self.folder_edit.setPlaceholderText(
                project_dirs.tilde(project_dirs.default_root()))
            self.folder_edit.setToolTip(
                "Leave empty for the default. The folder is created when you make "
                "a new project. Projects you already have stay where they are.")
            row = QHBoxLayout()
            row.addWidget(self.folder_edit)
            browse = QPushButton("Choose...")
            browse.clicked.connect(self._choose_projects_root)
            row.addWidget(browse)
            layout.addLayout(row)
        else:
            self.folder_edit.setPlaceholderText("C:\\Videos\\Projects")
            layout.addWidget(self.folder_edit)

        self.dark_check = QCheckBox("Dark Mode")
        self.dark_check.stateChanged.connect(self._on_dark_changed)
        layout.addWidget(self.dark_check)

        # Clips, the playhead and In / Out marks snap to the timeline's grid
        # lines (ruler_grid.py); a project can override this (Project Settings)
        self.grid_snap_check = QCheckBox("Snap to timeline grid (every project, unless it overrides)")
        layout.addWidget(self.grid_snap_check)

        # Split render: workers on this Mac, and other Macs over ssh
        if sys.platform == "darwin":
            machines_btn = QPushButton("Render machines...")
            machines_btn.clicked.connect(self._open_machines)
            layout.addWidget(machines_btn)
            self.auto_proxy_check = QCheckBox(
                "Make proxies automatically for media on slow or network drives")
            self.auto_proxy_check.setToolTip(
                "When a file is imported and its drive cannot read it fast enough to play, "
                "a 50% proxy is made in the background (on the machine that holds the drive, "
                "if it is one of the Render machines) and used while you edit. Final renders "
                "use the original.")
            layout.addWidget(self.auto_proxy_check)

        align_label = QLabel("Player controls alignment:")
        layout.addWidget(align_label)
        self.align_combo = QComboBox()
        self.align_combo.addItem("Left", "left")
        self.align_combo.addItem("Center", "center")
        self.align_combo.addItem("Right", "right")
        layout.addWidget(self.align_combo)

        # The pixel and tuning values: out of the way unless asked for
        self.advanced_btn = QToolButton()
        self.advanced_btn.setText("Advanced")
        self.advanced_btn.setCheckable(True)
        self.advanced_btn.setArrowType(Qt.RightArrow)
        self.advanced_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.advanced_btn.setAutoRaise(True)
        self.advanced_btn.toggled.connect(self._toggle_advanced)
        layout.addWidget(self.advanced_btn)

        self.advanced_box = QWidget()
        form = QFormLayout(self.advanced_box)
        form.setContentsMargins(12, 0, 0, 0)

        def field(label, placeholder):
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            form.addRow(label, edit)
            return edit

        self.icon_w_edit = field("Footage thumbnail width (px)", "64")
        self.icon_h_edit = field("Footage thumbnail height (px)", "64")
        self.tic_center_edit = field("Playhead center tick height (px)", "10")
        self.tic_outer_edit = field("Playhead outer tick height (px)", "6")
        self.jpeg_q_edit = field("Preview JPEG quality (1-100)", "90")
        # Preview burst / idle / batch seconds / GPU batch frames fields
        # removed (their code defaults apply); the frame cap is the largest N
        # of the explicit preview refresh (F5 / Play on dirty)
        self.frame_cap_edit = field("Preview frame limit", "120")
        self.undo_max_edit = field("Undo history length", "50")
        self.snap_px_edit = field("Snap distance (px)", "2")
        self.advanced_box.setVisible(False)
        layout.addWidget(self.advanced_box)

        apply_btn = QPushButton("Apply")
        apply_btn.clicked.connect(self._apply)
        layout.addWidget(apply_btn)

        self.setCentralWidget(central)
        self._load()

    def _load(self):
        if self._projects_root_row:
            folder = _get_global_setting("projects_root", "")
        else:
            folder = _get_global_setting("last_project_folder", "")
        self.folder_edit.setText(folder or "")

        dark = _get_global_setting("dark_mode", "0")
        self.dark_check.setChecked(dark == "1")
        if hasattr(self, "auto_proxy_check"):
            self.auto_proxy_check.setChecked(
                (_get_global_setting("auto_proxy", "1") or "1") != "0")

        icon_w = _get_global_setting("FootageManager_IconMaxWidthPx", "64")
        self.icon_w_edit.setText(icon_w or "64")

        icon_h = _get_global_setting("FootageManager_IconMaxHeightPx", "64")
        self.icon_h_edit.setText(icon_h or "64")

        tic_c = _get_global_setting("SequencePlayer_TicCenterLengthPixels", "10")
        self.tic_center_edit.setText(tic_c or "10")
        tic_o = _get_global_setting("SequencePlayer_TicsOuterLengthPixels", "6")
        self.tic_outer_edit.setText(tic_o or "6")

        jq = _get_global_setting("previewJPEG_quality", "90")
        self.jpeg_q_edit.setText(jq or "90")
        self.frame_cap_edit.setText(_get_global_setting("previewFrameCap", "120") or "120")
        self.undo_max_edit.setText(_get_global_setting("UndoStackMax", "50") or "50")
        self.snap_px_edit.setText(_get_global_setting("Pixel Snap-To", "2") or "2")
        self.grid_snap_check.setChecked(
            (_get_global_setting("Snap to Grid", "1") or "1") != "0")

        align = _get_global_setting("playercontrols_alignment", "left")
        idx = self.align_combo.findData(align or "left")
        self.align_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _choose_projects_root(self):
        import project_dirs
        start = self.folder_edit.text().strip() or project_dirs.projects_root()
        while start and not os.path.isdir(start):
            start = os.path.dirname(start)
        folder = QFileDialog.getExistingDirectory(
            self, "Projects folder", start or os.path.expanduser("~"))
        if folder:
            self.folder_edit.setText(folder)

    def _open_machines(self):
        from render_farm_ui import open_machines_dialog
        open_machines_dialog(self)

    def _toggle_advanced(self, shown):
        self.advanced_btn.setArrowType(Qt.DownArrow if shown else Qt.RightArrow)
        self.advanced_box.setVisible(shown)
        self.adjustSize()

    def _on_dark_changed(self, state):
        enabled = self.dark_check.isChecked()
        apply_dark_mode(enabled)

    def _apply(self):
        folder = self.folder_edit.text().strip()
        if self._projects_root_row:
            _set_global_setting("projects_root", folder)
        else:
            _set_global_setting("last_project_folder", folder)

        dark = "1" if self.dark_check.isChecked() else "0"
        _set_global_setting("dark_mode", dark)
        if hasattr(self, "auto_proxy_check"):
            _set_global_setting("auto_proxy", "1" if self.auto_proxy_check.isChecked() else "0")
        _set_global_setting("Snap to Grid", "1" if self.grid_snap_check.isChecked() else "0")
        try:
            import ruler_grid, sequence_timeline
            for tl in list(sequence_timeline._open_windows.values()):
                ruler_grid.forget(tl)
        except Exception:
            pass

        try:
            iw = int(self.icon_w_edit.text().strip() or "64")
        except ValueError:
            iw = 64
        try:
            ih = int(self.icon_h_edit.text().strip() or "64")
        except ValueError:
            ih = 64
        _set_global_setting("FootageManager_IconMaxWidthPx", str(iw))
        _set_global_setting("FootageManager_IconMaxHeightPx", str(ih))

        try:
            tc = int(self.tic_center_edit.text().strip() or "10")
        except ValueError:
            tc = 10
        try:
            to = int(self.tic_outer_edit.text().strip() or "6")
        except ValueError:
            to = 6
        _set_global_setting("SequencePlayer_TicCenterLengthPixels", str(tc))
        _set_global_setting("SequencePlayer_TicsOuterLengthPixels", str(to))

        try:
            jq = int(self.jpeg_q_edit.text().strip() or "90")
        except ValueError:
            jq = 90
        jq = max(1, min(100, jq))
        _set_global_setting("previewJPEG_quality", str(jq))

        for edit, key, default, lo, hi in (
                (self.frame_cap_edit, "previewFrameCap", 120, 1, 10000),
                (self.undo_max_edit, "UndoStackMax", 50, 1, 1000000000),
                (self.snap_px_edit, "Pixel Snap-To", 2, 0, 1000)):
            try:
                v = int(edit.text().strip() or str(default))
            except ValueError:
                v = default
            _set_global_setting(key, str(max(lo, min(hi, v))))

        _set_global_setting("playercontrols_alignment",
                            self.align_combo.currentData() or "left")

        apply_dark_mode(self.dark_check.isChecked())
        self.close()

    def closeEvent(self, event):
        event.accept()
