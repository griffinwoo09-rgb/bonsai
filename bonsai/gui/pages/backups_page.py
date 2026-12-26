"""Backups page: every backup of the open world, restore, and how long automatic ones are kept."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QHeaderView, QSpinBox, QTableWidget,
                               QTableWidgetItem)

from ...core import backup
from ..util import human_size, stamp, time_ago
from ..widgets import Section, button, confirm, error, hline, info, label
from .common import Page


class BackupsPage(Page):
    def __init__(self, state):
        super().__init__(state, "Backups")
        self.b_zip = button("Back up now", kind="primary", slot=lambda: self.backup_now())
        self.add_action(self.b_zip)

        lst = Section("Backups of this world", fill=True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Made", "Why", "Size", "Deleted"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (0, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(220)
        self.table.itemSelectionChanged.connect(self._sel_changed)
        self.table.doubleClicked.connect(lambda _i: self._restore())
        lst.add(self.table)
        self.empty = label("No backups yet. Click “Back up now” to make one.", "Muted")
        lst.add(self.empty)
        act = QHBoxLayout()
        self.b_restore = button("Restore…", kind="primary", slot=self._restore)
        self.b_show = button("Show in Explorer", slot=self._show)
        self.b_delete = button("Delete…", kind="danger", slot=self._delete)
        act.addWidget(self.b_restore)
        act.addWidget(self.b_show)
        act.addStretch(1)
        act.addWidget(self.b_delete)
        lst.add(act)
        lst.add(label("Restoring puts the world back exactly as it was in the backup. The world is backed up "
                      "first, so a restore can be undone too.", "Faint", wrap=True))
        lst.body.setStretchFactor(self.table, 1000)
        lst.body.addStretch(1)  # keeps the rest together while there is no table
        self.lay.addWidget(lst, 1)
        self.lay.addWidget(hline())

        opts = Section("Settings")
        self.ask = QCheckBox("Offer a backup when a world is opened")
        self.ask.toggled.connect(lambda on: setattr(self.state, "ask_backup_on_open", on))
        opts.add(self.ask)
        self.auto = QCheckBox("Back up automatically before every change")
        self.auto.toggled.connect(self._auto)
        opts.add(self.auto)
        row = QHBoxLayout()
        row.addWidget(label("Delete automatic backups after"))
        self.days = QSpinBox()
        self.days.setRange(0, 3650)
        self.days.setSuffix(" days")
        self.days.setSpecialValueText("never")
        self.days.setFixedWidth(90)
        self.days.valueChanged.connect(self._days)
        row.addWidget(self.days)
        row.addStretch(1)
        opts.add(row)
        opts.add(label("Backups you make yourself are never deleted, and neither is the newest backup of a world.",
                       "Faint", wrap=True))
        row2 = QHBoxLayout()
        row2.addWidget(label("Saved in", "Muted"))
        self.root_label = label("", "Muted", selectable=True)
        row2.addWidget(self.root_label, 1)
        row2.addWidget(button("Open", slot=self._open_root))
        row2.addWidget(button("Change…", slot=self._change_root))
        opts.add(row2)
        self.lay.addWidget(opts)
        self.items: list[backup.BackupInfo] = []

    def activated(self) -> None:
        self.refresh()

    def on_world(self, world) -> None:
        self.refresh()

    def on_modified(self, what: str) -> None:
        if what in ("backups", "all"):
            self.refresh()

    def refresh(self) -> None:
        for box, value in ((self.ask, self.state.ask_backup_on_open), (self.auto, self.state.auto_backup)):
            box.blockSignals(True)
            box.setChecked(value)
            box.blockSignals(False)
        self.days.blockSignals(True)
        self.days.setValue(self.state.backup_days)
        self.days.blockSignals(False)
        self.root_label.setText(self.state.backup_root)
        w = self.world
        self.items = backup.list_backups(w.path, self.state.backup_root) if w else []
        days = self.state.backup_days
        self.table.setRowCount(len(self.items))
        for r, b in enumerate(self.items):
            if not b.auto:
                when = "never (made by you)"
            elif r == 0:
                when = "never (newest)"
            elif days <= 0:
                when = "never"
            else:
                when = time.strftime("%Y-%m-%d", time.localtime(b.created + days * 86400))
            for c, v in enumerate([f"{stamp(b.created)}  ·  {time_ago(int(b.created * 1000))}", b.label,
                                   human_size(b.size), when]):
                it = QTableWidgetItem(v)
                if c == 2:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.table.setVisible(bool(self.items))
        self.empty.setVisible(w is not None and not self.items)
        self.b_zip.setEnabled(w is not None)
        self._sel_changed()

    def _days(self, n: int) -> None:
        self.state.backup_days = n
        self.refresh()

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

    def backup_now(self, label: str = "Manual backup", auto: bool = False) -> None:
        """Zip the world.  ``auto`` backups (e.g. the one offered when a world opens) expire; manual ones don't."""
        w = self.world
        if w is None:
            return
        if self.state.writer is not None:
            error(self, "Busy", self.state.busy_message())
            return
        root = self.state.backup_root
        self.state.writer = "Backing up"  # no change may rewrite files while they are being zipped

        def work(ctx):
            return backup.zip_world(w.path, root=root, label=label, auto=auto,
                                    progress=lambda d, t: ctx.progress(d, t, "Backing up the world"),
                                    cancelled=ctx.cancelled)

        def done(path):
            self.state.writer = None
            self.state.last_backup = path
            self.refresh()
            self.state.status.emit(f"Backed up “{w.name}”")

        def failed(msg, tb):
            self.state.writer = None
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
