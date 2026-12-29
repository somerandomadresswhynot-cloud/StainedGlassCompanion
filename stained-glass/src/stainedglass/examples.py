"""Deliberate, idempotent import of the read-only example interchange."""
from contextlib import closing
from pathlib import Path
import sqlite3

from .catalogue import uid
from .design import blank, identify, module_svg
from .geometry import meta, parse_svg, svg, xml
from xml.etree import ElementTree as ET


def fixture_directory():
    root = Path(__file__).resolve().parents[2]
    for path in (root / "fixtures", Path.cwd() / "fixtures"):
        if (path / "demo.sqlite3").is_file():
            return path
    return None


def import_examples(store, directory):
    directory = Path(directory)
    with closing(sqlite3.connect((directory / "demo.sqlite3").resolve().as_uri() + "?mode=ro",
                                 uri=True)) as source, store.transaction():
        def record(kind, key, identifier):
            store.db.execute("INSERT INTO fixture_key VALUES (?,?,?)", (kind, key, identifier))
            return identifier

        def mapped(kind, key):
            row = store.one("SELECT id FROM fixture_key WHERE kind=? AND key=?", (kind, key))
            return row[0] if row else None

        if mapped("baseline", "initial"):
            return tuple(mapped("draft", key) for key in ("single", "pair"))
        libraries = {key: record("library", key, store.library(name))
                     for key, name in source.execute("SELECT * FROM library")}
        materials = {}
        for key, name, kind, color, thickness, mirror, rotation in source.execute("SELECT * FROM material"):
            materials[key] = record("material", key, uid())
            store.db.execute(
                """INSERT INTO material(id,code,name,kind,rgb,thickness,mirror,rotation,face)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (materials[key], key, name, kind, color, thickness, mirror, rotation,
                 "both" if mirror else "front"),
            )
        for supplier, code, material in source.execute("SELECT * FROM offer"):
            store.db.execute("INSERT OR IGNORE INTO supplier VALUES (?)", (supplier,))
            store.db.execute("INSERT INTO offer VALUES (?,?,?)", (supplier, code, materials[material]))
        cuts = {}
        lineages = {}
        for key, shape, library, width, path, material in source.execute("SELECT * FROM template"):
            entity = store.entity("cut", {"W22": "Butterfly wing", "BODY": "Butterfly body"}[key],
                                  key, libraries[library], "Animals / Butterfly", "example")
            from .geometry import contour
            height = contour(path).bounds[3] - contour(path).bounds[1]
            root = blank(width, height)
            # Preserve the source local coordinate definition. Offset the page
            # frame to contain the body, whose path begins below local y=0.
            y = contour(path).bounds[1]
            root.set("viewBox", f"0 {y} {width} {height}")
            color = store.one("SELECT rgb FROM material WHERE id=?", (materials[material],))[0]
            ET.SubElement(root, svg("path"), {"d": path, "fill": color, "id": key})
            lineage = lineages.setdefault(shape, uid())
            allowed = [materials[row[0]] for row in source.execute(
                "SELECT material_id FROM allowed WHERE template_id=?", (key,))]
            revision = store.revision(entity, "1.0", xml(root), lineage=lineage,
                                      width=width, height=height, material=materials[material], allowed=allowed)
            cuts[key] = record("cut", key, revision)
        slots = {}
        drawings = {}
        for key, title, drawing, version in source.execute("SELECT * FROM design ORDER BY id DESC"):
            root = parse_svg((directory / drawing).read_bytes())
            for group in root.findall(svg("g")):
                identify(group)
            by_id = {node.get("id"): node for node in root.iter()}
            for _, _, slot, cut, material, xml_id in source.execute(
                "SELECT * FROM placement WHERE design_id=?", (key,)
            ):
                node = by_id[xml_id]
                identify(node)
                node.set(meta("slot"), slots.setdefault(slot, uid()))
                node.set(meta("source"), cuts[cut])
                node.set(meta("edges"), "shared")
                node.set(meta("shared-segments"), "0 8 0 22 4 8 4 22" if slot == "body" else "22 8 22 22")
                if material == "B":
                    node.set(meta("material"), materials[material])
            drawings[key] = (title, version, root)
        root = drawings["single"][2]
        module_data = module_svg(xml(root), [node.get(meta("occ")) for node in root.iter()
                                             if node.tag == svg("path")])
        # Use the same stable slot mapping in the canonical module and both drawings.
        mod = parse_svg(module_data)
        for old, new in zip(root.iter(svg("path")), mod.iter(svg("path"))):
            new.set(meta("slot"), old.get(meta("slot")))
        module = record("module", "butterfly", store.revision(
            store.entity("module", "Butterfly", "BUTTERFLY", libraries["animals"]),
            "1.0", xml(mod), "Reference module",
        ))
        revisions = {}
        entities = {}
        for key, (title, version, root) in drawings.items():
            for group in root.findall(svg("g")):
                group.set(meta("source"), module)
            entities[key] = store.entity("design", title, key.upper(), libraries["animals"])
            revisions[key] = record("design", key, store.revision(entities[key], version, xml(root), "Reference drawing"))
        baseline_cuts = [cuts[row[0]] for row in source.execute("SELECT * FROM baseline")]
        baseline = record("baseline", "initial", store.freeze(
            "W22 before registration", baseline_cuts, revisions.values(),
        ))
        return tuple(record("draft", key, store.open_draft(
            drawings[key][0], xml(drawings[key][2]), baseline, entities[key],
        )) for key in ("single", "pair"))
