import base64
import os
import socket
import uuid

import pytest

from stainedglass.design import blank, stamp
from stainedglass.editor import Bridge, FileAdapter, Schedule, write_copy
from stainedglass.geometry import xml
from stainedglass.helpers.wire import Events, digest, receive, send


def test_saved_adapter_partial_replace_and_deduplicate(tmp_path):
    path = tmp_path / "saved glass é.svg"
    first = stamp(xml(blank()), "document")
    write_copy(path, first)
    adapter = FileAdapter("document", path)
    capture = adapter.sync()
    assert capture.generation == 1
    assert adapter.sync() is capture
    partial = write_copy(tmp_path / "partial", b"<svg")
    os.replace(partial, path)
    assert adapter.sync() is None
    assert adapter.capture is capture and adapter.state == "Conflict"
    replacement = write_copy(tmp_path / "replacement", stamp(xml(blank(90, 30)), "document"))
    os.replace(replacement, path)
    assert adapter.sync().generation == 2
    assert adapter.state == "On save"
    with pytest.raises(FileExistsError):
        write_copy(path, first)


def test_debounce_from_last_edit():
    time = [0.]
    scheduler = Schedule(lambda: time[0])
    scheduler.invalidate()
    time[0] = .25
    scheduler.invalidate()
    time[0] = .49
    assert scheduler.due() == []
    time[0] = .56
    assert scheduler.due() == ["checks"]
    time[0] = .8
    assert scheduler.due() == ["kpis"]
    time[0] = 1.3
    assert scheduler.due() == ["duplicates"]
    time[0] = 2.3
    assert scheduler.due() == ["suggestions"]


def test_split_events_bursts_empty_selection_and_replay():
    records = []
    events = Events(lambda op, payload: records.append((op, payload)))
    for data in (b"<event type='updateSelec", b"""tion'><selObj id="a"/>""",
                 b'</event><event type="add" parent="layer"><path id="a"/></event>',
                 b'<event type="attribute_change" element-id="a"/><event type="delete" child="a"/>',
                 b'<event type="updateSelection"/><event type="order_change" element-id="layer"/>',
                 b'<event type="content_change" element-id="caption"/>'):
        events.feed(data)
    assert records[0] == ("selection", ["a"])
    assert records[4] == ("selection", [])
    assert [op for op, _ in records].count("invalidate") == 5
    with pytest.raises(ValueError, match="lacks ID"):
        events.feed(b'<event type="updateSelection"><selObj/></event>')
    assert records[-1] == ("resync", "malformed")


def test_loopback_duplicate_lost_wrong_doc_and_snapshot():
    bridge = Bridge("session", "document")
    try:
        data = stamp(xml(blank()), "document", "session")
        message = dict(version=1, session="session", document="document", token=bridge.token,
                       op="snapshot", sequence=1, stream="listener", base=digest(data),
                       request=str(uuid.uuid4()), payload=dict(svg=base64.b64encode(data).decode(),
                                                              selection=["old"]))
        with socket.create_connection(bridge.server.server_address) as client:
            send(client, message)
            assert receive(client)["ok"]
        assert bridge.snapshot(bridge.events.get_nowait()) == (data, ["old"])
        assert bridge.accept(dict(message)) == {"ok": True}
        assert bridge.events.empty()
        lost = dict(message, sequence=3, request="later", op="invalidate")
        assert bridge.accept(lost) == {"ok": False} and bridge.stale.is_set()
        bridge.stale.clear()
        wrong = dict(message, document="different", request="wrong", sequence=2)
        assert bridge.accept(wrong) == {"ok": False} and bridge.stale.is_set()
        bridge.stale.clear()
        command = {"base": digest(data), "op": "material"}
        bridge.pending["pending"] = command
        claim = dict(message, request="pending", sequence=1, stream="apply", op="claim")
        assert bridge.accept(dict(claim))["command"] == command
        assert bridge.accept(dict(claim)) == {"ok": False}
        with pytest.raises(ValueError, match="identity"):
            bridge.snapshot(dict(message, base="stale"))
    finally:
        bridge.close()


def test_undo_redo_capture_freshness(tmp_path):
    first = stamp(xml(blank()), "drawing")
    path = write_copy(tmp_path / "saved.svg", first)
    adapter = FileAdapter("drawing", path)
    assert adapter.sync().generation == 1
    data = stamp(xml(blank(30, 40)), "drawing")
    adapter.observe(data)
    assert adapter.observe(first).generation == 3
    assert adapter.observe(data).generation == 4


def test_guarded_effect_and_hover_restoration(tmp_path):
    from stainedglass.helpers.bridge import bound_path, change
    from stainedglass.geometry import INK, meta, parse_svg
    from xml.etree import ElementTree as ET

    root = blank()
    occurrence = str(uuid.uuid4())
    highlight = f"{{{INK}}}highlight-color"
    ET.SubElement(root, "{http://www.w3.org/2000/svg}path",
                  {"id": "chosen", "d": "M0 0 H5 V5 H0 Z", highlight: "#111111",
                   meta("occ"): occurrence, "style": "fill:#000000;stroke:none"})
    data = xml(root)
    command = dict(op="hover", base=digest(data), request=str(uuid.uuid4()), occ=occurrence, color="#ee3300")
    path = write_copy(tmp_path / "window copy.svg", data)
    assert bound_path(path.as_uri(), str(path))
    assert not bound_path("", str(path))
    with pytest.raises(ValueError, match="Selected occurrence"):
        change(data, command, ["another"])
    with pytest.raises(ValueError, match="Drawing changed"):
        change(data, dict(command, base="previous"), ["chosen"])
    highlighted = change(data, command, ["chosen"])
    assert parse_svg(highlighted)[0].get(highlight) == "#ee3300"
    assert parse_svg(highlighted)[0].get(meta("previous-highlight")) == "#111111"
    restored = change(highlighted, dict(command, base=digest(highlighted), op="restore_hover"), ["chosen"])
    assert parse_svg(restored)[0].get(highlight) == "#111111"
    assert not parse_svg(restored)[0].get(meta("previous-highlight"))
    material = str(uuid.uuid4())
    changed = change(data, dict(command, op="material", material=material, fill="#dedede"), ["chosen"])
    node = parse_svg(changed)[0]
    assert (node.get(meta("material")), node.get("fill"), node.get("style")) == (material, "#dedede", "stroke:none")


def test_installed_helper_cli_and_stdin(tmp_path):
    from pathlib import Path
    import subprocess
    import sys

    from stainedglass.editor import isolated_profile

    session, document = str(uuid.uuid4()), str(uuid.uuid4())
    sample = write_copy(tmp_path / "working α.svg", stamp(xml(blank()), document, session))
    profile = isolated_profile(tmp_path / "editor profile")
    bridge = Bridge(session, document)
    env = dict(os.environ, **bridge.environment(), SG_WORKING=str(sample))
    try:
        command = [sys.executable, str(profile / "extensions" / "bridge.py"), "--mode=listen",
                   "--id=selected", str(sample)]
        result = subprocess.run(command, input=b'<event type="updateSelection"/><event type="attribute_change" element-id="selected"/>' , env=dict(
            env, DOCUMENT_PATH=str(sample)), capture_output=True, check=True, timeout=8)
        assert result.stdout == b""
        events = [bridge.events.get_nowait() for _ in range(4)]
        assert [event["op"] for event in events] == ["snapshot", "selection", "invalidate", "disconnect"]
        assert bridge.snapshot(events[0])[1] == ["selected"]
        assert events[1]["payload"] == []
        renamed = write_copy(tmp_path / "save as.svg", sample.read_bytes())
        result = subprocess.run(command, input=b"", env=dict(env, DOCUMENT_PATH=str(renamed)),
                                capture_output=True, timeout=8)
        assert result.returncode != 0 and not result.stdout
        assert bridge.events.empty()
    finally:
        bridge.close()


def test_automatic_helper_replies_with_request_id_and_refuses_wrong_tab(tmp_path):
    import subprocess
    import sys

    from stainedglass.editor import isolated_profile

    session, document = str(uuid.uuid4()), str(uuid.uuid4())
    data = stamp(xml(blank()), document, session)
    path = write_copy(tmp_path / "managed.svg", data)
    other = write_copy(tmp_path / "other tab.svg", data)
    helper = isolated_profile(tmp_path / "profile") / "extensions" / "bridge.py"
    bridge = Bridge(session, document)
    request = str(uuid.uuid4())
    command = [sys.executable, str(helper), "--mode=refresh", "--request=" + request, str(path)]
    environment = dict(os.environ, **bridge.environment(), SG_WORKING=str(path))
    try:
        denied = subprocess.run(command, env=dict(environment, DOCUMENT_PATH=str(other)),
                                capture_output=True, check=True, timeout=8)
        assert not denied.stdout and not denied.stderr and bridge.events.empty()
        received = subprocess.run(command, env=dict(environment, DOCUMENT_PATH=str(path)),
                                  capture_output=True, check=True, timeout=8)
        assert not received.stdout and not received.stderr
        message = bridge.events.get(timeout=2)
        assert message["request"] == request and message["payload"]["source"] == "refresh"
        assert bridge.snapshot(message) == (data, [])
    finally:
        bridge.close()
