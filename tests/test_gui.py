"""The main flows through the real window, without showing it."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from bonsai.gui.pages import health_page, map_page
from test_features import OW, entities, make_world, raw, terrain


@pytest.fixture
def win(tmp_path, monkeypatch):
    from bonsai.core import launchers
    from bonsai.gui import theme, util
    from bonsai.gui.main_window import MainWindow
    from bonsai.gui.state import AppState
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    monkeypatch.setattr(launchers, "find_installations", lambda _c=None: [])
    monkeypatch.setattr(util, "worker_count", lambda: 1)

    def no_error(_parent, title, text, detail=""):
        raise AssertionError(f"{title}: {text} {detail}")
    for mod in (map_page, health_page):
        monkeypatch.setattr(mod, "error", no_error)
        monkeypatch.setattr(mod, "confirm", lambda *a, **k: True)
    state = AppState()
    state.settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    state.backup_root = str(tmp_path / "backups")
    state.check_updates = False
    w = MainWindow(state)
    yield w
    util.shutdown_pool()


def wait(cond, seconds=30):
    end = time.time() + seconds
    while not cond() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert cond()


def test_preview_whole_dimension_needs_no_selection(win, tmp_path):
    w = make_world(tmp_path, "w", region={(3, 3): {0: terrain(96, 96)}})
    win.state.open_world(w.path)
    page = win.pages["map"]
    page.analyze()
    wait(lambda: page.plan is not None)
    assert page.plan.delete_count() == 1


def test_copy_open_other_world_paste(win, tmp_path):
    a = make_world(tmp_path, "a", region={(0, 0): {0: terrain(0, 0, "minecraft:gold_block")}})
    b = make_world(tmp_path, "b", region={(0, 0): {0: terrain(0, 0)}})
    page = win.pages["map"]
    win.state.open_world(a.path)
    page.canvas.set_selection({(0, 0)})
    page.copy_chunks()
    assert not page.b_paste.isEnabled()          # not into the world they came from
    win.state.open_world(b.path)
    assert page.b_paste.isEnabled()
    page.paste_chunks()
    wait(lambda: win.state.writer is None)
    assert raw(b, "region", (0, 0), 0) == raw(a, "region", (0, 0), 0)
    assert win.state.last_backup and os.path.exists(win.state.last_backup)


def test_health_fix_button(win, tmp_path):
    w = make_world(tmp_path, "w", region={(0, 0): {0: terrain(0, 0)}}, entities={(0, 0): {5: entities(5, 0)}})
    win.state.open_world(w.path)
    page = win.pages["health"]
    page.scan()
    wait(lambda: page.results.count() == 1)
    finding = page.results.itemAt(0).widget()
    [b for b in finding.findChildren(type(page.b_scan)) if b.text() == "Remove leftovers"][0].click()
    wait(lambda: page.summary.text().startswith("No problems"))
    assert (0, 0) not in w.dimension(OW).region_files("entities")


def test_export_writes_picture(win, tmp_path, monkeypatch):
    w = make_world(tmp_path, "w", region={(0, 0): {0: terrain(0, 0)}})
    out = tmp_path / "map.png"
    monkeypatch.setattr(map_page.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    win.state.open_world(w.path)
    win.pages["map"].export_image()
    wait(out.exists)
    assert QImage(str(out)).width() == 16


def test_one_click_selects_more_the_farther_you_zoom_out(win, tmp_path):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QWheelEvent
    w = make_world(tmp_path, "w", region={(0, 0): {0: terrain(0, 0)}})
    win.state.open_world(w.path)
    canvas = win.pages["map"].canvas
    canvas.resize(800, 600)
    pos, no = QPointF(400, 300), Qt.KeyboardModifier.NoModifier
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton

    def click():
        canvas.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, pos, pos, left, left, no))
        canvas.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, pos, pos, left, none, no))
    canvas.center_on(8, 8, 4.0)
    sizes = []
    for _ in range(30):                               # scroll from close up to as far out as the map goes
        click()
        side = canvas.cell_chunks()
        assert len(canvas.selection) == side * side
        assert f"{side} × {side}" in win.pages["map"].coords.text() or not sizes or side == 1
        sizes.append(side)
        click()                                       # the same square again deselects it
        assert not canvas.selection
        canvas.wheelEvent(QWheelEvent(pos, pos, QPoint(), QPoint(0, -120), none, no, Qt.ScrollPhase.NoScrollPhase,
                                      False))
    assert sizes == sorted(sizes) and sorted(set(sizes)) == [1, 2, 4, 8, 16, 32, 64]
