from pathlib import Path
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog
import pytest

from stainedglass.app import Window
from stainedglass.catalogue import Catalogue
from stainedglass.examples import import_examples
from stainedglass.geometry import parse_svg, meta

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def wait_for(application, predicate):
    deadline = time.monotonic() + 6
    while not predicate() and time.monotonic() < deadline:
        application.processEvents()
        QTest.qWait(25)
    assert predicate()


def test_real_offscreen_window_material_restart_and_feedback(application, tmp_path, monkeypatch):
    workspace = tmp_path / "workspace café"
    window = Window(workspace)
    window.show()
    application.processEvents()
    assert window.report is None and window.assets.count() == 0
    assert window.width() == 420 and not window.grab().isNull()
    _, pair = import_examples(window.store, FIXTURES)
    window.refresh_assets()
    window.open_checkpoint(pair)
    wait_for(application, lambda: window.report is not None)
    window.tabs.setCurrentIndex(1)
    item = window.pieces.item(5)
    QTest.mouseClick(window.pieces.viewport(), Qt.MouseButton.LeftButton,
                     pos=window.pieces.visualItemRect(item).center())
    assert window.pieces.selectedItems()
    row = next(r for r in window.report.rows if r.piece.xml_id == "pair-2-right")
    window.select_targets({row.target})
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kw: (next(
        option for option in args[3] if option.startswith("Lagoon A")), True))
    monkeypatch.setattr(window, "confirm", lambda *args: True)
    original = window.adapter.path
    window.choose_material()
    wait_for(application, lambda: window.report is not None)
    assert window.adapter.path != original
    assert window.report.counts["components"] == 2
    assert Path(original).is_file()
    window.resize(740, 720)
    application.processEvents()
    assert not window.grab().isNull()
    # The feedback context is taken before the modal dialog runs.
    captured = window.adapter.generation

    def comment(*args):
        window.adapter.generation += 10
        return "local test comment", True

    monkeypatch.setattr(QInputDialog, "getMultiLineText", comment)
    window.feedback()
    import json

    context = json.loads(window.store.one("SELECT context FROM feedback")[0])
    assert context["generation"] == captured
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kw: (
        "1.4" if "Version" in args[2] else "Pair material review", True))
    window.publish()
    published = window.store.one("SELECT data FROM revision WHERE version='1.4'")[0]
    assert parse_svg(published).get(meta("document")) == window.draft
    window.close()
    reopened = Window(workspace)
    reopened.show()
    wait_for(application, lambda: reopened.report is not None)
    assert reopened.report.counts["components"] == 2
    assert reopened.store.one("SELECT note FROM revision WHERE version='1.4'")[0] == "Pair material review"
    reopened.close()


def test_open_real_fixture_without_catalogue(application, tmp_path, monkeypatch):
    window = Window(tmp_path / "fresh")
    original = (FIXTURES / "single.svg").read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(FIXTURES / "single.svg"), "SVG"))
    window.open_drawing()
    wait_for(application, lambda: window.report is not None)
    assert window.report.counts["leaves"] == 3 and window.report.counts["pending"] == 3
    assert (FIXTURES / "single.svg").read_bytes() == original
    window.adapter.path.write_bytes(b"<svg")
    window.manual_sync()
    assert window.adapter.state == "Conflict"
    with pytest.raises(ValueError, match="Sync"):
        window.verified(require_report=True)
    window.close()


def test_file_watcher_reattaches_after_atomic_editor_save(application, tmp_path):
    from stainedglass.design import blank, stamp
    from stainedglass.editor import write_copy
    from stainedglass.geometry import svg, xml
    from xml.etree import ElementTree as ET

    window = Window(tmp_path / "watch")
    window.add_draft("Watching", xml(blank()))
    wait_for(application, lambda: window.report is not None)
    working = window.adapter.path
    external = working.parent / "complete-editor-save"
    root = blank()
    ET.SubElement(root, svg("rect"), {"id": "NEW", "width": "22", "height": "11"})
    write_copy(external, stamp(xml(root), window.draft))
    os.replace(external, working)
    wait_for(application, lambda: window.report and window.report.counts["leaves"] == 1)
    assert str(working) in window.watch.files()
    assert window.report.counts["area"] == 242
    window.close()
