from collections import Counter
import csv
from pathlib import Path
import sqlite3
from xml.etree import ElementTree as ET

import pytest

from stainedglass.analysis import analyze, material_reason
from stainedglass.catalogue import Catalogue, uid
from stainedglass.design import (
    blank, exchange_svg, insertion, module_svg, pin_cut, register_cut, repair_ids, set_material,
)
from stainedglass.examples import import_examples
from stainedglass.geometry import compare, contour, meta, parse_svg, scan, svg, xml


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def examples(tmp_path):
    store = Catalogue(tmp_path / "workspace")
    single, pair = import_examples(store, FIXTURES)
    yield store, single, pair
    store.db.close()


def resized(data):
    root = parse_svg(data)
    node = next(item for item in root.iter() if item.get("id") == "pair-1-left")
    node.set("transform", "translate(22 8) scale(1.1363636363636364) translate(-22 -8)")
    return xml(root)


def test_fresh_database_restart_and_backup(examples, tmp_path):
    store, single, pair = examples
    store.migrate()
    store.migrate()
    assert store.one("PRAGMA foreign_keys")[0] == 1
    assert not store.rows("PRAGMA foreign_key_check")
    counts = tuple(store.one(f"SELECT count(*) FROM {table}")[0] for table in ("entity", "revision", "draft"))
    with store.transaction():
        store.checkpoint(pair, store.recover(pair)["data"], "Retained edit")
    assert import_examples(store, FIXTURES) == (single, pair)
    assert counts == tuple(store.one(f"SELECT count(*) FROM {table}")[0] for table in ("entity", "revision", "draft"))
    assert store.recover(pair)["note"] == "Retained edit"
    with pytest.raises(sqlite3.IntegrityError):
        store.db.execute("DELETE FROM revision WHERE id=(SELECT revision FROM baseline_member LIMIT 1)")
    module = store.one("SELECT id FROM fixture_key WHERE key='butterfly'")[0]
    cut = store.one("SELECT id FROM fixture_key WHERE key='W22'")[0]
    with pytest.raises(sqlite3.IntegrityError, match="Circular"):
        store.db.execute("INSERT INTO dependency VALUES (?,?)", (cut, module))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        store.db.execute("UPDATE revision SET note='change' WHERE id=?", (module,))
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.checkpoint(pair, store.recover(pair)["data"], "Interrupted")
            raise RuntimeError("interruption")
    backup = tmp_path / "catalogue backup.sqlite3"
    store.backup(backup)
    restored = Catalogue.restore_backup(backup, tmp_path / "restored café")
    assert restored.recover(pair)["note"] == "Retained edit"
    restored.migrate()
    restored.db.close()
    resumed = Catalogue(tmp_path / "restored café")
    assert resumed.recover(pair)["digest"] == store.recover(pair)["digest"]
    resumed.db.close()


@pytest.mark.parametrize("current,n,area,components,matches,seams", [
    ("single", 3, 900, 2, 2, 28),
    ("pair", 6, 1800, 3, 4, 56),
])
def test_fixture_oracle_and_csv(examples, tmp_path, current, n, area, components, matches, seams):
    store, single, pair = examples
    draft = single if current == "single" else pair
    report = analyze(store, store.recover(draft)["data"], draft)
    assert report.counts == dict(leaves=n, area=area, cuts=2, components=components,
                                 pending=0, manufacturing=matches, creative=matches, shared=n,
                                 new_cuts=1, seams=seams, unknown_edges=0)
    material = Counter(row.material_name for row in report.rows)
    assert material["Lagoon A"] == (2 if n == 3 else 3)
    assert material["Lagoon B"] == (0 if n == 3 else 1)
    assert material["Honey"] == n // 3
    output = tmp_path / "pieces.csv"
    report.csv(output, draft, "1.0")
    with output.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert sum(int(row["quantity"]) for row in rows) == n
    assert sum(float(row["area_mm2"]) for row in rows) == area
    assert sum(float(row["seam_mm"]) for row in rows) == seams
    assert len({row["occurrence_id"] for row in rows}) == n
    module = store.one("SELECT id FROM fixture_key WHERE key='butterfly'")[0]
    assert all(row.piece.path[-1][1] == module for row in report.rows)


def test_resize_approve_and_restore(examples):
    store, _, draft = examples
    original = store.recover(draft)["data"]
    changed = resized(original)
    report = analyze(store, changed, draft)
    wing = next(row for row in report.rows if row.piece.xml_id == "pair-1-left")
    assert wing.piece.width == pytest.approx(25)
    assert wing.cut is None
    assert (report.counts["pending"], report.counts["manufacturing"], report.counts["creative"]) == (1, 3, 4)
    with store.transaction():
        revision = register_cut(store, wing, "Wide wing", "W25", allowed=wing.allowed)
        changed = pin_cut(changed, wing.target, revision)
    report = analyze(store, changed, draft)
    assert tuple(report.counts[key] for key in ("cuts", "components", "manufacturing", "creative", "new_cuts")) == (
        3, 4, 3, 4, 2)
    assert report.seams <= 56
    assert analyze(store, original, draft).counts["manufacturing"] == 4


def test_material_override_clearance_and_disabled_library(examples):
    store, _, draft = examples
    original = store.recover(draft)["data"]
    report = analyze(store, original, draft)
    wing = next(row for row in report.rows if row.piece.xml_id == "pair-2-right")
    material = lambda code: store.one("SELECT * FROM material WHERE code=?", (code,))
    assert store.rows("SELECT * FROM offer WHERE material=?", (material("A")["id"],)).__len__() == 2
    assert "outside" in material_reason(material("D"), wing.allowed, wing.piece)
    assert "mirror" in material_reason(material("D"), wing.allowed, wing.piece)
    change = set_material(original, wing.target, material("A"))
    updated = analyze(store, change, draft)
    assert updated.counts["components"] == 2
    assert updated.counts["cuts"] == 2 and updated.counts["manufacturing"] == 4
    assert analyze(store, set_material(change, wing.target, material("B")), draft).counts == report.counts
    assert analyze(store, set_material(original, wing.target, material("D")), draft).counts["components"] == 2
    profile = store.profile("Gap", .6, "", "")
    with store.transaction():
        adjusted = store.open_draft("Gap check", original,
                                    store.one("SELECT baseline FROM draft WHERE id=?", (draft,))[0],
                                    profile=profile)
    assert any("0.600" in item.text for item in analyze(store, original, adjusted).issues)
    store.db.execute("UPDATE library SET enabled=0 WHERE name='Core cuts'")
    assert len(store.assets("cut")) == 1
    assert analyze(store, original, draft).counts == report.counts


def test_true_size_insert_nested_and_unique_ids(examples):
    store, single, _ = examples
    asset = store.one("SELECT * FROM revision WHERE id=(SELECT id FROM fixture_key WHERE key='butterfly')")
    data = exchange_svg(asset)
    assert len(scan(data)[0]) == 3
    destination = blank(110, 45)
    destination.set("viewBox", "10 20 1100 450")
    ET.SubElement(destination, svg("g"), {"id": "layer", "transform": "translate(2 20) scale(.5) rotate(18)"})
    first = insertion(xml(destination), asset, 5, 4, "layer")
    second = insertion(first, asset, 60, 4, "layer")
    pieces, _ = scan(second)
    assert len(pieces) == len({p.occurrence for p in pieces}) == len({p.xml_id for p in pieces}) == 6
    assert sorted(round(p.width, 6) for p in pieces) == [4, 4, 22, 22, 22, 22]
    assert sum(p.polygon.area for p in pieces) == pytest.approx(1800)
    material = store.one("SELECT * FROM material WHERE code='B'")
    target = next(p for p in pieces if p.width > 10)
    modified = scan(set_material(second, target.occurrence, material))[0]
    assert sum(p.material == material["id"] for p in modified) == 1
    module_bytes = module_svg(first, [p.occurrence for p in scan(first)[0]])
    with store.transaction():
        nested = store.revision(store.entity("module", "Nested butterflies"), "1", module_bytes)
    assert store.where_used(asset["id"])
    nesting = store.one("SELECT * FROM revision WHERE id=?", (nested,))
    assert len(scan(insertion(xml(blank()), nesting))[0]) == 3


def document(content, width="44mm", height="44mm", viewbox="0 0 440 440"):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="{viewbox}">{content}</svg>'.encode()


def test_measured_primitives_curves_holes_and_transforms():
    data = document('<g transform="translate(4 9) rotate(31)"><rect id="x" x="10" y="20" width="220" height="30"/></g>')
    piece, = scan(data)[0]
    assert piece.width == pytest.approx(22)
    assert piece.polygon.area == pytest.approx(66)
    small = scan(data.replace(b"rotate(31)", b"rotate(31) scale(.5)"))[0][0]
    assert small.width == pytest.approx(11)
    assert compare(piece.local, small.local) > .05
    assert compare(piece.local, small.local, normalized=True) <= EXACT
    equivalent = document('<rect id="other" width="220" height="30" stroke-width="50"/>',
                          width=f"{44*96/25.4}px", height=f"{44*96/25.4}px", viewbox="10 20 440 440")
    assert compare(piece.local, scan(equivalent)[0][0].local) <= EXACT
    assert scan(document('<rect width="220" height="30"/>', width="100%"))[1]
    units = document('<circle r="10"/><ellipse cx="100" cy="100" rx="20" ry="10"/>')
    assert [p.polygon.area for p in scan(units)[0]] == pytest.approx([3.1416, 6.2832], rel=.001)
    curved = document('<path id="unrelated" d="M0 0 Q110 -80 220 0 C220 100 0 100 0 0 Z"/>')
    measured = scan(curved)[0][0]
    assert measured.width == pytest.approx(22)
    assert 100 < measured.polygon.area < 300
    hole = contour("M0 0 H10 V10 H0 Z M2 2 H8 V8 H2 Z", rule="evenodd")
    assert hole.area == 64
    assert len(hole.interiors) == 1
    rect = contour("M0 0 H22 V4 H0 Z")
    reversed_ring = contour("M22 4 V0 H0 V4 Z")
    rotated_ring = contour("M0 0 V22 H4 V0 Z")
    assert compare(rect, reversed_ring) <= EXACT and compare(rect, rotated_ring) <= EXACT
    assert compare(rect, contour("M0 0 H22 L21 4 H0 Z")) > .05
    assert EXACT < compare(rect, contour("M0 0 H22.01 V4 H0 Z")) < .05


def test_invalid_open_overlap_unknown_and_diagnostic(examples):
    store, _, draft = examples
    data = document(f'''
    <defs><circle id="a" r="10"/></defs>
    <g xmlns:sg="urn:stained-glass:1" sg:role="diagnostic"><rect width="10" height="10"/></g>
    <g style="display:none"><rect width="20" height="20"/></g>
    <rect id="a1" x="1" width="100" height="100"/>
    <rect id="a2" y="10" width="100" height="100"/>
    <rect id="opening" xmlns:sg="urn:stained-glass:1" sg:role="opening" width="18" height="18"/>
    <use href="#a"/><path d="M0 0 L2 2"/><path d="M0 0 L5 5 L0 5 L5 0 Z"/>
    ''')
    report = analyze(store, data, draft)
    assert report.counts["leaves"] == 2
    text = " ".join(item.text for item in report.issues)
    assert all(word in text for word in ("Overlapping", "Open contour", "Unsupported use", "Invalid ring"))
    assert report.unresolved_edges == pytest.approx(80)
    assert "filler" not in text.lower()
    assert report.counts["components"] == 0
    assert analyze(store, xml(blank()), draft).counts["leaves"] == 0
    original = parse_svg(store.recover(draft)["data"])
    left, right, *_ = original.iter(svg("path"))
    right.set(meta("occ"), left.get(meta("occ")))
    assert any("Duplicate" in issue.text for issue in scan(xml(original))[1])
    assert not any("Duplicate" in issue.text for issue in scan(repair_ids(xml(original)))[1])


from stainedglass.geometry import EXACT


def test_from_blank_curved_cut_module_and_published_restore(tmp_path):
    store = Catalogue(tmp_path / "new collection")
    material = uid()
    alt = uid()
    store.db.executemany(
        "INSERT INTO material(id,name,kind,rgb,thickness,mirror,rotation) VALUES (?,?,?,?,?,?,?)",
        [(material, "Aqua", "Glass", "#39a8af", 3, 1, "any"),
         (alt, "Rose", "Glass", "#aa6178", 3, 1, "any")],
    )
    root = blank(80, 40)
    draft = store.open_draft("Curved forms", xml(root))
    d = "M0 0 Q11 -6 22 0 C22 12 0 12 0 0 Z"
    for x, name in [(5, "new-a"), (35, "new-b")]:
        ET.SubElement(root, svg("path"), {"id": name, "d": d, "transform": f"translate({x} 8)"})
    data = xml(root)
    report = analyze(store, data, draft)
    assert report.counts["pending"] == 2
    row = report.rows[0]
    revision = register_cut(store, row, "Curved 22", "CV22", material=material, allowed=[alt])
    for target in ("new-a", "new-b"):
        data = pin_cut(data, target, revision)
    targets = [piece.occurrence for piece in scan(data)[0]]
    module = store.revision(store.entity("module", "Two curved forms"), "1.0", module_svg(data, targets))
    record = store.one("SELECT * FROM revision WHERE id=?", (module,))
    drawing = insertion(xml(blank()), record, 5, 5)
    drawing = insertion(drawing, record, 5, 55)
    design_entity = store.entity("design", "First collection panel")
    other = store.open_draft("First collection panel", drawing, entity=design_entity)
    initial = analyze(store, drawing, other)
    assert initial.counts["cuts"] == 1 and initial.counts["leaves"] == 4
    changed = set_material(drawing, initial.rows[0].target,
                           store.one("SELECT * FROM material WHERE id=?", (alt,)))
    assert analyze(store, changed, other).counts["components"] == 2
    prov = store.one("SELECT baseline,profile FROM draft WHERE id=?", (other,))
    published = store.revision(design_entity, "1.4", changed, "First colourway review",
                               baseline=prov["baseline"], profile=prov["profile"])
    store.export_revision(published, tmp_path / "revision.json")
    import json

    manifest = json.loads((tmp_path / "revision.json").read_text())
    assert {item["id"] for item in manifest["records"]} == {revision, module, published}
    assert {item["id"] for item in manifest["materials"]} == {material, alt}
    assert manifest["baselines"][0]["id"] == prov["baseline"]
    restored = store.open_draft("Restored 1.4", changed, prov["baseline"], design_entity, prov["profile"])
    assert analyze(store, store.recover(restored)["data"], restored).counts["components"] == 2
    assert store.one("SELECT id FROM revision WHERE version='1.4'")[0] == published
    store.db.close()
