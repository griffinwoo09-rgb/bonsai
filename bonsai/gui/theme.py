"""Quiet botanical look: green-black surfaces, a moss accent, clay for anything destructive."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str          # window, rail, status bar
    panel: str       # pages, lists
    field: str       # inputs, buttons
    hover: str
    border: str
    control: str     # outline of inputs and checkboxes, scrollbar handles
    text: str
    muted: str
    faint: str
    accent: str
    accent_hover: str
    accent_text: str
    selection: str
    danger: str
    danger_hover: str
    danger_bg: str
    danger_text: str  # text on a solid danger button
    warning: str
    enchanted: str
    map_bg: str
    map_empty: str     # region not read yet
    map_unfinished: str
    map_select: str    # must stand out from grass, so not the accent
    map_delete: str
    map_unreadable: str


DARK = Theme(
    name="dark", bg="#111613", panel="#18201b", field="#212b25", hover="#29352d", border="#2b372f",
    control="#516457", text="#e3e8df", muted="#a3b0a3", faint="#87958a",
    accent="#7fc08a", accent_hover="#94d09e", accent_text="#0f1a12", selection="#2c4733",
    danger="#d98a5f", danger_hover="#e79c73", danger_bg="#3a251b", danger_text="#1f0f07",
    warning="#e0b95c", enchanted="#b9a2ff",
    map_bg="#0d110f", map_empty="#212b25", map_unfinished="#3c4a41", map_select="#fff0b8",
    map_delete="#e2574c", map_unreadable="#e63cc8",
)

_current = DARK


def current() -> Theme:
    return _current


def ui_font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Arial"):
        if f in fams:
            return f
    return QApplication.font().family()


def display_font_family() -> str:
    fam = "Segoe UI Variable Display"
    return fam if fam in QFontDatabase.families() else ui_font_family()


def mono_font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Cascadia Mono", "Consolas", "JetBrains Mono", "Menlo", "DejaVu Sans Mono"):
        if f in fams:
            return f
    return "monospace"


def mono_font(size: float = 9.0) -> QFont:
    f = QFont(mono_font_family())
    f.setPointSizeF(size)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


_GLYPHS = {
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="{c}" stroke-width="2.6" stroke-linecap="round" '
             'stroke-linejoin="round"/>',
    "dot": '<circle cx="12" cy="12" r="4.5" fill="{c}"/>',
    "down": '<path d="M7 10l5 5 5-5" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round"/>',
    "up": '<path d="M7 14l5-5 5 5" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" '
          'stroke-linejoin="round"/>',
    "close": '<path d="M8 8l8 8M16 8l-8 8" fill="none" stroke="{c}" stroke-width="1.8" stroke-linecap="round"/>',
    "right": '<path d="M10 7l5 5-5 5" fill="none" stroke="{c}" stroke-width="2" stroke-linecap="round" '
             'stroke-linejoin="round"/>',
}


def _glyph_files(t: Theme) -> dict[str, str]:
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    folder = os.path.join(tempfile.gettempdir(), "bonsai-ui-3")
    os.makedirs(folder, exist_ok=True)
    colors = {"check": t.accent_text, "dot": t.accent_text, "down": t.muted, "up": t.muted, "close": t.muted,
              "right": t.faint}
    out = {}
    for name, body in _GLYPHS.items():
        path = os.path.join(folder, f"{name}.png")
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body.replace("{c}", colors[name])}</svg>'
        img = QImage(48, 48, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, 48, 48))
        p.end()
        img.save(path)
        out[name] = path.replace("\\", "/")
    return out


def stylesheet(t: Theme) -> str:
    try:
        g = _glyph_files(t)
    except Exception:
        g = {}
    mono, display = mono_font_family(), display_font_family()
    css = f"""
* {{ outline: none; }}
QWidget {{ color: {t.text}; font-size: 10pt; }}
QMainWindow, QDialog, QMessageBox {{ background: {t.bg}; }}
QWidget#Panel, QWidget#Page {{ background: {t.panel}; }}
QWidget#Rail {{ background: {t.bg}; border-right: 1px solid {t.border}; }}
QToolTip {{ background: {t.field}; color: {t.text}; border: 1px solid {t.control}; padding: 5px 8px; }}

QMenuBar {{ background: {t.bg}; padding: 2px 6px; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {t.hover}; }}
QMenu {{ background: {t.field}; border: 1px solid {t.control}; padding: 5px; }}
QMenu::item {{ padding: 6px 26px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.selection}; }}
QMenu::item:disabled {{ color: {t.faint}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 5px 6px; }}

QLabel {{ background: transparent; }}
QLabel#SectionTitle {{ font-size: 11pt; font-weight: 600; }}
QLabel#Muted {{ color: {t.muted}; }}
QLabel#Faint {{ color: {t.faint}; font-size: 9pt; }}
QLabel#Value {{ font-family: "{mono}"; }}
QLabel#Big {{ font-family: "{display}"; font-size: 15pt; font-weight: 600; }}
QLabel#PageTitle {{ font-family: "{display}"; font-size: 18pt; font-weight: 600; }}
QLabel#Figure {{ font-family: "{display}"; font-size: 24pt; font-weight: 600; color: {t.accent}; }}
QLabel#RailWorld {{ font-size: 11pt; font-weight: 600; }}
QFrame#Line {{ background: {t.border}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#Note {{ background: {t.field}; border: 1px solid {t.border}; border-radius: 6px; }}
QFrame#Note[kind="warning"] {{ border-color: {t.warning}; }}
QFrame#Note[kind="danger"] {{ border-color: {t.danger}; }}

QPushButton {{ background: {t.field}; border: 1px solid {t.border}; border-radius: 6px; padding: 5px 14px;
    min-height: 20px; }}
QPushButton:hover {{ background: {t.hover}; border-color: {t.control}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:focus {{ border-color: {t.accent}; }}
QPushButton:disabled {{ color: {t.faint}; background: transparent; border-color: {t.border}; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
QPushButton[kind="primary"] {{ background: {t.accent}; border-color: {t.accent}; color: {t.accent_text};
    font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {t.accent_hover}; }}
QPushButton[kind="primary"]:focus {{ border-color: {t.text}; }}
QPushButton[kind="danger"] {{ color: {t.danger}; background: {t.danger_bg}; border-color: {t.danger_bg}; }}
QPushButton[kind="danger"]:hover {{ border-color: {t.danger}; }}
QPushButton[kind="danger"]:focus {{ border-color: {t.danger_hover}; }}
QPushButton[kind="danger-solid"] {{ background: {t.danger}; border-color: {t.danger}; color: {t.danger_text};
    font-weight: 600; }}
QPushButton[kind="danger-solid"]:hover {{ background: {t.danger_hover}; }}
QPushButton[kind="danger-solid"]:focus {{ border-color: {t.text}; }}
QPushButton[kind="primary"]:disabled, QPushButton[kind="danger"]:disabled,
QPushButton[kind="danger-solid"]:disabled {{ background: transparent; border-color: {t.border}; color: {t.faint}; }}
QPushButton[kind="flat"], QPushButton[kind="ghost"] {{ background: transparent; border-color: transparent; }}
QPushButton[kind="flat"]:hover, QPushButton[kind="ghost"]:hover {{ background: {t.hover}; }}
QPushButton[kind="flat"]:focus, QPushButton[kind="ghost"]:focus {{ border-color: {t.accent}; }}
QPushButton[kind="nav"] {{ background: transparent; border: 1px solid transparent; text-align: left;
    padding: 6px 10px; color: {t.muted}; }}
QPushButton[kind="nav"]:hover {{ background: {t.panel}; color: {t.text}; }}
QPushButton[kind="nav"]:focus {{ border-color: {t.accent}; }}
QPushButton[kind="nav"]:checked {{ background: {t.selection}; color: {t.text}; font-weight: 600; }}
QPushButton[kind="nav"]:disabled {{ color: {t.control}; }}
QPushButton[kind="segment"] {{ background: transparent; border: 1px solid transparent; color: {t.muted}; }}
QPushButton[kind="segment"]:hover {{ color: {t.text}; background: {t.field}; }}
QPushButton[kind="segment"]:focus {{ border-color: {t.accent}; }}
QPushButton[kind="segment"]:checked {{ background: {t.selection}; color: {t.text}; font-weight: 600; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 5px; }}
QToolButton:hover {{ background: {t.hover}; }}
QToolButton:focus {{ border-color: {t.accent}; }}
QToolButton:checked {{ background: {t.selection}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {t.field};
    border: 1px solid {t.control}; border-radius: 6px; padding: 3px 7px; min-height: 22px;
    selection-background-color: {t.selection}; selection-color: {t.text}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {t.accent}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {t.faint};
    border-color: {t.border}; }}
QComboBox QLineEdit, QAbstractSpinBox QLineEdit {{ border: none; padding: 0; min-height: 0; background: transparent; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {t.field}; border: 1px solid {t.control};
    selection-background-color: {t.selection}; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 16px; border: none; background: transparent; }}

QCheckBox, QRadioButton {{ spacing: 8px; min-height: 22px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator, QTreeView::indicator, QTableView::indicator,
QListView::indicator {{ width: 15px; height: 15px; border: 1px solid {t.faint}; background: {t.field}; }}
QCheckBox::indicator, QTreeView::indicator, QTableView::indicator, QListView::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked, QListView::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {t.accent}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {t.text}; }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {t.border}; background: transparent; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t.faint}; }}

QTreeView, QListView, QTableView, QTreeWidget, QListWidget, QTableWidget {{ background: {t.panel};
    border: 1px solid {t.border}; border-radius: 6px; selection-background-color: {t.selection};
    selection-color: {t.text}; alternate-background-color: {t.field}; gridline-color: {t.border}; }}
QTreeView:focus, QListView:focus, QTableView:focus {{ border-color: {t.control}; }}
QTreeView::item, QListView::item {{ padding: 4px 3px; }}
QTableView::item {{ padding: 0 6px; }}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover {{ background: {t.hover}; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: {t.selection}; }}
QHeaderView {{ background: {t.panel}; }}
QHeaderView::section {{ background: {t.panel}; color: {t.muted}; border: none;
    border-bottom: 1px solid {t.border}; padding: 6px 8px; }}
QTableCornerButton::section {{ background: {t.panel}; border: none; }}

QTabWidget::pane {{ border: none; background: {t.panel}; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {t.muted}; padding: 7px 14px; border: none;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {t.text}; }}
QTabBar::tab:selected {{ color: {t.text}; border-bottom-color: {t.accent}; }}
QTabBar::tab:disabled {{ color: {t.faint}; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t.control}; min-height: 28px; margin: 3px; border-radius: 3px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {t.faint}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {t.control}; min-width: 28px; margin: 3px; border-radius: 3px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QProgressBar {{ background: {t.field}; border: none; border-radius: 3px; height: 6px; text-align: center;
    color: transparent; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}
QStatusBar {{ background: {t.bg}; border-top: 1px solid {t.border}; color: {t.muted}; }}
QStatusBar QPushButton {{ padding: 1px 10px; min-height: 18px; }}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {t.border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 6px; margin-top: 12px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; color: {t.muted}; }}
"""
    if g:
        css += f"""
QCheckBox::indicator:checked, QTreeView::indicator:checked, QTableView::indicator:checked,
QListView::indicator:checked {{ image: url({g['check']}); }}
QRadioButton::indicator:checked {{ image: url({g['dot']}); }}
QComboBox::down-arrow {{ image: url({g['down']}); width: 10px; height: 10px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({g['up']}); width: 8px; height: 8px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({g['down']}); width: 8px; height: 8px; }}
QTabBar::close-button {{ image: url({g['close']}); width: 12px; height: 12px; }}
QTabBar::close-button:hover {{ background: {t.hover}; }}
QTreeView::branch:has-children:closed {{ image: url({g['right']}); }}
QTreeView::branch:has-children:open {{ image: url({g['down']}); }}
"""
    return css


def apply(app: QApplication, theme: Theme = DARK) -> None:
    global _current
    _current = theme
    app.setStyle("Fusion")
    pal = QPalette()
    c = QColor
    for role, col in ((QPalette.ColorRole.Window, theme.bg), (QPalette.ColorRole.WindowText, theme.text),
                      (QPalette.ColorRole.Base, theme.panel), (QPalette.ColorRole.AlternateBase, theme.field),
                      (QPalette.ColorRole.Text, theme.text), (QPalette.ColorRole.Button, theme.field),
                      (QPalette.ColorRole.ButtonText, theme.text), (QPalette.ColorRole.Highlight, theme.selection),
                      (QPalette.ColorRole.HighlightedText, theme.text), (QPalette.ColorRole.ToolTipBase, theme.field),
                      (QPalette.ColorRole.ToolTipText, theme.text), (QPalette.ColorRole.PlaceholderText, theme.faint),
                      (QPalette.ColorRole.Link, theme.accent), (QPalette.ColorRole.Mid, theme.border),
                      (QPalette.ColorRole.Dark, theme.bg), (QPalette.ColorRole.Light, theme.hover)):
        pal.setColor(role, c(col))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, c(theme.faint))
    app.setPalette(pal)
    f = QFont(ui_font_family())
    f.setPointSizeF(10)
    app.setFont(f)
    app.setStyleSheet(stylesheet(theme))
