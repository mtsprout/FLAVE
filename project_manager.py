# project_manager.py
# Project Manager - main application window for Ladd Video Editor
# Owns application lifetime. Closing exits the program.
# ASCII only.

import sys
import os

# Hugging Face downloads (the faster-whisper model used by Generate Captions)
# cache in a "models" folder next to these .py files, wherever FLAVE runs
# from (no drive letter is hard-coded). Set before anything imports
# huggingface_hub. The Windows symlink warning is turned off.
import app_paths
app_paths.ensure_tool_path()        # ffmpeg / ffprobe also when started from Finder
os.environ["HF_HOME"] = os.path.join(app_paths.data_dir(), "models")
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QLabel, QMenuBar, QMenu,
    QFileDialog, QMessageBox, QStatusBar, QInputDialog, QLineEdit
)
from PySide6.QtCore import QEvent, Qt, QSettings
from PySide6.QtGui import QAction, QKeySequence

# Stub import for the separate settings window
try:
    from global_settings import GlobalSettingsWindow, apply_dark_mode
except ImportError:
    GlobalSettingsWindow = None
    apply_dark_mode = None

# First-open / monitor-change placement of the windows opened here
from window_place import place_from_project_manager

# Project creation (File > New Project)
try:
    import new_project
except ImportError:
    new_project = None

# Stub import for the project settings window
try:
    from project_settings import ProjectSettingsWindow
except ImportError:
    ProjectSettingsWindow = None

# Import for the footage manager
try:
    from footage_manager import FootageManager
except ImportError:
    FootageManager = None

# Import for sequence timelines
try:
    from sequence_timeline import (
        open_timeline, get_open_timeline_ids, sequence_exists,
        snapshot_open_timelines, set_app_quitting, get_open_player_ids
    )
except ImportError:
    snapshot_open_timelines = None
    set_app_quitting = None
    get_open_player_ids = None
    open_timeline = None
    get_open_timeline_ids = None
    sequence_exists = None

# Import for the sequence manager
try:
    from sequence_manager import SequenceManager
except ImportError:
    SequenceManager = None


# Global settings store (globalsettings.db): owned by global_settings.py
from global_settings import _get_global_setting, _set_global_setting


def _ensure_audiotmp_for(project_db):
    # Create sibling _AudioTmp.db if missing and backfill from footage
    if not project_db:
        return
    try:
        from peaks import ensure_audiotmp_for_project
        ensure_audiotmp_for_project(project_db)
    except Exception:
        pass


def _prune_proxies_for(project_db):
    # Proxies rows whose file is missing are removed (proxy_manager)
    if not project_db:
        return
    try:
        from proxy_manager import prune_missing_proxies
        prune_missing_proxies(project_db)
    except Exception as e:
        print("Proxy check failed: %s" % e)
    try:                       # footage that needs a proxy and has none (background)
        import auto_proxy
        auto_proxy.scan_project(project_db)
    except Exception as e:
        print("Auto proxy scan failed: %s" % e)


def _ensure_undo_db_for(project_db):
    # {ProjectName}_Undo.db next to the project, created if missing
    try:
        from undo import ensure_undo_db
        ensure_undo_db(project_db)
    except Exception as e:
        print(f"Undo db init failed: {e}")


class ProjectManager(QMainWindow):
    TRACKED_WINDOWS = [
        ("footage", "footage_window"),
        ("sequence", "sequence_window"),
        ("project_settings", "project_settings_window"),
        ("global_settings", "settings_window"),
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ladd Video Editor - Project Manager")
        self.resize(800, 600)

        # Simple central status
        self.status_label = QLabel("No project open")
        self.status_label.setAlignment(Qt.AlignCenter)
        # Selectable / copyable project path (QLabel keeps its right-click Copy)
        self.status_label.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.status_label.setCursor(Qt.IBeamCursor)
        self.setCentralWidget(self.status_label)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")
        # which build this is, and whether it is current (build_info.py)
        self.build_label = QLabel("")
        self.build_label.setToolTip("Which build this is. Help > About has the details.")
        self.status_bar.addPermanentWidget(self.build_label)
        from PySide6.QtCore import QTimer
        self._build_timer = QTimer(self)
        self._build_timer.setInterval(30000)
        self._build_timer.timeout.connect(self._refresh_build_label)
        self._build_timer.start()
        self._refresh_build_label()
        try:                       # progress of automatic proxies
            import auto_proxy
            auto_proxy.connect_status(lambda t: self.status_bar.showMessage(t, 8000))
        except Exception as e:
            print("auto proxy status not connected: %s" % e)

        self.current_project = None
        self.layout_memory_enabled = True  # default; later from settings

        # Apply saved dark mode if any
        if apply_dark_mode is not None:
            dark = _get_global_setting("dark_mode", "0")
            apply_dark_mode(dark == "1")

        self._create_menus()
        # One main window (workspace.py) where there is no separate-windows
        # UI: footage and sequences left, player centre, timeline bottom
        import workspace
        self.workspace = workspace.install(self) if workspace.enabled() else None
        if self.workspace is not None:
            from version import APP_NAME, VERSION
            self.setWindowTitle("%s %s" % (APP_NAME, VERSION))
            self.resize(1500, 950)
            self._add_workspace_menu_items()
        self._restore_geometry()
        self._autoload_project()
        self._restore_open_windows()

        # Track geometry changes for layout memory (no timer)
        self._last_geometry = self.geometry()

    def _create_menus(self):
        menubar = self.menuBar()

        # File menu
        file_menu = menubar.addMenu("File")
        self.file_menu = file_menu

        new_action = QAction("New Project", self)
        new_action.triggered.connect(self._new_project)
        file_menu.addAction(new_action)

        open_action = QAction("Open Project", self)
        open_action.triggered.connect(self._open_project)
        file_menu.addAction(open_action)

        # Shown only while a project is open (_update_windows_menu)
        self.close_action = QAction("Close Project", self)
        self.close_action.setEnabled(False)
        self.close_action.setVisible(False)
        self.close_action.triggered.connect(self._close_project)
        file_menu.addAction(self.close_action)

        file_menu.addSeparator()

        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        self.exit_action = exit_action
        about_action = QAction("About FLAVE for Mac", self)
        about_action.setMenuRole(QAction.AboutRole)
        about_action.triggered.connect(self._about)
        file_menu.addAction(about_action)

        # Snapshot undo/redo (undo.py), no menu (: the Edit menu
        # is gone). Ctrl+Z / Ctrl+Y are application-wide shortcuts on these
        # two actions, added to this window, so they fire from every QWidget
        # window (Sequence Manager, Footage Manager, timelines, ...); the
        # Sequence Player QWindow forwards them.
        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.undo_action.setShortcutContext(Qt.ApplicationShortcut)
        self.undo_action.triggered.connect(lambda: self._undo_redo("undo"))
        self.addAction(self.undo_action)
        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcut(QKeySequence("Ctrl+Y"))
        self.redo_action.setShortcutContext(Qt.ApplicationShortcut)
        self.redo_action.triggered.connect(lambda: self._undo_redo("redo"))
        self.addAction(self.redo_action)
        try:
            import undo
            undo.add_listener(self._update_undo_actions)
            undo.add_refresher(self._refresh_after_undo)
        except Exception as e:
            print(f"Undo unavailable: {e}")
        self._update_undo_actions()

        # Settings menu
        settings_menu = menubar.addMenu("Settings")

        global_settings_action = QAction("Global Settings", self)
        global_settings_action.triggered.connect(self._open_global_settings)
        settings_menu.addAction(global_settings_action)

        self.project_settings_action = QAction("Project Settings", self)
        self.project_settings_action.setEnabled(False)
        self.project_settings_action.triggered.connect(self._open_project_settings)
        settings_menu.addAction(self.project_settings_action)

        # Windows menu
        self.windows_menu = menubar.addMenu("Windows")

        self.seq_mgr_action = QAction("Sequence Manager", self)
        self.seq_mgr_action.setEnabled(False)
        self.seq_mgr_action.triggered.connect(self._open_sequence_manager)
        self.windows_menu.addAction(self.seq_mgr_action)

        self.footage_mgr_action = QAction("Footage Manager", self)
        self.footage_mgr_action.setEnabled(False)
        self.footage_mgr_action.triggered.connect(self._open_footage_manager)
        self.windows_menu.addAction(self.footage_mgr_action)

        # Help: About also sits in the application menu (the File entry has
        # the About role, which macOS moves there)
        help_menu = menubar.addMenu("Help")
        self.help_about_action = QAction("About FLAVE for Mac", self)
        self.help_about_action.setMenuRole(QAction.NoRole)
        self.help_about_action.triggered.connect(self._about)
        help_menu.addAction(self.help_about_action)

    def _refresh_build_label(self):
        # "Build 19ef6ec+" in grey; orange with what to do when not current
        try:
            import build_info
            st = build_info.status()
            text = "Build %s" % build_info.short(st["info"])
            if st["state"] == "restart":
                text += " - newer build installed: quit and reopen"
            elif st["state"] == "rebuild":
                text += " - source has changed: rebuild"
            colour = "#c25b00" if st["state"] in ("restart", "rebuild") else "gray"
            self.build_label.setText(text)
            self.build_label.setStyleSheet("color: %s; padding-right: 8px;%s" % (
                colour, " font-weight: bold;" if colour != "gray" else ""))
            self.build_label.setToolTip(st["message"] + "\nHelp > About has the details.")
        except Exception as e:
            self.build_label.setText("")
            print("build info not shown: %s" % e)

    def _about(self):
        # Help > About FLAVE for Mac: the version and the build stamp (the same
        # stamp as the status bar; build_info.py). A plain dialog window, so the
        # red button, Esc, Return and Command-W all close it, as Mac users expect.
        import html
        import build_info
        from version import APP_NAME, VERSION
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout,
                                       QVBoxLayout)
        stamp = "Build %s" % build_info.short(build_info.status()["info"])
        dlg = QDialog(self)
        dlg.setWindowTitle("About " + APP_NAME)
        dlg.setModal(True)
        row = QHBoxLayout()
        try:
            pix = QApplication.windowIcon().pixmap(64, 64)
            if not pix.isNull():
                icon = QLabel()
                icon.setPixmap(pix)
                icon.setAlignment(Qt.AlignTop)
                row.addWidget(icon)
        except Exception:
            pass
        text = QLabel(
            "<h3>%s</h3><p>Version %s<br>%s</p>"
            "<p>The macOS version of FLAVE (FilmLadd Video Editor): the same "
            "editor, running on the CPU and the Mac's video hardware instead "
            "of an NVIDIA GPU.</p>"
            "<p>Free to use, modify and share with attribution; the software "
            "itself may not be sold. See LICENSE.</p>"
            % (html.escape(APP_NAME), html.escape(VERSION), html.escape(stamp)))
        text.setTextFormat(Qt.RichText)
        text.setWordWrap(True)
        text.setMinimumWidth(360)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(text, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        buttons.accepted.connect(dlg.accept)
        lay = QVBoxLayout(dlg)
        lay.addLayout(row)
        lay.addWidget(buttons)
        QShortcut(QKeySequence.Close, dlg, activated=dlg.close)      # Command-W
        dlg.exec()

    def _add_workspace_menu_items(self):
        ws = self.workspace
        self.windows_menu.addSeparator()
        self.windows_menu.addAction(ws.timeline_dock.toggleViewAction())
        self.windows_menu.addAction(ws.render_dock.toggleViewAction())
        reset = QAction("Reset Layout", self)
        reset.triggered.connect(ws.reset_layout)
        self.windows_menu.addAction(reset)

    def _open_workspace_panels(self):
        # A project is open: Footage and Sequences fill the left docks
        if self.workspace is not None and self.current_project:
            self._open_footage_manager()
            self._open_sequence_manager()
            self.workspace.ensure_default_areas()

    def _undo_redo(self, which):
        if not self.current_project:
            return
        import undo
        if undo.perform(which, self.current_project):
            self.status_bar.showMessage("Undo" if which == "undo" else "Redo", 3000)

    def _update_undo_actions(self):
        try:
            import undo
            n_undo, n_redo = undo.counts(self.current_project)
        except Exception:
            n_undo, n_redo = 0, 0
        self.undo_action.setEnabled(n_undo > 0)
        self.redo_action.setEnabled(n_redo > 0)

    def _refresh_after_undo(self, project_path, message):
        # Footage and sequence managers reload from the restored tables
        for attr in ("footage_window", "sequence_window"):
            win = getattr(self, attr, None)
            if win is not None and win.isVisible() and hasattr(win, "refresh"):
                try:
                    win.refresh()
                except Exception as e:
                    print(f"Undo refresh {attr} failed: {e}")

    def _update_windows_menu(self):
        if hasattr(self, "undo_action"):
            self._update_undo_actions()
        enabled = self.current_project is not None
        self.seq_mgr_action.setEnabled(enabled)
        self.footage_mgr_action.setEnabled(enabled)
        self.close_action.setEnabled(enabled)
        self.close_action.setVisible(enabled)
        self.project_settings_action.setEnabled(enabled)

    def _autoload_project(self):
        path = _get_global_setting("current_project", "")
        if path and os.path.isfile(path):
            self.current_project = path
            self.status_label.setText(f"Project: {path}")
            self.status_bar.showMessage("Project loaded")
            _ensure_audiotmp_for(path)
            _ensure_undo_db_for(path)
            _prune_proxies_for(path)
            self._update_windows_menu()

    def _new_project(self):
        # CPU backend (FLAVE for Mac): asks for a name only; the project is
        # created as <projects root>/<name>/<name>.db (project_dirs: by
        # default ~/Documents/FLAVE Projects, made on first use). Elsewhere:
        # folder browser, then a name prompt; creates <folder>/<name>.db.
        # Cancel at either step changes nothing. An invalid name or an
        # existing file shows why and asks again. The current project is
        # closed (Close Project routine) only once the new file is about to
        # be created.
        title = "New Project"
        if new_project is None:
            QMessageBox.warning(self, title, "new_project.py not found")
            return
        import project_dirs
        if project_dirs.enabled():
            try:
                folder = project_dirs.ensure_root()
            except OSError as e:
                QMessageBox.critical(
                    self, title, "Could not create the projects folder\n%s\n\n%s\n\n"
                    "Choose another one in Global Settings."
                    % (project_dirs.projects_root(), e))
                return
            prompt = "Project name\n(created in %s):" % project_dirs.tilde(folder)
        else:
            start_dir = (os.path.dirname(self.current_project) if self.current_project
                         else _get_global_setting("last_project_folder", ""))
            folder = QFileDialog.getExistingDirectory(
                self, title + ": choose a folder", start_dir or "")
            if not folder:
                return
            prompt = "Project name:"
        name = ""
        while True:
            name, ok = QInputDialog.getText(self, title, prompt,
                                            QLineEdit.Normal, name)
            if not ok:
                return
            name = (name or "").strip()
            err = new_project.project_name_error(name)
            if not err:
                home, db_path = project_dirs.new_project_paths(folder, name)
                if os.path.exists(db_path):
                    err = "That file already exists:\n%s" % db_path
            if not err:
                break
            QMessageBox.warning(self, title, err)
        if self.current_project:
            self._close_project()
        try:
            if project_dirs.enabled():
                project_dirs.make_home(home)        # <root>/<Name>/ + render/
            new_project.create_project_db(db_path)
        except Exception as e:
            QMessageBox.critical(self, title, f"Could not create project:\n{e}")
            return
        self._on_project_created(db_path)
        if project_dirs.enabled():
            # Open Project starts at the projects root, not inside this
            # project's own folder
            _set_global_setting("last_project_folder", folder)

    def _on_project_created(self, db_path):
        self.current_project = db_path
        self.status_label.setText(f"Project: {db_path}")
        self.status_bar.showMessage("New project created")
        folder = os.path.dirname(db_path)
        if folder:
            _set_global_setting("last_project_folder", folder)
        _set_global_setting("current_project", db_path)
        _ensure_audiotmp_for(db_path)
        _ensure_undo_db_for(db_path)
        self._update_windows_menu()
        self._open_workspace_panels()

    def _open_project(self):
        start_dir = _get_global_setting("last_project_folder", "")
        import project_dirs
        if project_dirs.enabled() and not (start_dir and os.path.isdir(start_dir)):
            root = project_dirs.projects_root()      # first run: where projects go
            start_dir = root if os.path.isdir(root) else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Project", start_dir, "Project Database (*.db)"
        )
        if path:
            if self.workspace is not None and self.current_project:
                self._close_project()       # the old project's panels go
            self.current_project = path
            self.status_label.setText(f"Project: {path}")
            self.status_bar.showMessage("Project opened")
            folder = os.path.dirname(path)
            if folder:
                _set_global_setting("last_project_folder", folder)
            _set_global_setting("current_project", path)
            _ensure_audiotmp_for(path)
            _ensure_undo_db_for(path)
            _prune_proxies_for(path)
            self._update_windows_menu()
            self._open_workspace_panels()

    def _close_project(self):
        # Close every project window; only Project Manager (and Global
        # Settings, if open) stays up
        for attr in ("footage_window", "sequence_window", "project_settings_window"):
            w = getattr(self, attr, None)
            if w is not None:
                try:
                    w.close()
                except RuntimeError:
                    # Underlying Qt object already deleted
                    pass
                setattr(self, attr, None)
        # Render Manager windows belong to the project too (closed before
        # the timelines, so a running render is cancelled, not failed)
        try:
            import render_manager
            render_manager.close_all_render_managers()
        except ImportError:
            pass
        try:
            import sequence_timeline
            for timeline in list(sequence_timeline._open_windows.values()):
                try:
                    timeline.close()
                except RuntimeError:
                    pass
            sequence_timeline._open_windows.clear()
        except ImportError:
            pass
        if self.workspace is not None:
            self.workspace.project_closed()     # tabs and docks emptied
        # Proxy Manager windows belong to the project
        try:
            import proxy_manager
            for win in list(proxy_manager._open_windows):
                try:
                    win.close()
                except RuntimeError:
                    pass
            del proxy_manager._open_windows[:]
        except ImportError:
            pass
        # Relaunch must not reopen timelines or windows of a closed project
        _set_global_setting("open_timelines", "")
        _set_global_setting("open_players", "")
        keep = "global_settings" if self._window_is_open("settings_window") else ""
        _set_global_setting("open_windows", keep)

        self.current_project = None
        self.status_label.setText("No project open")
        self.status_bar.showMessage("Project closed")
        _set_global_setting("current_project", "")
        self._update_windows_menu()

    def _open_global_settings(self):
        if GlobalSettingsWindow is None:
            QMessageBox.warning(self, "Settings", "global_settings.py not found")
            return
        self.settings_window = GlobalSettingsWindow(self)
        if self.workspace is not None:
            self._show_as_dialog(self.settings_window)
            return
        # Under the menu bar on first open / monitor change
        place_from_project_manager(self.settings_window, self, "global_settings")
        self.settings_window.show()

    def _open_project_settings(self):
        if ProjectSettingsWindow is None:
            QMessageBox.warning(self, "Settings", "project_settings.py not found")
            return
        if not self.current_project:
            return
        self.project_settings_window = ProjectSettingsWindow(self)
        if self.workspace is not None:
            self._show_as_dialog(self.project_settings_window)
            return
        place_from_project_manager(self.project_settings_window, self,
                                   "project_settings")
        self.project_settings_window.show()

    def _show_as_dialog(self, win):
        # Unified window: a settings window is a dialog over the main window
        # (modal, centred on it, same macOS space even when the app is full
        # screen), not a separate top-level window
        win.setWindowFlags(Qt.Dialog)
        win.setWindowModality(Qt.ApplicationModal)
        win.adjustSize()
        win.resize(max(win.width(), 480), win.height())
        geo = self.frameGeometry()
        win.move(geo.center().x() - win.width() // 2,
                 geo.center().y() - win.height() // 2)
        win.show()
        win.raise_()
        win.activateWindow()

    def _open_sequence_manager(self):
        if SequenceManager is None:
            QMessageBox.warning(self, "Windows", "sequence_manager.py not found")
            return
        if not self.current_project:
            return
        if self.workspace is not None:
            win = getattr(self, "sequence_window", None)
            if win is not None and self._alive(win):
                self.workspace.show_dock(self.workspace.sequence_dock)
                return
            self.sequence_window = SequenceManager(self)
            self.workspace.open_sequences(self.sequence_window)
            return
        self.sequence_window = SequenceManager(self)
        place_from_project_manager(self.sequence_window, self, "SequenceManager",
                                   ("SequenceManager_w",))
        self.sequence_window.show()

    def _open_footage_manager(self):
        if FootageManager is None:
            QMessageBox.warning(self, "Windows", "footage_manager.py not found")
            return
        if not self.current_project:
            return
        if self.workspace is not None:
            win = getattr(self, "footage_window", None)
            if win is not None and self._alive(win):
                self.workspace.show_dock(self.workspace.footage_dock)
                return
            self.footage_window = FootageManager(self)
            self.workspace.open_footage(self.footage_window)
            return
        self.footage_window = FootageManager(self)
        place_from_project_manager(self.footage_window, self, "footage_manager",
                                   ("footage_manager_geometry",))
        self.footage_window.show()

    def _restore_geometry(self):
        geo = _get_global_setting("project_manager_geometry", "")
        if geo:
            try:
                parts = [int(p) for p in geo.split(",")]
                if len(parts) == 4:
                    self.setGeometry(parts[0], parts[1], parts[2], parts[3])
            except Exception:
                pass

    # Height of the macOS menu bar that slides over a fullscreen window
    FULLSCREEN_TOP_STRIP = 28

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.WindowStateChange
                and getattr(self, "workspace", None) is not None):
            # Fullscreen hides the menu bar and it slides down over the top
            # of the window: leave that strip free so the panel titles stay
            # reachable. Normal windows start at the top edge as before.
            top = self.FULLSCREEN_TOP_STRIP if self.isFullScreen() else 0
            self.setContentsMargins(0, top, 0, 0)

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.layout_memory_enabled:
            self._save_geometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.layout_memory_enabled:
            self._save_geometry()

    def _save_geometry(self):
        g = self.geometry()
        value = f"{g.x()},{g.y()},{g.width()},{g.height()}"
        _set_global_setting("project_manager_geometry", value)

    @staticmethod
    def _alive(win):
        # False once the Qt object behind a Python window is deleted
        try:
            win.objectName()
            return True
        except RuntimeError:
            return False

    def _window_is_open(self, attr):
        w = getattr(self, attr, None)
        return w is not None and w.isVisible()

    def _save_open_windows(self):
        names = []
        for name, attr in self.TRACKED_WINDOWS:
            if self._window_is_open(attr):
                names.append(name)
        _set_global_setting("open_windows", ",".join(names))

    def _restore_open_windows(self):
        value = _get_global_setting("open_windows", "") or ""
        names = [n.strip() for n in value.split(",") if n.strip()]
        openers = {
            "footage": self._open_footage_manager,
            "sequence": self._open_sequence_manager,
            "project_settings": self._open_project_settings,
            "global_settings": self._open_global_settings,
        }
        if self.workspace is not None:
            names = [n for n in names if n not in ("footage", "sequence")]
            if self.current_project:
                names = ["footage", "sequence"] + names
        for name in names:
            opener = openers.get(name)
            if opener is None:
                continue
            if name != "global_settings" and not self.current_project:
                continue
            opener()
        self._restore_open_timelines()

    def _restore_open_timelines(self):
        if not self.current_project or open_timeline is None:
            return
        parent = getattr(self, "sequence_window", None) or self
        player_ids = get_open_player_ids() if get_open_player_ids else []
        for sequence_id in get_open_timeline_ids():
            if sequence_exists(self.current_project, sequence_id):
                timeline = open_timeline(parent, sequence_id)
                # Reopen its Sequence Player if it was open at last close
                if timeline is not None and sequence_id in player_ids:
                    try:
                        from sequence_player import open_player_for
                        open_player_for(timeline)
                    except Exception as e:
                        print("Sequence Player restore failed: %s" % e)

    def closeEvent(self, event):
        if self.workspace is not None:
            self.workspace.save_layout()
        self._save_open_windows()
        # Snapshot open timelines before any child closeEvent can remove ids
        if set_app_quitting is not None:
            set_app_quitting(True)
        if snapshot_open_timelines is not None:
            snapshot_open_timelines()
        if self.layout_memory_enabled:
            self._save_geometry()
        # Closing Project Manager exits the application
        event.accept()
        QApplication.quit()


def print_build():
    # Build number from counter.txt next to this script, printed at launch
    # so the console shows which build is running
    path = app_paths.resource("counter.txt")
    try:
        with open(path, "r") as f:
            from version import APP_NAME, VERSION
            n = int(f.read().strip())
        try:
            import build_info
            print(f"{APP_NAME} {VERSION} build {build_info.short(build_info.status()['info'])} "
                  f"(upstream counter {n})")
        except Exception:
            print(f"{APP_NAME} {VERSION} BUILD {n}")
    except FileNotFoundError:
        print("BUILD missing")


def warn_missing_numpy():
    # numpy is what makes the preview audio mix usable; without it
    # sequence_preview_audio runs its pure-Python fallback
    try:
        import numpy  # noqa: F401
    except ImportError:
        print("WARNING: numpy not installed (pip install numpy): preview audio "
              "mix runs a slow pure-Python fallback (whole-source loads, no "
              "threads, no partial remix)")


def main():
    if "--render-worker" in sys.argv:
        # a split-render worker of the packaged app (render_farm.py starts it
        # this way): no windows, no project manager
        import render_worker
        sys.exit(render_worker.main(sys.argv[sys.argv.index("--render-worker") + 1:]))
    from version import APP_NAME as _name
    app_paths.set_mac_app_name(_name)       # before the application exists
    print_build()
    warn_missing_numpy()
    # Shared CUDA primary context before any window or preview worker
    try:
        from cuda_context import ensure_cuda
        ensure_cuda(0)
    except Exception as e:
        # print("CUDA launch init failed: %s" % e)
        pass
    app = QApplication(sys.argv)
    from version import APP_NAME, VERSION
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(VERSION)
    # The FLAVE icon in the Dock and on every window (instead of Python's)
    icon_path = app_paths.resource("assets", "FLAVE.png")
    if os.path.isfile(icon_path):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon_path))
    # Camera button over every top-level window's title bar
    try:
        from window_snapshot import install_window_snapshots
        install_window_snapshots(app)
    except Exception as e:
        # print("window snapshot install failed: %s" % e)
        pass
    # Immersive dark title bars on Windows in dark mode
    try:
        from dark_titlebar import install_dark_titlebars
        install_dark_titlebars(app)
    except Exception as e:
        # print("dark title bar install failed: %s" % e)
        pass
    window = ProjectManager()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
