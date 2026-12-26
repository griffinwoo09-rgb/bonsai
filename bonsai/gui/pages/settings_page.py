"""World settings page: name, mode, difficulty, seed, spawn, time, weather and game rules."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QIntValidator, QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QSpinBox,
                               QTableWidget, QTableWidgetItem, QWidget)

from ...core.settings import WorldSettings
from ..util import num
from ..widgets import Note, Section, button, confirm, error, label, pad_numbers
from .common import Page

GAME_MODES = ["Survival", "Creative", "Adventure", "Spectator"]
DIFFICULTIES = ["Peaceful", "Easy", "Normal", "Hard"]
TIMES = [("Sunrise", 0), ("Day", 1000), ("Noon", 6000), ("Sunset", 12000), ("Night", 13000), ("Midnight", 18000)]


def _spin(lo: int, hi: int) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setMinimumWidth(76)
    return s


class SettingsPage(Page):
    def __init__(self, state):
        super().__init__(state, "World settings")
        self.b_revert = button("Revert", slot=self.load)
        self.b_save = button("Save", kind="primary", slot=self.save)
        self.add_action(self.b_revert)
        self.add_action(self.b_save)
        self.banner = Note("warning", "")
        self.banner.hide()
        self.lay.addWidget(self.banner)

        row = QHBoxLayout()
        row.setSpacing(0)
        gen = Section("General")
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.name = QLineEdit()
        self.mode = QComboBox()
        self.mode.addItems(GAME_MODES)
        self.diff = QComboBox()
        self.diff.addItems(DIFFICULTIES)
        self.hardcore = QCheckBox("Hardcore")
        self.locked = QCheckBox("Difficulty locked")
        self.cheats = QCheckBox("Allow cheats (commands)")
        for r, (t, w) in enumerate([("World name", self.name), ("Default game mode", self.mode),
                                    ("Difficulty", self.diff)]):
            g.addWidget(label(t, "Muted"), r, 0)
            g.addWidget(w, r, 1)
        g.addWidget(self.hardcore, 3, 1)
        g.addWidget(self.locked, 4, 1)
        g.addWidget(self.cheats, 5, 1)
        gen.add(g)
        row.addWidget(gen, 1)

        wg = Section("World generation & spawn")
        g2 = QGridLayout()
        g2.setHorizontalSpacing(12)
        g2.setVerticalSpacing(8)
        self.seed = QLineEdit()
        self.seed.setValidator(QRegularExpressionValidator(QRegularExpression(r"-?\d{1,19}"), self))
        self.structures = QCheckBox("Generate structures")
        g2.addWidget(label("Seed", "Muted"), 0, 0)
        g2.addWidget(self.seed, 0, 1, 1, 3)
        g2.addWidget(self.structures, 1, 1, 1, 3)
        self.sx, self.sy, self.sz = _spin(-30_000_000, 30_000_000), _spin(-2048, 4096), _spin(-30_000_000, 30_000_000)
        g2.addWidget(label("Spawn X / Y / Z", "Muted"), 2, 0)
        g2.addWidget(self.sx, 2, 1)
        g2.addWidget(self.sy, 2, 2)
        g2.addWidget(self.sz, 2, 3)
        self.spawn_dim = QComboBox()
        self.spawn_dim.setEditable(True)
        g2.addWidget(label("Spawn dimension", "Muted"), 3, 0)
        g2.addWidget(self.spawn_dim, 3, 1, 1, 3)
        wg.add(g2)
        wg.add(label("A new seed only affects chunks generated from now on.", "Faint", wrap=True))
        row.addWidget(wg, 1)
        self.lay.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(0)
        tw = Section("Time & weather")
        self.clock_grid = QGridLayout()
        self.clock_grid.setHorizontalSpacing(8)
        self.clock_grid.setVerticalSpacing(6)
        tw.add(self.clock_grid)
        g3 = QGridLayout()
        g3.setHorizontalSpacing(12)
        g3.setVerticalSpacing(8)
        self.raining = QCheckBox("Raining")
        self.thundering = QCheckBox("Thundering")
        self.rain_time = _spin(0, 2_147_483_647)
        self.thunder_time = _spin(0, 2_147_483_647)
        self.clear_time = _spin(0, 2_147_483_647)
        g3.addWidget(self.raining, 0, 0)
        g3.addWidget(self.thundering, 0, 1)
        for r, (t, w) in enumerate([("Rain changes in (ticks)", self.rain_time),
                                    ("Thunder changes in (ticks)", self.thunder_time),
                                    ("Forced clear weather (ticks)", self.clear_time)], start=1):
            g3.addWidget(label(t, "Muted"), r, 0)
            g3.addWidget(w, r, 1)
        tw.add(g3)
        row2.addWidget(tw, 1)

        rules = Section("Game rules", fill=True)
        self.rule_filter = QLineEdit()
        self.rule_filter.setPlaceholderText("Filter rules…")
        self.rule_filter.setClearButtonEnabled(True)
        self.rule_filter.textChanged.connect(self._filter_rules)
        rules.add(self.rule_filter)
        self.rules = QTableWidget(0, 2)
        self.rules.setHorizontalHeaderLabels(["Rule", "Value"])
        self.rules.verticalHeader().hide()
        self.rules.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.rules.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.rules.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.rules.horizontalHeader().resizeSection(1, 130)
        self.rules.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.rules.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.rules.setMinimumHeight(360)
        rules.add(self.rules)
        row2.addWidget(rules, 1)
        self.lay.addLayout(row2)
        self.lay.addStretch(1)
        self.ws: WorldSettings | None = None
        self.clock_spins: dict[str, QSpinBox] = {}
        self.rule_widgets: dict[str, tuple[str, QWidget, object]] = {}

    def on_world(self, world) -> None:
        if world is not None:
            self.load()

    def on_modified(self, what: str) -> None:
        if what == "all" and self.world is not None:
            self.load()

    def load(self) -> None:
        w = self.world
        self.ws = None
        self.banner.hide()
        if w is None:
            return
        try:
            ws = WorldSettings(w)
        except Exception as exc:
            self.banner.set_text(f"World settings are unavailable: {exc}")
            self.banner.show()
            self.setEnabled(True)
            self.b_save.setEnabled(False)
            return
        self.ws = ws
        self.b_save.setEnabled(True)
        self.name.setText(ws.level_name)
        self.mode.setCurrentIndex(max(0, min(3, ws.game_type)))
        self.diff.setCurrentIndex(max(0, min(3, ws.difficulty)))
        self.hardcore.setChecked(ws.hardcore)
        self.locked.setChecked(ws.difficulty_locked)
        self.cheats.setChecked(ws.allow_commands)
        seed = ws.seed
        self.seed.setText(str(seed) if seed is not None else "")
        self.seed.setEnabled(seed is not None)
        gs = ws.generate_structures
        self.structures.setChecked(bool(gs))
        self.structures.setEnabled(gs is not None)
        x, y, z, d = ws.spawn
        self.sx.setValue(x)
        self.sy.setValue(y)
        self.sz.setValue(z)
        self.spawn_dim.clear()
        for dim in w.dimensions:
            self.spawn_dim.addItem(dim.id)
        self.spawn_dim.setCurrentText(d)
        self.spawn_dim.setEnabled(ws.has_spawn_dimension)
        # clocks
        while self.clock_grid.count():
            it = self.clock_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.clock_spins = {}
        for r, (key, ticks) in enumerate(ws.clocks().items()):
            name = "Day time" if key == "DayTime" else key.split(":", 1)[-1].replace("_", " ").title() + " clock"
            sp = QSpinBox()
            sp.setRange(0, 2_147_483_647)
            sp.setValue(int(min(ticks, 2_147_483_647)))
            sp.setToolTip(f"Day {ticks // 24000 + 1}, time of day {ticks % 24000}")
            self.clock_spins[key] = sp
            self.clock_grid.addWidget(label(name, "Muted"), r * 2, 0)
            self.clock_grid.addWidget(sp, r * 2, 1, 1, 3)
            quick = QHBoxLayout()
            for text, t in TIMES:
                b = button(text, kind="flat")
                b.setStyleSheet("padding: 1px 4px;")
                b.clicked.connect(lambda _c=False, s=sp, t=t: s.setValue((s.value() // 24000) * 24000 + t))
                quick.addWidget(b)
            qw = QWidget()
            qw.setLayout(quick)
            self.clock_grid.addWidget(qw, r * 2 + 1, 1, 1, 3)
        pad_numbers(self)
        self.raining.setChecked(bool(ws.weather("raining")))
        self.thundering.setChecked(bool(ws.weather("thundering")))
        self.rain_time.setValue(ws.weather("rain_time"))
        self.thunder_time.setValue(ws.weather("thunder_time"))
        self.clear_time.setValue(ws.weather("clear_weather_time"))
        # rules
        rules = ws.game_rules()
        self.rules.setRowCount(len(rules))
        self.rule_widgets = {}
        for r, (key, kind, value) in enumerate(rules):
            nice = key.split(":", 1)[-1].replace("_", " ")
            nice = nice[0].upper() + nice[1:] if nice else key
            it = QTableWidgetItem(nice)
            it.setToolTip(key)
            self.rules.setItem(r, 0, it)
            if kind == "bool":
                w2 = QCheckBox()
                w2.setChecked(bool(value))
                holder = QWidget()
                hl = QHBoxLayout(holder)
                hl.setContentsMargins(10, 0, 0, 0)
                hl.addWidget(w2)
                self.rules.setCellWidget(r, 1, holder)
            elif kind == "int":
                w2 = QSpinBox()
                w2.setRange(-2_147_483_648, 2_147_483_647)
                w2.setValue(int(value))
                self.rules.setCellWidget(r, 1, w2)
            else:
                w2 = QLineEdit(str(value))
                self.rules.setCellWidget(r, 1, w2)
            self.rule_widgets[key] = (kind, w2, value)
        self._filter_rules(self.rule_filter.text())
        if w.is_locked():
            self.banner.set_text("This world is open in Minecraft. The game rewrites these files when it saves, so "
                                 "leave the world before saving here.")
            self.banner.show()

    def _filter_rules(self, text: str) -> None:
        t = text.lower().strip()
        for r in range(self.rules.rowCount()):
            it = self.rules.item(r, 0)
            hide = bool(t) and t not in it.text().lower() and t not in it.toolTip().lower()
            self.rules.setRowHidden(r, hide)

    def save(self) -> None:
        ws, w = self.ws, self.world
        if ws is None or w is None:
            return
        if w.is_locked():
            error(self, "World is open in Minecraft", "Leave the world in Minecraft first.")
            return
        changed = ws.changed_on_disk()
        if changed and not confirm(self, "Files changed on disk", "These files changed after they were loaded: "
                                   + ", ".join(changed) + ". Overwrite them?", "Overwrite", danger=True):
            return
        try:
            if self.name.text() != ws.level_name:
                ws.level_name = self.name.text()
            if self.mode.currentIndex() != ws.game_type:
                ws.game_type = self.mode.currentIndex()
            if self.diff.currentIndex() != ws.difficulty:
                ws.difficulty = self.diff.currentIndex()
            if self.hardcore.isChecked() != ws.hardcore:
                ws.hardcore = self.hardcore.isChecked()
            if self.locked.isChecked() != ws.difficulty_locked:
                ws.difficulty_locked = self.locked.isChecked()
            if self.cheats.isChecked() != ws.allow_commands:
                ws.allow_commands = self.cheats.isChecked()
            if ws.seed is not None and self.seed.text().strip():
                new_seed = int(self.seed.text())
                if not -(1 << 63) <= new_seed < (1 << 63):
                    raise ValueError("The seed must fit in a 64-bit number")
                if new_seed != ws.seed:
                    ws.seed = new_seed
            if ws.generate_structures is not None and self.structures.isChecked() != ws.generate_structures:
                ws.generate_structures = self.structures.isChecked()
            x, y, z, d = ws.spawn
            nd = self.spawn_dim.currentText().strip() or d
            if (self.sx.value(), self.sy.value(), self.sz.value(), nd) != (x, y, z, d):
                ws.set_spawn(self.sx.value(), self.sy.value(), self.sz.value(),
                             nd if ws.has_spawn_dimension else None)
            clocks = ws.clocks()
            for key, sp in self.clock_spins.items():
                if sp.value() != min(clocks.get(key, 0), 2_147_483_647):
                    ws.set_clock(key, sp.value())
            for key, cb in (("raining", self.raining), ("thundering", self.thundering)):
                if int(cb.isChecked()) != ws.weather(key):
                    ws.set_weather(key, int(cb.isChecked()))
            for key, sp in (("rain_time", self.rain_time), ("thunder_time", self.thunder_time),
                            ("clear_weather_time", self.clear_time)):
                if sp.value() != ws.weather(key):
                    ws.set_weather(key, sp.value())
            for key, (kind, wdg, old) in self.rule_widgets.items():
                if kind == "bool":
                    new = wdg.isChecked()
                elif kind == "int":
                    new = wdg.value()
                else:
                    new = wdg.text()
                if new != old:
                    ws.set_game_rule(key, new)
            if not ws.dirty:
                self.state.status.emit("Nothing changed")
                return
        except Exception as exc:
            error(self, "Could not save settings", str(exc))
            return

        def done(saved, _zip):
            self.state.status.emit("Saved " + ", ".join(saved))
            self.state.reload_world()

        self.state.change(self, "Save world settings", main=lambda: ws.save(None), on_done=done)
