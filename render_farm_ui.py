# render_farm_ui.py
# The Machines dialog of the split render: how many render workers this Mac
# runs, whether they yield to other apps, and the other Macs that can take
# part (reached over ssh). The engine is render_farm.py. ASCII only.

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QFormLayout,
)

import render_farm

COLS = ["On", "Name", "Host", "User", "FLAVE folder", "Workers"]
HELP = (
    "Another Mac can render part of a video while you keep working on this one. "
    "It needs: ssh that logs in without a password (ssh-copy-id), FLAVE and its "
    "Python environment in the folder below (the same version as this Mac: git pull "
    "there), and ffmpeg. Media that is not at the same path on both Macs is copied "
    "to it once, in the background.")


class MachinesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Render Machines")
        self.setModal(True)
        self.resize(720, 460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 16)
        self.workers_spin.setValue(render_farm.local_workers())
        self.workers_spin.setToolTip(
            "Pieces of a render this Mac works on at once. A few (2 to 4) speed up a "
            "render on a Mac with many cores; 1 renders in one process, as before.")
        form.addRow("Workers on this Mac", self.workers_spin)
        self.nice_check = QCheckBox("Run workers at low priority (keeps this Mac responsive)")
        self.nice_check.setChecked(render_farm.low_priority())
        form.addRow("", self.nice_check)
        lay.addLayout(form)

        lay.addWidget(QLabel("Other Macs"))
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        lay.addWidget(self.table, 1)
        for r in render_farm.load_remotes():
            self._add_row(r)

        row = QHBoxLayout()
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add_row(
            {"name": "", "host": "", "user": "", "app_dir": "~/projects/FLAVE",
             "workers": 2, "enabled": True}))
        row.addWidget(add)
        rem = QPushButton("Remove")
        rem.clicked.connect(self._remove)
        row.addWidget(rem)
        test = QPushButton("Test")
        test.setToolTip("Checks ssh, the FLAVE folder and that both Macs run the same code.")
        test.clicked.connect(self._test)
        row.addWidget(test)
        row.addStretch(1)
        lay.addLayout(row)

        note = QLabel(HELP)
        note.setWordWrap(True)
        lay.addWidget(note)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _add_row(self, r):
        i = self.table.rowCount()
        self.table.insertRow(i)
        on = QTableWidgetItem()
        on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
        on.setCheckState(Qt.Checked if r.get("enabled", True) else Qt.Unchecked)
        self.table.setItem(i, 0, on)
        for c, key in ((1, "name"), (2, "host"), (3, "user"), (4, "app_dir")):
            self.table.setItem(i, c, QTableWidgetItem(str(r.get(key, ""))))
        spin = QSpinBox()
        spin.setRange(1, 16)
        spin.setValue(int(r.get("workers", 2)))
        self.table.setCellWidget(i, 5, spin)

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)

    def _row(self, i):
        text = lambda c: (self.table.item(i, c).text() if self.table.item(i, c) else "").strip()
        host = text(2)
        return {"name": text(1) or host, "host": host, "user": text(3),
                "app_dir": text(4) or "~/projects/FLAVE",
                "workers": self.table.cellWidget(i, 5).value(),
                "enabled": self.table.item(i, 0).checkState() == Qt.Checked}

    def _rows(self):
        return [r for r in (self._row(i) for i in range(self.table.rowCount())) if r["host"]]

    def _test(self):
        sel = self.table.selectedIndexes()
        if not sel:
            QMessageBox.information(self, "Render Machines", "Select a machine to test.")
            return
        r = self._row(sel[0].row())
        if not r["host"]:
            return
        self.setCursor(Qt.WaitCursor)
        try:
            info = render_farm.check_remote(r)
            QMessageBox.information(
                self, "Render Machines",
                "%s is ready (%s, same FLAVE code)." % (r["name"], info.get("arch") or "ok"))
        except render_farm.FarmError as e:
            QMessageBox.warning(self, "Render Machines", str(e))
        finally:
            self.unsetCursor()

    def _save(self):
        render_farm.save_remotes(self._rows())
        from global_settings import _set_global_setting
        _set_global_setting(render_farm.SETTING_WORKERS, str(self.workers_spin.value()))
        _set_global_setting(render_farm.SETTING_LOW_PRIORITY, "1" if self.nice_check.isChecked() else "0")
        self.accept()


def open_machines_dialog(parent=None):
    # True if the settings were saved
    return MachinesDialog(parent).exec() == QDialog.Accepted
