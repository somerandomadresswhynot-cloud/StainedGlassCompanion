"""Regressions that reproduce the five findings on the reviewed commit."""
from pathlib import Path

from stainedglass.design import blank, stamp
from stainedglass.editor import FileAdapter, write_copy
from stainedglass.geometry import scan, xml
from stainedglass.helpers.wire import Events

FIXTURE = Path(__file__).parent / "fixtures" / "inkscape-alpha-source-events.xml"


def test_wrapped_selection_is_not_a_geometry_event():
    received = []
    Events(lambda *event: received.append(event)).feed(FIXTURE.read_bytes().splitlines()[0])
    assert received == [("selection", ["wing"])]


def test_different_drawing_at_managed_path_is_a_conflict(tmp_path):
    path = write_copy(tmp_path / "working.svg", stamp(xml(blank()), "a"))
    adapter = FileAdapter("a", path)
    previous = adapter.sync()
    verified = adapter.last_verified
    path.write_bytes(stamp(xml(blank()), "b"))
    assert adapter.sync() is None
    assert adapter.capture is previous
    assert adapter.generation == 1 and adapter.last_verified == verified


def test_closed_stroke_only_contour_is_discoverable():
    data = b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect id="wing" width="22" height="10" fill="none" stroke="black" stroke-width="2"/></svg>'
    piece, = scan(data)[0]
    assert (piece.width, piece.height, piece.local.area, piece.material) == (22, 10, 220, "")


def test_real_alpha_event_layout_at_every_byte_boundary():
    data = FIXTURE.read_bytes()
    expected = [
        ("selection", ["wing"]), ("selection", []), ("selection", ["wing", "corps-é"]),
        *[("invalidate", name) for name in ("attribute_change", "add", "delete",
                                           "content_change", "order_change", "element_name_change")],
        ("selection", ["wing"]), ("selection", ["wing"]),
    ]
    for index in range(len(data) + 1):
        received = []
        parser = Events(lambda *event: received.append(event))
        parser.feed(data[:index])
        parser.feed(data[index:])
        parser.finish()
        assert received == expected, index


def test_unsupported_events_and_missing_mutation_target_request_full_readback():
    received = []
    parser = Events(lambda *event: received.append(event))
    parser.feed(b'<event type="attribute_change"/><event type="unknown"/><event type="updateSelection"/>')
    assert received == [("resync", "attribute_change"), ("resync", "unsupported"), ("selection", [])]


import pytest


@pytest.mark.parametrize("data,at_eof", [
    (b'<event type="updateSelection"><selObj/></event>', False),
    (b'<event type="updateSelection"><selObj id="w"/></broken>', False),
    (b'<event type="add" parent="root">' + b"<g>" * 33, False),
    (b'<event type="add" parent="root">' + b" " * 270000, False),
    (b'<event type="updateSelection"><selObj id="wing"/>', True),
    (b'<!DOCTYPE stream [<!ENTITY s "untrusted">]>', False),
])
def test_parser_fails_closed_and_requests_readback(data, at_eof):
    received = []
    parser = Events(lambda *event: received.append(event))
    with pytest.raises(ValueError):
        parser.feed(data)
        if at_eof:
            parser.finish()
    assert received == [("resync", "incomplete" if at_eof else "malformed")]


@pytest.mark.parametrize("attribute,value", [
    ("document", None), ("document", "wrong-draft"), ("session", None), ("session", "wrong-session"),
])
def test_document_and_session_rejected_for_both_sources(tmp_path, attribute, value):
    from stainedglass.geometry import meta, parse_svg

    data = stamp(xml(blank()), "document", "session")
    path = write_copy(tmp_path / "managed.svg", data)
    adapter = FileAdapter("document", path, session="session")
    capture = adapter.sync()
    when = adapter.last_verified
    root = parse_svg(data)
    if value is None:
        root.attrib.pop(meta(attribute))
    else:
        root.set(meta(attribute), value)
    assert adapter.observe(xml(root)) is None
    assert adapter.capture is capture and adapter.last_verified == when
    path.write_bytes(xml(root))
    assert adapter.sync() is None
    assert adapter.capture is capture and adapter.last_verified == when
    assert adapter.generation == 1 and adapter.state == "Conflict"


@pytest.mark.parametrize("markup,width,area", [
    ('<rect id="x" width="22" height="10" style="fill:none;stroke:black;stroke-width:8"/>', 22, 220),
    ('<g fill="none" stroke="black"><g transform="scale(.5)"><rect width="44" height="20"/></g></g>', 22, 220),
    ('<rect width="22" height="10" fill="none" stroke="red" stroke-width="9"/>', 22, 220),
    ('<path d="M0 0H22V10H0Z M2 2H4V4H2Z" fill-rule="evenodd" fill="none" stroke="black"/>', 22, 216),
    ('<polygon points="0,0 22,0 22,10 0,10" fill="none" stroke="black"/>', 22, 220),
    ('<circle r="11" fill="none" stroke="black"/>', 22, 380.13),
    ('<ellipse rx="11" ry="5" fill="none" stroke="black"/>', 22, 172.788),
    ('<path d="M0 0 C7 -4 15 -4 22 0 V10 H0 Z" fill="none" stroke="black"/>', 22, 265),
])
def test_stroke_only_variants(markup, width, area):
    data = f'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">{markup}</svg>'
    piece, = scan(data.encode())[0]
    assert piece.candidate and not piece.material
    assert piece.width == pytest.approx(width)
    assert piece.polygon.area == pytest.approx(area, abs=2.)


def test_stroke_only_open_hidden_guides_and_approved_glass():
    data = b'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:sg="urn:stained-glass:1" width="100mm"
        height="100mm" viewBox="0 0 100 100" fill="none" stroke="black">
        <rect id="opening" width="22" height="10" sg:role="opening"/>
        <rect id="guide" width="22" height="10" sg:role="guide"/>
        <g display="none"><rect width="22" height="10"/></g>
        <rect id="invisible" width="22" height="10" stroke="none"/>
        <path id="open" d="M0 0H22V10"/>
        <rect id="known" width="22" height="10" sg:role="glass" stroke="none"/>
    </svg>'''
    pieces, issues = scan(data)
    assert [piece.xml_id for piece in pieces] == ["known"]
    assert not pieces[0].candidate and any("Open contour" in issue.text for issue in issues)


def test_unfilled_registered_piece_keeps_manufacturing_result(tmp_path):
    from stainedglass.analysis import analyze
    from stainedglass.catalogue import Catalogue
    from stainedglass.examples import import_examples
    from stainedglass.geometry import parse_svg, svg

    store = Catalogue(tmp_path)
    _, pair = import_examples(store, Path(__file__).parents[1] / "fixtures")
    data = store.recover(pair)["data"]
    root = parse_svg(data)
    next(root.iter(svg("path"))).set("fill", "none")
    assert analyze(store, xml(root), pair).counts == analyze(store, data, pair).counts
    store.db.close()
