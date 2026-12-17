"""Backups tab: automatic full-world zips before every change, manual zips, restore."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QHeaderView, QSpinBox, QTableWidget,
                               QTableWidgetItem)

from ...core import backup
from ..util import human_size, stamp
from ..widgets import Section, button, confirm, error, hline, info, label
from .common import Page


class BackupsPage(Page):
    def __init__(self, state):
        super().__init__(state)
        self.b_zip = button("Back up now", kind="primary", slot=self.backup_now)
        self.add_action(button("Open folder", slot=self._open_root))
        self.add_action(self.b_zip)
        opts = Section("Settings")
        self.auto = QCheckBox("Zip the whole world before every change")
        self.auto.toggled.connect(self._auto)
        opts.add(self.auto)
        row = QHBoxLayout()
        row.addWidget(label("Keep the newest"))
        self.keep = QSpinBox()
        self.keep.setRange(0, 999)
        self.keep.setSpecialValueText("all")
        self.keep.setFixedWidth(70)
        self.keep.valueChanged.connect(lambda v: setattr(self.state, "keep_backups", v))
        row.addWidget(self.keep)
        row.addWidget(label("automatic backups per world (manual ones are never deleted)", "Muted"))
        row.addStretch(1)
        opts.add(row)
        row2 = QHBoxLayout()
        self.root_label = label("", "Muted", selectable=True)
        row2.addWidget(self.root_label, 1)
        row2.addWidget(button("Change…", slot=self._change_root))
        opts.add(row2)
        self.lay.addWidget(opts)
        self.lay.addWidget(hline())
        lst = Section("Backups of this world", fill=True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Reason", "Type", "Size"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(20)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(220)
        self.table.itemSelectionChanged.connect(self._sel_changed)
        lst.add(self.table)
        act = QHBoxLayout()
        self.b_restore = button("Restore", kind="primary", slot=self._restore)
        self.b_show = button("Show in Explorer", slot=self._show)
        self.b_delete = button("Delete", kind="danger", slot=self._delete)
        act.addWidget(self.b_restore)
        act.addWidget(self.b_show)
        act.addStretch(1)
        act.addWidget(self.b_delete)
        lst.add(act)
        lst.add(label("Restoring replaces the world's files with the backup. The current state is zipped first, "
                      "so a restore can be undone too.", "Faint", wrap=True))
        self.lay.addWidget(lst, 1)
        self.items: list[backup.BackupInfo] = []

    def activated(self) -> None:
        self.refresh()

    def on_world(self, world) -> None:
        self.refresh()

    def on_modified(self, what: str) -> None:
        if what in ("backups", "all"):
            self.refresh()

    def refresh(self) -> None:
        self.auto.blockSignals(True)
        self.auto.setChecked(self.state.auto_backup)
        self.auto.blockSignals(False)
        self.keep.blockSignals(True)
        self.keep.setValue(self.state.keep_backups)
        self.keep.blockSignals(False)
        self.root_label.setText(self.state.backup_root)
        w = self.world
        self.items = backup.list_backups(w.path, self.state.backup_root) if w else []
        self.table.setRowCount(len(self.items))
        for r, b in enumerate(self.items):
            for c, v in enumerate([stamp(b.created), b.label, "automatic" if b.auto else "manual",
                                   human_size(b.size)]):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.b_zip.setEnabled(w is not None)
        self._sel_changed()

    def _sel_changed(self) -> None:
        has = self._selected() is not None
        for b in (self.b_restore, self.b_show, self.b_delete):
            b.setEnabled(has)

    def _auto(self, on: bool) -> None:
        if not on and not confirm(self, "Turn off automatic backups",
                                  "Changes will be written without a backup and can't be undone.", "Turn off",
                                  danger=True):
            self.auto.blockSignals(True)
            self.auto.setChecked(True)
            self.auto.blockSignals(False)
            return
        self.state.auto_backup = on

    def _change_root(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Folder for backups", self.state.backup_root)
        if p:
            self.state.backup_root = p
            self.refresh()

    def _open_root(self) -> None:
        p = backup.world_backup_dir(self.world.path, self.state.backup_root) if self.world else self.state.backup_root
        os.makedirs(p, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def _selected(self) -> backup.BackupInfo | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        r = rows[0].row() if rows else -1
        return self.items[r] if 0 <= r < len(self.items) else None

    def _show(self) -> None:
        b = self._selected()
        if b:
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(b.path)))

    def _delete(self) -> None:
        b = self._selected()
        if not b or not confirm(self, "Delete backup", f"Permanently delete the backup from {stamp(b.created)}?",
                                "Delete", danger=True):
            return
        try:
            os.remove(b.path)
        except OSError as exc:
            error(self, "Could not delete", str(exc))
        self.refresh()

    def backup_now(self) -> None:
        w = self.world
        if w is None:
            return
        root = self.state.backup_root

        def work(ctx):
            return backup.zip_world(w.path, root=root, label="Manual backup", auto=False,
                                    progress=lambda d, t: ctx.progress(d, t, "Zipping the world"),
                                    cancelled=ctx.cancelled)

        def done(path):
            self.refresh()
            self.state.status.emit(f"Backed up to {path}")

        def failed(msg, tb):
            if msg != "cancelled":
                error(self, "Backup failed", msg, tb)

        self.state.run("Backing up", work, done, failed)

    def _restore(self) -> None:
        b, w = self._selected(), self.world
        if not b or w is None:
            return
        win = self.window()
        if hasattr(win, "pages") and not win.pages["nbt"].confirm_close_world_tabs():
            return
        if not confirm(self, "Restore backup", f"Replace the world with the backup from {stamp(b.created)}?",
                       "Restore", danger=True,
                       detail="The current state is zipped first (if automatic backups are on), so this can be "
                              "undone."):
            return
        path = w.path

        def work(ctx):
            ctx.progress(0, 0, "Restoring")
            backup.restore_zip(b.path, path, staging_root=os.path.dirname(b.path))
            return path

        def done(p, _zip):
            self.state.open_world(p)
            info(self, "Restored", "The world was restored from the backup.")

        # trim=False: never let retention delete the very backup being restored
        self.state.change(self, "Restore backup", work=work, on_done=done, trim=False)
