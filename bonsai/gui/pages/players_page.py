"""Players page: stats, abilities, position and inventories of every player."""
from __future__ import annotations

import hashlib

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSpinBox, QTabWidget,
                               QVBoxLayout, QWidget)

from ...core import nbt, render
from ...core.players import (EQUIPMENT_SLOTS, GAME_MODES, PlayerData, enchantment_summary, item_count, item_id,
                             item_label, make_item, set_item_count)
from .. import icons, theme
from ..nbt_editor import SnbtDialog
from ..widgets import FormDialog, Note, Section, button, confirm, error, label
from .common import Page


def _item_color(iid: str) -> QColor:
    c = render.color_table().blocks.get(iid)
    if c is not None and c[3] > 60:
        return QColor(c[0], c[1], c[2])
    h = hashlib.md5(iid.encode()).digest()
    return QColor(70 + h[0] % 120, 70 + h[1] % 120, 70 + h[2] % 120)


def _abbrev(iid: str) -> str:
    name = iid.split(":", 1)[-1]
    parts = [p for p in name.split("_") if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    return name[:2].title()


class SlotButton(QPushButton):
    def __init__(self, container: str, slot, caption: str = ""):
        super().__init__()
        self.container, self.slot, self.caption = container, slot, caption
        self.setFixedSize(QSize(46, 46))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_item(self, item) -> None:
        th = theme.current()
        if item is None:
            self.setText(self.caption)
            self.setToolTip(f"Empty {self.caption.lower() or 'slot'} – click to add an item")
            self.setStyleSheet(f"QPushButton {{ background: {th.field}; border: 1px solid {th.border}; "
                               f"border-radius: 6px; padding: 0px; min-height: 44px; max-height: 44px; color: {th.faint}; font-size: 7pt; }}"
                               f"QPushButton:hover {{ border-color: {th.accent}; }}")
            return
        iid = item_id(item)
        col = _item_color(iid)
        text_col = "#111" if col.lightness() > 150 else "#fff"
        n = item_count(item)
        self.setText(f"{_abbrev(iid)}\n{n if n != 1 else ''}")
        ench = enchantment_summary(item)
        tip = f"<b>{item_label(item)}</b><br>{iid} × {n}"
        if ench:
            tip += f"<br><span style='color:{th.enchanted}'>{ench}</span>"
        comps = item.get("components")
        if comps is not None and len(comps):
            tip += f"<br><span style='color:{th.muted}'>{len(comps)} component(s)</span>"
        self.setToolTip(tip)
        border = th.enchanted if ench else col.darker(140).name()
        self.setStyleSheet(f"QPushButton {{ background: {col.name()}; color: {text_col}; border: 2px solid {border}; "
                           f"border-radius: 6px; padding: 0px; min-height: 44px; max-height: 44px; font-weight: 700; font-size: 8pt; }}"
                           f"QPushButton:hover {{ border-color: {th.accent}; }}")


class ItemDialog(FormDialog):
    def __init__(self, parent, item, item_ids: list[str], legacy: bool):
        super().__init__(parent, "Edit item", "Apply")
        self.item = nbt.copy_tag(item) if item is not None else None
        self.legacy = legacy
        self.remove = False
        self.lay.addWidget(label("Item id", "Muted"))
        self.id_box = QComboBox()
        self.id_box.setEditable(True)
        self.id_box.addItems(item_ids)
        comp = QCompleter(item_ids, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.id_box.setCompleter(comp)
        self.id_box.setCurrentText(item_id(item) if item is not None else "minecraft:")
        self.lay.addWidget(self.id_box)
        self.lay.addWidget(label("Count", "Muted"))
        self.count = QSpinBox()
        self.count.setRange(1, 127 if legacy else 99)
        self.count.setValue(max(1, item_count(item)) if item is not None else 1)
        self.lay.addWidget(self.count)
        row = QHBoxLayout()
        self.b_adv = button("Edit all data (SNBT)…", "text", slot=self._advanced,
                            tip="Enchantments, names, damage and every other component")
        row.addWidget(self.b_adv)
        row.addStretch(1)
        if item is not None:
            row.addWidget(button("Remove item", "trash", kind="ghost", slot=self._remove))
        self.lay.addLayout(row)
        self.finish_layout()

    def _remove(self) -> None:
        self.remove = True
        self.accept()

    def _advanced(self) -> None:
        base = self.build()
        if base is None:
            return
        dlg = SnbtDialog(self, "Item data", base, "The full item compound: id, count and components.",
                         nbt.TAG_COMPOUND)
        if dlg.exec() and dlg.result_tag is not None:
            self.item = dlg.result_tag
            self.id_box.setCurrentText(item_id(self.item))
            self.count.setValue(max(1, min(self.count.maximum(), item_count(self.item))))

    def build(self):
        iid = self.id_box.currentText().strip().lower()
        if ":" not in iid:
            iid = "minecraft:" + iid
        if iid.endswith(":") or " " in iid:
            error(self, "Invalid item", "Enter an item id such as minecraft:diamond.")
            return None
        item = self.item if self.item is not None else make_item(iid, 1, self.legacy)
        item["id"] = nbt.String(iid)
        set_item_count(item, self.count.value())
        return item

    def accept(self) -> None:
        if not self.remove and self.build() is None:
            return
        super().accept()


class PlayersPage(Page):
    def __init__(self, state):
        super().__init__(state, "Players", scroll=False)
        self.b_nbt = button("Open in NBT editor", slot=self._open_nbt)
        self.b_revert = button("Revert", slot=self._revert)
        self.b_save = button("Save", kind="primary", slot=self.save)
        for b in (self.b_nbt, self.b_revert, self.b_save):
            self.add_action(b)
        body = QHBoxLayout()
        body.setSpacing(4)
        self.list = QListWidget()
        self.list.setFixedWidth(180)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setIconSize(QSize(16, 16))
        self.list.currentRowChanged.connect(self._select)
        body.addWidget(self.list)

        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        detail = QWidget()
        detail.setObjectName("Page")
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(0, 0, 4, 0)
        dl.setSpacing(4)
        self.banner = Note("warning", "")
        self.banner.hide()
        dl.addWidget(self.banner)
        self.who = label("", "Big")
        self.who.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.who.setContentsMargins(18, 4, 18, 0)
        dl.addWidget(self.who)
        row = QHBoxLayout()
        row.setSpacing(0)

        st = Section("Status")
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.mode = QComboBox()
        self.mode.addItems(GAME_MODES)
        self.health = QDoubleSpinBox()
        self.health.setRange(0, 1024)
        self.health.setDecimals(1)
        self.food = QSpinBox()
        self.food.setRange(0, 20)
        self.saturation = QDoubleSpinBox()
        self.saturation.setRange(0, 20)
        self.saturation.setDecimals(1)
        self.level = QSpinBox()
        self.level.setRange(0, 21863)
        self.xp = QDoubleSpinBox()
        self.xp.setRange(0, 0.9999)
        self.xp.setDecimals(3)
        self.xp.setSingleStep(0.05)
        for r, (text, w) in enumerate([("Game mode", self.mode), ("Health", self.health), ("Food", self.food),
                                       ("Saturation", self.saturation), ("XP level", self.level),
                                       ("XP progress", self.xp)]):
            g.addWidget(label(text, "Muted"), r, 0)
            g.addWidget(w, r, 1)
        st.add(g)
        ab = QGridLayout()
        self.a_mayfly = QCheckBox("Can fly")
        self.a_flying = QCheckBox("Flying now")
        self.a_invuln = QCheckBox("Invulnerable")
        self.a_build = QCheckBox("Instant build")
        for i, cb in enumerate((self.a_mayfly, self.a_flying, self.a_invuln, self.a_build)):
            ab.addWidget(cb, i // 2, i % 2)
        st.add(ab)
        st.add(button("Heal & feed", slot=self._heal))
        row.addWidget(st, 1)

        pos = Section("Position")
        pg = QGridLayout()
        pg.setHorizontalSpacing(12)
        pg.setVerticalSpacing(8)
        self.dim = QComboBox()
        self.dim.setEditable(True)
        self.px, self.py, self.pz = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for s in (self.px, self.py, self.pz):
            s.setRange(-30_000_000, 30_000_000)
            s.setDecimals(2)
        self.py.setRange(-2048, 4096)
        for r, (text, w) in enumerate([("Dimension", self.dim), ("X", self.px), ("Y", self.py), ("Z", self.pz)]):
            pg.addWidget(label(text, "Muted"), r, 0)
            pg.addWidget(w, r, 1)
        pos.add(pg)
        pos.add(button("Move to world spawn", slot=self._to_spawn))
        row.addWidget(pos, 1)
        dl.addLayout(row)

        inv = Section("Inventory")
        self.inv_tabs = QTabWidget()
        main = QWidget()
        ml = QHBoxLayout(main)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.setSpacing(12)
        eq = QGridLayout()
        eq.setSpacing(6)
        self.slots: dict[tuple, SlotButton] = {}
        for r, (name, _num, cap) in enumerate(EQUIPMENT_SLOTS):
            b = SlotButton("equip", name, cap)
            b.clicked.connect(lambda _c=False, b=b: self._edit_slot(b))
            self.slots[("equip", name)] = b
            eq.addWidget(b, r, 0)
        ml.addLayout(eq)
        grid = QGridLayout()
        grid.setSpacing(6)
        for i in range(27):
            b = SlotButton("inv", 9 + i)
            b.clicked.connect(lambda _c=False, b=b: self._edit_slot(b))
            self.slots[("inv", 9 + i)] = b
            grid.addWidget(b, i // 9, i % 9)
        spacer = QWidget()
        spacer.setFixedHeight(10)
        grid.addWidget(spacer, 3, 0)
        for i in range(9):
            b = SlotButton("inv", i)
            b.clicked.connect(lambda _c=False, b=b: self._edit_slot(b))
            self.slots[("inv", i)] = b
            grid.addWidget(b, 4, i)
        ml.addLayout(grid)
        ml.addStretch(1)
        self.inv_tabs.addTab(main, "Inventory")
        ender = QWidget()
        el = QGridLayout(ender)
        el.setContentsMargins(10, 10, 10, 10)
        el.setSpacing(6)
        for i in range(27):
            b = SlotButton("ender", i)
            b.clicked.connect(lambda _c=False, b=b: self._edit_slot(b))
            self.slots[("ender", i)] = b
            el.addWidget(b, i // 9, i % 9)
        el.setColumnStretch(9, 1)
        self.inv_tabs.addTab(ender, "Ender chest")
        inv.add(self.inv_tabs)
        inv.add(button("Clear inventory", "trash", kind="ghost", slot=self._clear_inv))
        dl.addWidget(inv)
        dl.addStretch(1)
        sa.setWidget(detail)
        body.addWidget(sa, 1)
        self.detail_area = sa
        self.empty = label("Nobody has joined this world yet, so there are no players to edit.", "Muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.empty, 1)
        self.lay.addLayout(body, 1)

        self.player: PlayerData | None = None
        self.refs = []
        self._dirty = False
        self._loading = False
        for w in (self.mode, self.dim):
            w.currentIndexChanged.connect(self._changed)
        self.dim.editTextChanged.connect(self._changed)
        for w in (self.health, self.saturation, self.xp, self.px, self.py, self.pz):
            w.valueChanged.connect(self._changed)
        for w in (self.food, self.level):
            w.valueChanged.connect(self._changed)
        for w in (self.a_mayfly, self.a_flying, self.a_invuln, self.a_build):
            w.toggled.connect(self._changed)
        self._set_enabled(False)

    # -- loading --------------------------------------------------------------------
    def on_world(self, world) -> None:
        self.player = None
        self._dirty = False
        self.list.clear()
        self.refs = world.players() if world else []
        for ref in self.refs:
            sub = ref.uuid if ref.uuid else "stored in level.dat"
            it = QListWidgetItem(icons.icon("user", theme.current().accent if ref.is_host else theme.current().muted),
                                 f"{ref.display_name}\n{sub[:23]}")
            it.setToolTip(f"{ref.uuid}\n{ref.path or 'level.dat'}")
            self.list.addItem(it)
        self.dim.blockSignals(True)
        self.dim.clear()
        if world:
            for d in world.dimensions:
                self.dim.addItem(d.id)
        self.dim.blockSignals(False)
        for w in (self.list, self.detail_area):
            w.setVisible(bool(self.refs))
        self.empty.setVisible(not self.refs)
        if self.refs:
            self.list.setCurrentRow(0)
        else:
            self._set_enabled(False)

    def on_modified(self, what: str) -> None:
        if what in ("all", "players"):
            self.on_world(self.world)

    def _set_enabled(self, on: bool) -> None:
        for w in (self.b_nbt, self.b_revert, self.b_save):
            w.setEnabled(on)
        self.b_save.setEnabled(on and self._dirty)
        self.b_revert.setEnabled(on and self._dirty)

    def _select(self, row: int) -> None:
        if self._dirty and self.player is not None:
            if confirm(self, "Unsaved changes", f"Save changes to {self.player.ref.display_name} first?", "Save"):
                self.save()
        self._dirty = False
        if row < 0 or row >= len(self.refs) or self.world is None:
            self.player = None
            self._set_enabled(False)
            return
        try:
            self.player = PlayerData(self.world, self.refs[row])
        except Exception as exc:
            self.player = None
            error(self, "Could not read player", str(exc))
            return
        self._fill()

    def _fill(self) -> None:
        p = self.player
        self._loading = True
        ref = p.ref
        self.who.setText(f"{ref.display_name}" + ("  —  world host" if ref.is_host else ""))
        self.mode.setCurrentIndex(max(0, min(3, p.game_mode)))
        self.health.setValue(p.get_float("Health", 20))
        self.food.setValue(p.get_int("foodLevel", 20))
        self.saturation.setValue(p.get_float("foodSaturationLevel", 5))
        self.level.setValue(p.get_int("XpLevel", 0))
        self.xp.setValue(min(0.9999, p.get_float("XpP", 0)))
        ab = p.abilities()
        self.a_mayfly.setChecked(bool(ab.get("mayfly", 0)))
        self.a_flying.setChecked(bool(ab.get("flying", 0)))
        self.a_invuln.setChecked(bool(ab.get("invulnerable", 0)))
        self.a_build.setChecked(bool(ab.get("instabuild", 0)))
        if self.dim.findText(p.dimension) < 0:
            self.dim.addItem(p.dimension)
        self.dim.setCurrentText(p.dimension)
        x, y, z = p.position
        self.px.setValue(x)
        self.py.setValue(y)
        self.pz.setValue(z)
        self._refresh_slots()
        self._loading = False
        self._dirty = False
        self.banner.hide()
        if self.world.is_locked():
            self.banner.set_text("This world is open in Minecraft. Player files are overwritten by the game when "
                                 "it saves, so leave the world before saving changes here.")
            self.banner.show()
        self._set_enabled(True)

    def _refresh_slots(self) -> None:
        p = self.player
        for (container, slot), b in self.slots.items():
            b.show_item(p.get_slot(container, slot) if p else None)

    # -- editing ----------------------------------------------------------------------
    def _changed(self, *_a) -> None:
        if self._loading or self.player is None:
            return
        self._dirty = True
        self._set_enabled(True)

    def _apply_form(self) -> None:
        p = self.player
        if p.game_mode != self.mode.currentIndex():
            p.game_mode = self.mode.currentIndex()
        else:
            ab = p.abilities()
            for key, cb in (("mayfly", self.a_mayfly), ("flying", self.a_flying), ("invulnerable", self.a_invuln),
                            ("instabuild", self.a_build)):
                ab[key] = nbt.Byte(1 if cb.isChecked() else 0)
        p.set_float("Health", self.health.value())
        p.set_int("foodLevel", self.food.value())
        p.set_float("foodSaturationLevel", self.saturation.value())
        p.set_int("XpLevel", self.level.value())
        p.set_float("XpP", self.xp.value())
        if self.dim.currentText().strip() and self.dim.currentText().strip() != p.dimension:
            p.dimension = self.dim.currentText().strip()
        newpos = (self.px.value(), self.py.value(), self.pz.value())
        if any(abs(a - b) > 1e-6 for a, b in zip(newpos, p.position)):
            p.position = newpos

    def _edit_slot(self, b: SlotButton) -> None:
        if self.player is None:
            return
        cur = self.player.get_slot(b.container, b.slot)
        legacy = "count" not in (cur or {}) and "Count" in (cur or {}) or self.player.data_version < 3837
        dlg = ItemDialog(self, cur, render.color_table().items or [], legacy)
        if not dlg.exec():
            return
        if dlg.remove:
            self.player.set_slot(b.container, b.slot, None)
        else:
            item = dlg.build()
            if item is None:
                return
            self.player.set_slot(b.container, b.slot, item)
        b.show_item(self.player.get_slot(b.container, b.slot))
        self._dirty = True
        self._set_enabled(True)

    def _heal(self) -> None:
        self.health.setValue(20)
        self.food.setValue(20)
        self.saturation.setValue(5)

    def _to_spawn(self) -> None:
        sp = self.world.spawn() if self.world else None
        if not sp:
            error(self, "No spawn", "This world has no spawn point recorded.")
            return
        self.dim.setCurrentText(sp[0])
        self.px.setValue(sp[1] + 0.5)
        self.py.setValue(sp[2])
        self.pz.setValue(sp[3] + 0.5)

    def _clear_inv(self) -> None:
        if self.player and confirm(self, "Clear inventory", "Remove every item from the inventory, armour and "
                                   "off-hand? (The ender chest is kept.)", "Clear", danger=True):
            self.player.clear_inventory()
            self._refresh_slots()
            self._dirty = True
            self._set_enabled(True)

    def has_unsaved(self) -> bool:
        return self._dirty and self.player is not None

    def save(self) -> None:
        p = self.player
        if p is None or self.world is None:
            return
        if self.world.is_locked():
            error(self, "World is open in Minecraft", "Leave the world in Minecraft first - the game would "
                  "overwrite these changes when it saves.")
            return
        if p.changed_on_disk() and not confirm(self, "File changed on disk", "The player file changed since it "
                                               "was loaded here. Overwrite it?", "Overwrite", danger=True):
            return
        try:
            self._apply_form()
        except Exception as exc:
            error(self, "Could not save player", str(exc))
            return

        def write():
            p.save(None)

        def done(_r, _zip):
            self._dirty = False
            self._set_enabled(True)
            self.state.status.emit(f"Saved {p.ref.display_name}")

        self.state.change(self, f"Save player {p.ref.display_name}", main=write, on_done=done)

    def _revert(self) -> None:
        self._dirty = False
        self._select(self.list.currentRow())

    def _open_nbt(self) -> None:
        if self.player is None:
            return
        self.state.navigate.emit("nbt")
        self.window().pages["nbt"].open_path(self.player.path)
