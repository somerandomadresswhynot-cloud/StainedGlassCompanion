"""Review, mutation of copies, registration and true-size exchange."""
from copy import deepcopy
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from .catalogue import uid
from .geometry import Matrix, meta, mm, page_matrix, parse_svg, safe_editor_copy, scan, scale, svg, transform, translate, xml


def blank(width=200, height=150):
    if not 0 < width <= 10000 or not 0 < height <= 10000:
        raise ValueError("Specify a positive page size up to 10,000 mm")
    return ET.Element(svg("svg"), {
        "width": f"{width}mm", "height": f"{height}mm", "viewBox": f"0 0 {width} {height}",
        meta("document"): uid(),
    })


def stamp(data, document, session=None):
    root = parse_svg(data)
    root.set(meta("document"), document)
    root.attrib.pop(meta("session"), None)
    if session:
        root.set(meta("session"), session)
    return xml(root)


def selected_nodes(root, targets):
    targets = set(targets)
    result = [node for node in root.iter()
              if (node.get(meta("occ")) or node.get("id")) in targets]
    if len(result) != len(targets) or {
        node.get(meta("occ")) or node.get("id") for node in result
    } != targets:
        raise ValueError("Selection is missing or ambiguous")
    return result


def identify(node):
    if not node.get(meta("occ")):
        node.set(meta("occ"), uid())
    if not node.get("id"):
        node.set("id", "sg-" + uid())
    return node.get(meta("occ"))


def repair_ids(data):
    root = parse_svg(data)
    seen = set()
    for node in root.iter():
        occurrence = node.get(meta("occ"))
        if occurrence:
            if occurrence in seen:
                node.set(meta("occ"), uid())
            seen.add(node.get(meta("occ")))
    return xml(root)


def cut_svg(piece):
    sx, sy = piece.matrix.scales
    x, y, _, _ = piece.local.bounds
    root = blank(piece.width, piece.height)
    ET.SubElement(root, svg("path"), {
        "id": "cut", "d": piece.d, "fill": "#547a82", "fill-rule": piece.rule,
        "transform": (translate(-x, -y) @ scale(sx, sy)).text(),
    })
    return xml(root)


def register_cut(db, row, name, code=None, *, mirror=True, material=None, allowed=()):
    piece = row.piece
    if piece.deformed:
        raise ValueError("Bake and review the deformed contour in Inkscape first")
    entity = db.entity("cut", name, code)
    material = material or row.material
    return db.revision(
        entity, "1.0", cut_svg(piece), lineage=row.lineage or uid(), width=piece.width,
        height=piece.height, material=material, mirror=mirror,
        allowed=set(allowed) | ({material} if material else set()),
    )


def pin_cut(data, target, revision, material=None):
    root = parse_svg(data)
    node, = selected_nodes(root, [target])
    identify(node)
    node.set(meta("source"), revision)
    node.set(meta("role"), "glass")
    if material:
        node.set(meta("material"), material)
    return xml(root)


def set_material(data, target, material):
    root = parse_svg(data)
    node, = selected_nodes(root, [target])
    identify(node)
    style = node.get("style", "")
    parts = [part for part in style.split(";") if part.split(":", 1)[0].strip() != "fill"]
    if material:
        node.set(meta("material"), material["id"])
        node.set("fill", material["rgb"])
    else:
        node.attrib.pop(meta("material"), None)
        node.attrib.pop("fill", None)
    if style:
        node.set("style", ";".join(parts))
    return xml(root)


def write_inherited_colour(data, target, material):
    """Align appearance after resetting the explicit override."""
    data = set_material(data, target, material)
    root = parse_svg(data)
    node, = selected_nodes(root, [target])
    node.attrib.pop(meta("material"), None)
    return xml(root)


def set_edges(data, targets, intent):
    if intent not in {"shared", "exterior", "opening", "unknown"}:
        raise ValueError("Unknown edge intent")
    root = parse_svg(data)
    for node in selected_nodes(root, targets):
        identify(node)
        node.set(meta("edges"), intent)
    return xml(root)


def scoped_group(data, source=None):
    """Wrap an asset in an mm frame, regenerate scoped IDs and retain references."""
    root = parse_svg(data)
    safe_editor_copy(root)
    group = ET.Element(svg("g"), {"id": "sg-" + uid(), meta("occ"): uid()})
    if source:
        group.set(meta("source"), source)
    body = ET.SubElement(group, svg("g"), {"transform": page_matrix(root).text()})
    for node in root:
        body.append(node)
    ids = {}
    for node in body.iter():
        previous = node.get("id")
        if previous:
            if previous in ids:
                raise ValueError("Cannot insert an asset with duplicate XML IDs")
            ids[previous] = "sg-" + uid()
            node.set("id", ids[previous])
        has_cut = node.tag in {svg(name) for name in ("path", "rect", "circle", "ellipse", "polygon")}
        if node.get(meta("occ")) or has_cut:
            identify(node)
            node.set(meta("occ"), uid())
            if source and has_cut and not node.get(meta("source")):
                node.set(meta("source"), source)
    for node in body.iter():
        for key, value in list(node.attrib.items()):
            if key.endswith("href") and value.startswith("#") and value[1:] in ids:
                node.set(key, "#" + ids[value[1:]])
            elif "url(" in value:
                node.set(key, re.sub(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)",
                                     lambda match: "url(#"+ids.get(match[1], match[1])+")", value))
    return group


def insertion(data, revision, x=5, y=5, layer=None, material=None):
    root = parse_svg(data)
    parent = root
    layer_matrix = page_matrix(root)

    def find(node, matrix):
        for child in node:
            current = matrix @ transform(child.get("transform", ""))
            if child.get("id") == layer and child.tag == svg("g"):
                yield child, current
            yield from find(child, current)

    if layer:
        matches = list(find(root, layer_matrix))
        if len(matches) != 1:
            raise ValueError("Insertion layer missing or ambiguous")
        parent, layer_matrix = matches[0]
    group = scoped_group(revision["data"], revision["id"])
    if material:
        for node in group.iter():
            if node.get(meta("source")) == revision["id"] and node.tag == svg("path"):
                node.set("fill", material["rgb"])
    group.set("transform", (layer_matrix.inverse() @ translate(x, y)).text())
    parent.append(group)
    return xml(root)


def exchange_svg(revision, material=None):
    root = parse_svg(revision["data"])
    target = xml(blank(mm(root.get("width")), mm(root.get("height"))))
    return insertion(target, revision, 0, 0, material=material)


def module_svg(data, targets):
    root = parse_svg(data)
    page = page_matrix(root)
    chosen = set(selected_nodes(root, targets))
    pieces, _ = scan(data)
    selected = [piece for piece in pieces if (piece.occurrence or piece.xml_id) in targets]
    if len(selected) != len(chosen):
        raise ValueError("Every module member must be a measurable glass piece")
    x = min(piece.polygon.bounds[0] for piece in selected)
    y = min(piece.polygon.bounds[1] for piece in selected)
    width = max(piece.polygon.bounds[2] for piece in selected) - x
    height = max(piece.polygon.bounds[3] for piece in selected) - y

    def prune(node):
        if node.tag == svg("defs"):
            return deepcopy(node)
        if node in chosen:
            if not node.get(meta("source")):
                raise ValueError("Pin a cut for each module member first")
            copy = deepcopy(node)
            copy.set(meta("slot"), uid())
            identify(copy)
            return copy
        children = [child for branch in node if (child := prune(branch)) is not None]
        if children:
            return branch_copy(node, children)
        return None

    def branch_copy(node, children):
        copy = ET.Element(node.tag, node.attrib)
        copy.extend(children)
        return copy

    result = blank(width, height)
    body = ET.SubElement(result, svg("g"), {"transform": (translate(-x, -y) @ page).text()})
    body.extend(child for node in root if (child := prune(node)) is not None)
    return xml(result)


def blank_document(directory, data):
    """Produce a fresh managed file location, leaving all earlier copies intact."""
    target = Path(directory) / (uid() + ".svg")
    target.parent.mkdir(parents=True, exist_ok=True)
    from .editor import write_copy

    return write_copy(target, data)
