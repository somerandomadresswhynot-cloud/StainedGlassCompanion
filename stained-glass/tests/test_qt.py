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


def test_stale_bridge_does_not_suppress_a_new_save(application, tmp_path):
    from stainedglass.design import blank, stamp
    from stainedglass.editor import Bridge, write_copy
    from stainedglass.geometry import svg, xml
    from xml.etree import ElementTree as ET

    window = Window(tmp_path / "managed")
    window.add_draft("Watching", xml(blank()))
    session = "test-session"
    path = write_copy(tmp_path / "managed" / "editor.svg", stamp(xml(blank()), window.draft, session))
    window.bridge = Bridge(session, window.draft)
    window.activate(window.draft, path, keep_bridge=True)
    try:
        window.adapter.state = "Stale"
        root = blank()
        ET.SubElement(root, svg("rect"), {"id": "wing", "width": "22", "height": "10"})
        path.write_bytes(stamp(xml(root), window.draft, session))
        window.sync_file()
        assert b'id="wing"' in window.adapter.capture.data
    finally:
        window.close()


def test_verified_changed_file_is_checkpointed_on_close(application, tmp_path):
    from stainedglass.design import blank, stamp
    from stainedglass.geometry import xml

    workspace = tmp_path / "recovery"
    window = Window(workspace)
    draft = window.add_draft("Recovery", xml(blank()))
    changed = stamp(xml(blank(50, 40)), draft)
    window.adapter.path.write_bytes(changed)
    window.sync_file()
    window.close()
    wait_for(application, lambda: window.closed)
    with __import__("contextlib").closing(Catalogue(workspace).db) as db:
        assert db.execute("SELECT data FROM checkpoint WHERE draft=? ORDER BY rowid DESC", (draft,)).fetchone()[0] == changed


def test_listener_bridge_reports_undo_redo_switch_and_reconnect(application, tmp_path):
    from concurrent.futures import Future
    import base64
    import uuid

    from stainedglass.design import stamp
    from stainedglass.editor import Bridge, write_copy
    from stainedglass.geometry import xml
    from stainedglass.helpers.wire import Events, digest
    from test_design import resized

    now = [0.]
    window = Window(tmp_path / "workspace", clock=lambda: now[0])
    _, pair = import_examples(window.store, FIXTURES)
    path = window.store.directory / "managed-pair.svg"
    session = "pair-editor"
    original = stamp(window.store.recover(pair)["data"], pair, session)
    updated = resized(original)
    write_copy(path, original)
    bridge = window.bridge = Bridge(session, pair, clock=lambda: now[0])
    requests = []

    def dispatch(request):
        requests.append(request)
        job = Future()
        job.set_result(None)
        return job

    window.editor_dispatch = dispatch
    window.activate(pair, path, keep_bridge=True)
    sequences = {}

    def send(operation, payload, stream="listener", request=None, data=original):
        sequence = sequences.get(stream, 0) + 1
        sequences[stream] = sequence
        assert bridge.accept(dict(
            version=1, session=session, document=pair, token=bridge.token, op=operation,
            request=request or str(uuid.uuid4()), stream=stream, sequence=sequence,
            base=digest(data), payload=payload,
        ))["ok"]

    def snapshot(data, source, request=None, stream="listener"):
        send("snapshot", dict(svg=base64.b64encode(data).decode(), selection=["pair-1-left"],
                              source=source), stream, request, data)

    def advance(amount=.31):
        now[0] += amount
        window.poll()

    def draw_and_check(data, expected_matches, expected_area):
        events.feed(b'<event type="attribute_change" element-id="pair-1-left" attribute-name="transform"/>')
        window.poll()
        assert window.adapter.state == "Refresh pending"
        advance()
        assert window.adapter.state == "Refreshing"
        snapshot(data, "refresh", requests[-1], "refresh-" + str(len(requests)))
        window.poll()
        advance()
        wait_for(application, lambda: window.report_ticket == window.ticket)
        assert window.report.counts["manufacturing"] == expected_matches
        assert window.report.counts["area"] == pytest.approx(expected_area)

    try:
        snapshot(original, "listen")
        window.poll()
        advance()
        wait_for(application, lambda: window.report is not None)
        assert window.report.counts["leaves"] == 6
        events = Events(send)
        ticket = window.ticket
        events.feed(b'<event type="updateSelection"><selObj id="pair-2-right"/></event>')
        window.poll()
        assert window.editor_selection == ("pair-2-right",)
        assert "pair-2-right" in window.pieces.selectedItems()[0].text()
        assert window.ticket == ticket
        draw_and_check(updated, 3, 1800 - 422 + 422*(25/22)**2)
        draw_and_check(original, 4, 1800)
        draw_and_check(updated, 3, 1800 - 422 + 422*(25/22)**2)
        assert window.editor_selection == ("pair-2-right",)

        send("disconnect", None)
        window.poll()
        assert window.adapter.state == "Stale"
        assert window.adapter.capture.data == updated
        assert window.adapter.saved_capture.data == original
        snapshot(updated, "listen", stream="reconnect")
        window.poll()
        assert window.adapter.state == "Live"

        # Capture a result for the old draft, then switch before applying it.
        delayed = Future()
        window.future = delayed
        window.future_ticket, window.future_key = window.ticket, window.adapter.capture.hash
        old_report = window.report
        ticket = window.ticket
        events = Events(lambda op, payload: send(op, payload, "reconnect"))
        events.feed(b'<event type="updateSelection"/>')
        window.poll()
        assert not window.editor_selection and not window.pieces.selectedItems()
        assert window.ticket == ticket
        window.add_draft("second draft", original)
        delayed.set_result(old_report)
        window.poll()
        assert window.report is None and window.draft != pair
        advance()
        wait_for(application, lambda: window.report_ticket == window.ticket)
    finally:
        window.close()
        wait_for(application, lambda: window.closed)


def test_cannot_checkpoint_or_publish_foreign_replacement_then_recover(application, tmp_path, monkeypatch):
    from stainedglass.design import blank, stamp
    from stainedglass.geometry import xml

    now = [0.]
    window = Window(tmp_path / "unknown", clock=lambda: now[0])
    old = window.add_draft("Original", xml(blank()))
    path = window.adapter.path
    previous = window.adapter.capture
    foreign = stamp(xml(blank(88, 70)), "unknown-document")
    path.write_bytes(foreign)
    now[0] = 35.
    window.poll()
    assert window.adapter.state == "Conflict" and window.adapter.capture is previous
    assert not window.checkpoint_jobs
    for action in (window.publish, window.checkpoint):
        with pytest.raises(ValueError, match="document ID"):
            action()
    assert not window.store.rows("SELECT * FROM revision")
    assert len(window.store.rows("SELECT * FROM checkpoint WHERE draft=?", (old,))) == 1
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    window.recover_current()
    assert window.draft != old
    assert window.adapter.state == "On save"
    assert path.read_bytes() == foreign
    assert window.store.recover(window.draft)["kind"] == "Recovery"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(path), "SVG"))
    window.open_drawing()
    assert window.draft not in {old, "unknown-document"}
    assert parse_svg(window.adapter.capture.data).get(meta("document")) == window.draft
    window.close()


def test_register_unfilled_then_assign_and_export_feedback(application, tmp_path, monkeypatch):
    from stainedglass.catalogue import uid
    from stainedglass.geometry import xml

    window = Window(tmp_path / "stroke")
    root = parse_svg(b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect id="wing" width="22" height="10" fill="none" stroke="black" stroke-width="2"/></svg>')
    window.add_draft("Stroke study", xml(root))
    wait_for(application, lambda: window.report is not None)
    assert window.report.counts["leaves"] == 0 and window.report.rows[0].piece.candidate
    window.select_targets({"wing"})
    monkeypatch.setattr(window, "ask", lambda *args: "Stroke Wing" if "name" in args[1] else "ST22")
    monkeypatch.setattr(window, "approve_materials", lambda *_: [])
    monkeypatch.setattr(window, "confirm", lambda *_: True)
    window.save_cut()
    wait_for(application, lambda: window.report is not None)
    element = parse_svg(window.adapter.capture.data)[0]
    assert element.get("fill") == "none" and element.get("stroke-width") == "2"
    row, = window.report.rows
    assert row.cut and row.material is None
    assert window.report.counts["leaves"] == 1
    window.store.db.execute(
        "INSERT INTO material(id,name,kind,rgb,thickness,mirror,rotation) VALUES (?,?,?,?,?,?,?)",
        (uid(), "Lagoon", "Glass", "#47899b", 3, 1, "any"),
    )
    window.queue_report()
    wait_for(application, lambda: window.report_ticket == window.ticket)
    window.select_targets({row.target})
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kwargs: (args[3][0], True))
    window.choose_material()
    wait_for(application, lambda: window.report is not None)
    assert window.report.counts["components"] == 1
    assert parse_svg(window.adapter.capture.data)[0].get("fill") == "#47899b"
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *_: ("private note", True))
    window.feedback()
    export = tmp_path / "timeline.json"
    monkeypatch.setattr(window, "path_dialog", lambda *_: export)
    window.feedback_export()
    assert '"generation"' in export.read_text(encoding="utf-8")
    assert "private note" not in export.read_text(encoding="utf-8")
    window.close()


def test_periodic_checkpoints_manual_dedupe_restart_and_explicit_corrupt_fallback(
    application, tmp_path, monkeypatch,
):
    from stainedglass.design import set_material
    from stainedglass.geometry import INK, xml
    from test_design import resized
    from xml.etree import ElementTree as ET

    now = [0.]
    workspace = tmp_path / "autosaves"
    window = Window(workspace, clock=lambda: now[0])
    _, draft = import_examples(window.store, FIXTURES)
    window.open_checkpoint(draft)
    original = window.adapter.capture.data

    def auto_count():
        return window.store.one("SELECT count(*) FROM checkpoint WHERE draft=? AND kind='Automatic'", (draft,))[0]

    # A viewport-only edit may be freshly parsed but is never new recovery content.
    root = parse_svg(original)
    viewport = ET.SubElement(root, "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}namedview")
    viewport.set(f"{{{INK}}}zoom", "2")
    window.adapter.path.write_bytes(xml(root))
    now[0] = 30.
    window.maybe_checkpoint()
    assert auto_count() == 0

    changed = resized(original)
    window.adapter.path.write_bytes(changed)
    now[0] = 59.9
    window.maybe_checkpoint()
    assert not window.checkpoint_jobs and auto_count() == 0
    now[0] = 60.
    window.maybe_checkpoint()
    wait_for(application, lambda: auto_count() == 1 and not window.checkpoint_jobs)
    assert window.store.recover(draft)["data"] == changed
    now[0] = 90.
    window.maybe_checkpoint()
    assert not window.checkpoint_jobs and auto_count() == 1

    row = next(node for node in parse_svg(changed).iter() if node.get("id") == "pair-2-right")
    color = window.store.one("SELECT * FROM material WHERE code='A'")
    material_changed = set_material(changed, row.get(meta("occ")), color)
    window.adapter.path.write_bytes(material_changed)
    now[0] = 120.
    window.maybe_checkpoint()
    wait_for(application, lambda: auto_count() == 2 and not window.checkpoint_jobs)
    assert window.store.recover(draft)["data"] == material_changed

    window.sync_file()
    now[0] += .6
    wait_for(application, lambda: window.report_ticket == window.ticket)
    monkeypatch.setattr(window, "ask", lambda *_: "Before session close")
    window.checkpoint()
    now[0] += 31
    window.maybe_checkpoint()
    assert not window.checkpoint_jobs and auto_count() == 2

    latest = window.store.recover(draft)
    window.store.db.execute("UPDATE checkpoint SET data=? WHERE id=?", (b"<incomplete", latest["id"]))
    window.close()
    wait_for(application, lambda: window.closed)
    reopened = Window(workspace, clock=lambda: now[0])
    assert "invalid checkpoint" in reopened.recovery_status.text()
    choices = []

    def accept(title, question):
        choices.append((title, question))
        return True

    monkeypatch.setattr(reopened, "confirm", accept)
    reopened.recover_current()
    assert choices[0][0] == "Earlier checkpoint available"
    assert reopened.draft != draft
    assert reopened.store.recover(reopened.draft)["kind"] == "Recovery"
    assert b"width" in reopened.adapter.capture.data
    reopened.close()


def test_pending_live_change_not_marked_protected_and_draft_switch_keeps_id(application, tmp_path):
    from stainedglass.design import blank, stamp
    from stainedglass.editor import Bridge, write_copy
    from stainedglass.geometry import xml

    now = [0.]
    window = Window(tmp_path / "switch", clock=lambda: now[0])
    first = window.add_draft("First", xml(blank()))
    data = stamp(xml(blank(88, 41)), first)
    window.adapter.path.write_bytes(data)
    window.sync_file()
    second = window.add_draft("Second", xml(blank()))
    wait_for(application, lambda: window.store.recover(first)["kind"] == "Automatic")
    assert window.store.recover(first)["data"] == data
    assert window.store.recover(second)["kind"] == "Opened"

    session = "pending-session"
    saved = stamp(xml(blank()), second, session)
    path = write_copy(tmp_path / "pending.svg", saved)
    window.bridge = Bridge(session, second, clock=lambda: now[0])
    window.activate(second, path, keep_bridge=True)
    unsaved = stamp(xml(blank(55, 40)), second, session)
    assert window.sync.snapshot(unsaved, 0, source="listen", request_id="listen")
    window.sync.invalidate(1)
    now[0] += 45.
    window.poll()
    assert "unprotected" in window.recovery_status.text()
    assert window.store.recover(second)["kind"] == "Opened"
    window.close()
    wait_for(application, lambda: window.closed)


def test_restart_offers_recent_unsaved_checkpoint_without_replacing_it(application, tmp_path, monkeypatch):
    from stainedglass.design import blank, stamp
    from stainedglass.geometry import xml

    clock = [0.]
    workspace = tmp_path / "crash"
    window = Window(workspace, clock=lambda: clock[0])
    draft = window.add_draft("Previous run", xml(blank()))
    saved = window.adapter.capture.data
    unsaved = stamp(xml(blank(70, 75)), draft)
    with window.store.transaction():
        checkpoint, written = window.store.checkpoint_if_changed(draft, unsaved)
    assert written
    window.close()
    wait_for(application, lambda: window.closed)
    reopened = Window(workspace, clock=lambda: clock[0])
    assert reopened.adapter.capture.data == saved
    assert "Recover checkpoint" in reopened.recovery_status.text()
    clock[0] += 40.
    reopened.maybe_checkpoint()
    assert not reopened.checkpoint_jobs
    assert reopened.store.recover(draft)["id"] == checkpoint["id"]
    monkeypatch.setattr(reopened, "confirm", lambda *_: True)
    reopened.recover_current()
    assert parse_svg(reopened.adapter.capture.data).get("width") == "70mm"
    assert reopened.draft != draft
    reopened.close()


def test_authenticated_live_identity_mismatch_blocks_writes(application, tmp_path):
    from stainedglass.design import blank, stamp
    from stainedglass.editor import Bridge, write_copy
    from stainedglass.geometry import xml

    window = Window(tmp_path / "workspace")
    draft = window.add_draft("Valid", xml(blank()))
    path = write_copy(tmp_path / "session.svg", stamp(xml(blank()), draft, "test-session"))
    bridge = window.bridge = Bridge("test-session", draft)
    window.activate(draft, path, keep_bridge=True)
    capture = window.adapter.capture
    before = window.adapter.last_verified
    assert not bridge.accept(dict(token=bridge.token, version=1, document="another draft",
                                  session="test-session"))["ok"]
    window.poll_bridge()
    assert window.adapter.state == "Conflict"
    assert window.adapter.capture is capture and window.adapter.last_verified == before
    with pytest.raises(ValueError, match="different document"):
        window.verified()
    window.manual_sync()
    assert window.adapter.state == "On save"
    window.close()


@pytest.mark.parametrize("reply_case", ["timeout", "manual-superseded", "invalid-after-manual"])
def test_expired_editor_reply_preserves_capture_and_saved_recovery(application, tmp_path, reply_case):
    import base64
    from concurrent.futures import Future
    import uuid

    from stainedglass.design import stamp
    from stainedglass.editor import Bridge, write_copy
    from stainedglass.helpers.wire import digest
    from test_design import resized

    manual_before_deadline = reply_case != "timeout"
    now = [0.]
    window = Window(tmp_path / "workspace", clock=lambda: now[0])
    window.tick.stop()
    _, pair = import_examples(window.store, FIXTURES)
    session = "pair-editor"
    original = stamp(window.store.recover(pair)["data"], pair, session)
    changed = resized(original)
    path = write_copy(window.store.directory / "managed-pair.svg", original)
    bridge = window.bridge = Bridge(session, pair, clock=lambda: now[0])
    requests = []

    def dispatch(request):
        requests.append(request)
        job = Future()
        job.set_result(None)
        return job

    window.editor_dispatch = dispatch
    window.activate(pair, path, keep_bridge=True)
    sequences = {}

    def send(op, payload=None, *, stream="listener", request=None, data=original):
        sequences[stream] = sequences.get(stream, 0) + 1
        assert bridge.accept(dict(
            version=1, session=session, document=pair, token=bridge.token, op=op,
            stream=stream, request=request or str(uuid.uuid4()), sequence=sequences[stream],
            base=digest(data), payload=payload,
        ))["ok"]

    def snapshot(data, source, *, stream="listener", request=None, invalid_digest=False):
        send("snapshot", dict(svg=base64.b64encode(data).decode(), selection=[], source=source),
             stream=stream, request=request, data=b"invalid" if invalid_digest else data)

    def pump_until(predicate):
        def poll_then_check():
            if not window.closed:
                window.poll()
            return predicate()

        wait_for(application, poll_then_check)

    try:
        snapshot(original, "listen")
        window.poll()
        assert window.adapter.state == "Live"
        send("invalidate", "attribute_change")
        window.poll()
        now[0] = .31
        window.poll()
        assert window.freshness.text().startswith("Refreshing")
        request_id, = requests
        expires = window.sync.request.expires
        if manual_before_deadline:
            snapshot(changed, "snapshot", stream="manual")
            window.poll()
            assert window.adapter.capture.data == changed

        previous, verified = window.adapter.capture, window.adapter.last_verified
        now[0] = expires + .01
        snapshot(original if manual_before_deadline else changed, "refresh",
                 stream="refresh", request=request_id, invalid_digest=reply_case == "invalid-after-manual")
        window.poll()
        expected_state = "Live" if manual_before_deadline else "Stale"
        assert window.freshness.text().startswith(expected_state)
        assert window.adapter.capture is previous and window.adapter.last_verified == verified
        assert window.sync.request is None and window.sync.deadline is None
        if manual_before_deadline:
            assert not bridge.stale.is_set()
            assert window.verified() == changed
        else:
            assert bridge.stale.is_set()
            assert window.status.text() == "Automatic snapshot returned no verified SVG. Save in Inkscape."

        for _ in range(10):
            now[0] += 2.
            send("heartbeat")
            window.poll()
        assert window.adapter.state == expected_state and requests == [request_id]
        assert window.adapter.capture is previous

        if not manual_before_deadline:
            path.write_bytes(changed)
            window.sync_file()
            assert window.freshness.text().startswith("On save")
            assert window.adapter.capture is window.adapter.saved_capture
            assert window.adapter.capture.data == changed and window.adapter.live_capture is previous
            now[0] += .31
            pump_until(lambda: window.report is not None and window.report_ticket == window.ticket)
            assert window.report.counts["manufacturing"] == 3
            now[0] = 30.
            send("heartbeat")
            pump_until(lambda: window.store.recover(pair)["kind"] == "Automatic")
            assert window.store.recover(pair)["data"] == changed
            window.poll()
            assert window.adapter.state == "On save"
            assert window.status.text() != window.sync.error
    finally:
        window.close()
        pump_until(lambda: window.closed)
