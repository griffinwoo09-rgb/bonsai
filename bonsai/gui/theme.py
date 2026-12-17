"""Dark, flat, compact look (one neutral accent, 1px borders, small type)."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str          # window / gutters
    panel: str       # panels, lists
    field: str       # inputs, buttons
    hover: str
    border: str
    text: str
    muted: str
    faint: str
    accent: str
    accent_text: str
    selection: str
    danger: str
    warning: str
    map_bg: str
    # names kept for code that predates the redesign
    surface: str = ""
    surface2: str = ""
    surface3: str = ""
    info: str = ""


DARK = Theme(
    name="dark", bg="#151619", panel="#1c1d21", field="#25272c", hover="#2d3036", border="#33363c",
    text="#d3d5d9", muted="#8a8e96", faint="#5c6068", accent="#4f8bd6", accent_text="#ffffff",
    selection="#2b4a73", danger="#cf5c58", warning="#c9a24b", map_bg="#101113",
    surface="#1c1d21", surface2="#25272c", surface3="#3a3d44", info="#4f8bd6",
)

_current = DARK


def current() -> Theme:
    return _current


def ui_font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Arial"):
        if f in fams:
            return f
    return QApplication.font().family()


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

    folder = os.path.join(tempfile.gettempdir(), "bonsai-ui-2")
    os.makedirs(folder, exist_ok=True)
    colors = {"check": "#ffffff", "dot": "#ffffff", "down": t.muted, "up": t.muted, "close": t.muted,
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
    mono = mono_font_family()
    css = f"""
* {{ outline: none; }}
QWidget {{ color: {t.text}; font-size: 9pt; }}
QMainWindow, QDialog {{ background: {t.bg}; }}
QWidget#Panel, QWidget#Page {{ background: {t.panel}; }}
QToolTip {{ background: {t.field}; color: {t.text}; border: 1px solid {t.border}; padding: 4px 6px; }}

QMenuBar {{ background: {t.bg}; border-bottom: 1px solid {t.border}; padding: 1px 4px; }}
QMenuBar::item {{ padding: 4px 9px; background: transparent; }}
QMenuBar::item:selected {{ background: {t.hover}; }}
QMenu {{ background: {t.panel}; border: 1px solid {t.border}; padding: 3px 0; }}
QMenu::item {{ padding: 5px 24px 5px 14px; }}
QMenu::item:selected {{ background: {t.selection}; }}
QMenu::item:disabled {{ color: {t.faint}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 3px 0; }}

QLabel#SectionTitle {{ color: {t.muted}; font-size: 8pt; font-weight: 700; letter-spacing: 0.6px; }}
QToolButton#SectionToggle {{ color: {t.muted}; font-size: 8pt; font-weight: 700; letter-spacing: 0.6px;
    border: none; padding: 5px 4px; text-align: left; background: transparent; }}
QToolButton#SectionToggle:hover {{ color: {t.text}; }}
QLabel#Muted {{ color: {t.muted}; }}
QLabel#Faint {{ color: {t.faint}; }}
QLabel#Value {{ font-family: "{mono}"; }}
QLabel#Big {{ font-size: 13pt; font-weight: 600; }}
QFrame#Line {{ background: {t.border}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#VLine {{ background: {t.border}; max-width: 1px; min-width: 1px; border: none; }}
QFrame#Note {{ background: {t.field}; border: none; border-left: 2px solid {t.warning}; }}
QFrame#Note[kind="danger"] {{ border-left-color: {t.danger}; }}
QFrame#Note[kind="info"] {{ border-left-color: {t.accent}; }}

QPushButton {{ background: {t.field}; border: 1px solid {t.border}; border-radius: 2px; padding: 4px 12px;
    min-height: 16px; }}
QPushButton:hover {{ background: {t.hover}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:disabled {{ color: {t.faint}; border-color: {t.panel}; }}
QPushButton[kind="primary"] {{ background: {t.accent}; border-color: {t.accent}; color: {t.accent_text}; }}
QPushButton[kind="primary"]:hover {{ background: #5d97df; }}
QPushButton[kind="primary"]:disabled {{ background: {t.field}; border-color: {t.border}; color: {t.faint}; }}
QPushButton[kind="danger"] {{ color: #f0a5a2; border-color: #5a3534; }}
QPushButton[kind="danger"]:hover {{ background: #3b2423; }}
QPushButton[kind="danger"]:disabled {{ color: {t.faint}; border-color: {t.panel}; background: {t.field}; }}
QPushButton[kind="flat"] {{ background: transparent; border-color: transparent; }}
QPushButton[kind="flat"]:hover {{ background: {t.hover}; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 2px; padding: 3px; }}
QToolButton:hover {{ background: {t.hover}; }}
QToolButton:checked {{ background: {t.selection}; border-color: {t.selection}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {t.field};
    border: 1px solid {t.border}; border-radius: 2px; padding: 2px 5px; min-height: 18px;
    selection-background-color: {t.selection}; selection-color: {t.text}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {t.accent}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{ color: {t.faint}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {t.panel}; border: 1px solid {t.border};
    selection-background-color: {t.selection}; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 14px; border: none; background: transparent; }}

QCheckBox, QRadioButton {{ spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator, QTreeView::indicator, QTableView::indicator,
QListView::indicator {{ width: 13px; height: 13px; border: 1px solid {t.faint}; background: {t.field}; }}
QCheckBox::indicator, QTreeView::indicator, QTableView::indicator, QListView::indicator {{ border-radius: 2px; }}
QRadioButton::indicator {{ border-radius: 7px; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked, QTreeView::indicator:checked,
QTableView::indicator:checked, QListView::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {t.accent}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t.faint}; }}

QTreeView, QListView, QTableView, QTreeWidget, QListWidget, QTableWidget {{ background: {t.panel};
    border: 1px solid {t.border}; selection-background-color: {t.selection}; selection-color: {t.text};
    alternate-background-color: #202125; gridline-color: {t.border}; }}
QTreeView::item, QListView::item {{ padding: 2px 2px; }}
QTreeView::item:hover, QListView::item:hover, QTableView::item:hover {{ background: {t.hover}; }}
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {{ background: {t.selection}; }}
QHeaderView {{ background: {t.panel}; }}
QHeaderView::section {{ background: {t.panel}; color: {t.muted}; border: none; border-right: 1px solid {t.border};
    border-bottom: 1px solid {t.border}; padding: 3px 6px; }}
QTableCornerButton::section {{ background: {t.panel}; border: none; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {t.border}; background: {t.panel}; }}
QTabBar {{ background: {t.bg}; }}
QTabBar::tab {{ background: {t.bg}; color: {t.muted}; padding: 6px 14px; border: none;
    border-right: 1px solid {t.border}; border-top: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {t.text}; }}
QTabBar::tab:selected {{ background: {t.panel}; color: {t.text}; border-top: 2px solid {t.accent}; }}
QTabBar::tab:disabled {{ color: {t.faint}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #3b3e45; min-height: 24px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: #4a4e56; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #3b3e45; min-width: 24px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

QProgressBar {{ background: {t.field}; border: none; height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {t.accent}; }}
QStatusBar {{ background: {t.bg}; border-top: 1px solid {t.border}; color: {t.muted}; }}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {t.border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QGroupBox {{ border: 1px solid {t.border}; margin-top: 10px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 6px; padding: 0 3px; color: {t.muted}; }}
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
                      (QPalette.ColorRole.Base, theme.panel), (QPalette.ColorRole.AlternateBase, "#202125"),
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
    f.setPointSizeF(9)
    app.setFont(f)
    app.setStyleSheet(stylesheet(theme))
