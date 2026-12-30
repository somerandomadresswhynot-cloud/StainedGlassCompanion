"""Physical measurements from SVG source. Strokes never define cuts."""
from dataclasses import dataclass
from functools import lru_cache
import math
import re
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import DefusedXMLParser
from defusedxml.common import DefusedXmlException
from shapely import affinity
from shapely.geometry import Polygon
from svgpathtools import parse_path

from .helpers.wire import NS, SVG_LIMIT

SVG = "http://www.w3.org/2000/svg"
INK = "http://www.inkscape.org/namespaces/inkscape"
ET.register_namespace("", SVG)
ET.register_namespace("sg", NS)
ET.register_namespace("inkscape", INK)
NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
EXACT = .001
NEAR = .05


def svg(tag):
    return f"{{{SVG}}}{tag}"


def meta(name):
    return f"{{{NS}}}{name}"


def parse_svg(data):
    if len(data) > SVG_LIMIT:
        raise ValueError("SVG exceeds the 8 MiB limit")
    try:
        parser = DefusedXMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True),
                                  forbid_dtd=True, forbid_entities=True, forbid_external=True)
        parser.feed(data)
        root = parser.close()
    except (ET.ParseError, DefusedXmlException) as error:
        raise ValueError(f"Invalid or unsafe XML. {error}") from error
    if root.tag != svg("svg"):
        raise ValueError("Expected an SVG document")
    stack = [(root, 0)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > 64 or count > 50000:
            raise ValueError("SVG complexity exceeds limits")
        if not isinstance(node.tag, str):
            if node.tag is ET.ProcessingInstruction and (node.text or "").startswith("xml-stylesheet"):
                raise ValueError("External stylesheet processing instructions are unsupported")
            continue
        tag = node.tag.rsplit("}", 1)[-1].lower()
        if tag in {"script", "foreignobject", "iframe", "animate", "set", "animatetransform"}:
            raise ValueError("Active SVG content cannot be opened safely")
        for name, value in node.attrib.items():
            local = name.rsplit("}", 1)[-1].lower()
            if local.startswith("on"):
                raise ValueError("SVG event handlers cannot be opened safely")
            # Remote resource references are never executed by preview generation.
            # Preserve them in source and report unsupported rendered content.
        stack.extend((child, depth + 1) for child in node)
    return root


def safe_editor_copy(root):
    """Refuse resource loads before passing a user drawing to an external editor."""
    for node in root.iter():
        if node.tag == svg("style"):
            raise ValueError("External editor launch needs a drawing without stylesheet elements")
        for name, value in node.attrib.items():
            if name.rsplit("}", 1)[-1].lower() in {"href", "src"} and not value.startswith("#"):
                raise ValueError("External editor launch refused a nonlocal reference")
            for ref in re.findall(r"url\s*\(([^)]+)\)", value, flags=re.I):
                if not ref.strip(" '\"").startswith("#"):
                    raise ValueError("External editor launch refused a nonlocal URL")


def xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def numbers(text):
    values = [float(value) for value in re.findall(NUM, text)]
    if re.sub(NUM, "", text).strip(" ,\r\n\t") or not all(
        math.isfinite(value) and abs(value) < 1e10 for value in values
    ):
        raise ValueError("Invalid or excessive coordinate")
    return values


def mm(text):
    match = re.fullmatch(f"({NUM})(mm|cm|in|pt|pc|px|Q)?", (text or "").strip())
    if not match:
        raise ValueError("Drawing needs absolute width and height")
    units = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72,
             "pc": 25.4 / 6, "px": 25.4 / 96, "Q": .25}
    value = float(match[1]) * units[match[2] or "px"]
    if not 0 < value < 1e7:
        raise ValueError("Invalid page size")
    return value


@dataclass(frozen=True)
class Matrix:
    a: float = 1
    b: float = 0
    c: float = 0
    d: float = 1
    e: float = 0
    f: float = 0

    def __matmul__(self, other):
        a, b, c, d, e, f = self.values
        A, B, C, D, E, F = other.values
        return Matrix(a*A+c*B, b*A+d*B, a*C+c*D, b*C+d*D, a*E+c*F+e, b*E+d*F+f)

    @property
    def values(self):
        return self.a, self.b, self.c, self.d, self.e, self.f

    @property
    def det(self):
        return self.a * self.d - self.b * self.c

    @property
    def scales(self):
        return math.hypot(self.a, self.b), math.hypot(self.c, self.d)

    def inverse(self):
        if abs(self.det) < 1e-14:
            raise ValueError("Singular drawing transform")
        a, b, c, d, e, f = self.values
        return Matrix(d/self.det, -b/self.det, -c/self.det, a/self.det,
                      (c*f-d*e)/self.det, (b*e-a*f)/self.det)

    def point(self, point):
        return (self.a*point.real + self.c*point.imag + self.e,
                self.b*point.real + self.d*point.imag + self.f)

    def apply(self, shape):
        return affinity.affine_transform(shape, (self.a, self.c, self.b, self.d, self.e, self.f))

    def text(self):
        return "matrix(" + " ".join(f"{value:.15g}" for value in self.values) + ")"


def scale(x, y=None):
    return Matrix(a=x, d=x if y is None else y)


def translate(x, y=0):
    return Matrix(e=x, f=y)


def transform(value=""):
    result = Matrix()
    end = 0
    for match in re.finditer(r"([a-zA-Z]+)\s*\(([^)]*)\)", value):
        if value[end:match.start()].strip(" ,\t\r\n"):
            raise ValueError("Invalid transform")
        end = match.end()
        name, args = match[1], numbers(match[2])
        if name == "matrix" and len(args) == 6:
            step = Matrix(*args)
        elif name == "translate" and len(args) in {1, 2}:
            step = translate(*args)
        elif name == "scale" and len(args) in {1, 2}:
            step = scale(*args)
        elif name == "rotate" and len(args) in {1, 3}:
            angle = math.radians(args[0])
            step = Matrix(math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle))
            if len(args) == 3:
                x, y = args[1:]
                step = translate(x, y) @ step @ translate(-x, -y)
        elif name in {"skewX", "skewY"} and len(args) == 1:
            tangent = math.tan(math.radians(args[0]))
            step = Matrix(c=tangent) if name == "skewX" else Matrix(b=tangent)
        else:
            raise ValueError("Unsupported transform")
        result = result @ step
    if value[end:].strip(" ,\t\r\n") or not all(math.isfinite(x) for x in result.values):
        raise ValueError("Invalid transform")
    return result


def page_matrix(root):
    w, h = mm(root.get("width")), mm(root.get("height"))
    if "viewBox" not in root.attrib:
        return scale(25.4/96) @ transform(root.get("transform", ""))
    values = numbers(root.get("viewBox"))
    if len(values) != 4 or min(values[2:]) <= 0:
        raise ValueError("Invalid viewBox")
    x, y, vw, vh = values
    sx, sy = w/vw, h/vh
    aspect = root.get("preserveAspectRatio", "xMidYMid meet").split()
    if aspect == ["none"]:
        viewport = scale(sx, sy)
    elif aspect and re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", aspect[0]) and (
        len(aspect) == 1 or len(aspect) == 2 and aspect[1] in {"meet", "slice"}
    ):
        s = max(sx, sy) if aspect[-1] == "slice" else min(sx, sy)
        offsets = {"Min": 0, "Mid": .5, "Max": 1}
        viewport = translate((w-vw*s)*offsets[aspect[0][1:4]],
                             (h-vh*s)*offsets[aspect[0][5:8]]) @ scale(s)
    else:
        raise ValueError("Unsupported preserveAspectRatio")
    return viewport @ translate(-x, -y) @ transform(root.get("transform", ""))


def user_length(node, name, default=0):
    value = node.get(name)
    if value is None:
        return default
    if re.fullmatch(NUM, value.strip()):
        result = float(value)
    elif value.strip() == "0px":
        result = 0.
    else:
        result = mm(value) * 96 / 25.4
    if not math.isfinite(result) or abs(result) >= 1e10:
        raise ValueError("Invalid primitive measurement")
    return result


def path_data(node):
    tag = node.tag.rsplit("}", 1)[-1]
    length = lambda name, default=0: user_length(node, name, default)
    if tag == "path":
        return node.get("d", "")
    if tag == "polygon":
        points = numbers(node.get("points", ""))
        if len(points) < 6 or len(points) % 2:
            raise ValueError("Invalid polygon vertices")
        return "M " + " ".join(map(str, points)) + " Z"
    if tag == "rect":
        x, y = length("x"), length("y")
        w, h = length("width"), length("height")
        if min(w, h) <= 0:
            raise ValueError("Invalid rectangle dimensions")
        rx = length("rx", length("ry"))
        ry = length("ry", rx)
        if min(rx, ry) < 0:
            raise ValueError("Negative corner radius")
        rx, ry = min(rx, w/2), min(ry, h/2)
        X, Y = x+w, y+h
        if rx and ry:
            return (f"M{x+rx} {y} H{X-rx} A{rx} {ry} 0 0 1 {X} {y+ry} V{Y-ry} "
                    f"A{rx} {ry} 0 0 1 {X-rx} {Y} H{x+rx} A{rx} {ry} 0 0 1 {x} {Y-ry} "
                    f"V{y+ry} A{rx} {ry} 0 0 1 {x+rx} {y} Z")
        return f"M{x} {y} H{X} V{Y} H{x} Z"
    cx, cy = length("cx"), length("cy")
    rx, ry = (length("r"), length("r")) if tag == "circle" else (length("rx"), length("ry"))
    if min(rx, ry) <= 0:
        raise ValueError("Invalid ellipse dimensions")
    return (f"M{cx-rx} {cy} A{rx} {ry} 0 1 0 {cx+rx} {cy} "
            f"A{rx} {ry} 0 1 0 {cx-rx} {cy} Z")


def flatten(segment, matrix, output, start=0., stop=1., depth=0):
    first, last = (matrix.point(segment.point(t)) for t in (start, stop))
    dx, dy = last[0]-first[0], last[1]-first[1]
    length = dx*dx + dy*dy
    deviation = 0.
    for t in (.25, .5, .75):
        x, y = matrix.point(segment.point(start+(stop-start)*t))
        x, y = x-first[0], y-first[1]
        fraction = min(1., max(0., (x*dx+y*dy)/length)) if length else 0.
        deviation = max(deviation, math.hypot(x-fraction*dx, y-fraction*dy))
    if deviation <= .00015:
        output.append(last)
    elif depth >= 16 or len(output) > 40000:
        raise ValueError("Curve exceeds measurement complexity limit")
    else:
        middle = (start + stop)/2
        flatten(segment, matrix, output, start, middle, depth+1)
        flatten(segment, matrix, output, middle, stop, depth+1)


@lru_cache(maxsize=256)
def contour(data, matrix=Matrix(), rule="nonzero"):
    if len(data) > 100000 or not data or re.sub(
        rf"{NUM}|[MmZzLlHhVvCcSsQqTtAa,\s]", "", data
    ):
        raise ValueError("Invalid path data")
    if not all(math.isfinite(float(n)) and abs(float(n)) < 1e10 for n in re.findall(NUM, data)):
        raise ValueError("Invalid path coordinate")
    try:
        paths = [path for path in parse_path(data).continuous_subpaths() if len(path)]
    except (ValueError, IndexError, AssertionError, ZeroDivisionError, OverflowError) as error:
        raise ValueError("Invalid SVG path") from error
    rings = []
    for path in paths:
        if abs(path.start - path.end) > 1e-8:
            raise ValueError("Open contour. Close the path before registering a cut")
        points = [matrix.point(path.start)]
        for segment in path:
            flatten(segment, matrix, points)
        points[-1] = points[0]
        ring = Polygon(points)
        if not ring.is_valid or ring.area <= 1e-8:
            raise ValueError("Invalid ring or zero area")
        rings.append((ring, 1 if ring.exterior.is_ccw else -1))
    rings.sort(key=lambda item: item[0].area, reverse=True)
    if not rings or rule not in {"evenodd", "nonzero"}:
        raise ValueError("Empty path or unsupported fill rule")
    if len(rings) > 64:
        raise ValueError("Too many rings")
    filled = Polygon()
    for index, (ring, direction) in enumerate(rings):
        outer = []
        for candidate, sign in rings[:index]:
            if candidate.boundary.intersects(ring.boundary):
                raise ValueError("Rings touch or cross")
            if candidate.contains(ring):
                outer.append(sign)
        before = len(outer) % 2 if rule == "evenodd" else sum(outer)
        after = (before + 1) % 2 if rule == "evenodd" else before + direction
        if before and not after:
            filled = filled.difference(ring)
        elif after and not before:
            filled = filled.union(ring)
    if filled.geom_type != "Polygon" or not filled.is_valid or filled.is_empty:
        raise ValueError("Disconnected islands or invalid filled contour")
    return filled


@dataclass
class Piece:
    xml_id: str
    occurrence: str
    source: str
    material: str
    slot: str
    d: str
    rule: str
    fill: str
    matrix: Matrix
    polygon: Polygon
    local: Polygon
    path: tuple
    edges: str
    reflected: bool
    shared_segments: tuple
    sheet_rotation: float | None
    deformed: bool
    candidate: bool = False

    @property
    def width(self):
        return self.local.bounds[2] - self.local.bounds[0]

    @property
    def height(self):
        return self.local.bounds[3] - self.local.bounds[1]


@dataclass(frozen=True)
class Issue:
    level: str
    text: str
    ids: tuple = ()


def style_of(node):
    return dict(item.split(":", 1) for item in
                (part.strip() for part in node.get("style", "").split(";")) if ":" in item)


def zero_paint(value):
    return bool(re.fullmatch(r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:%|px|mm|cm|in|pt|pc)?", value.strip()))


def scan(data):
    root = parse_svg(data)
    try:
        page = page_matrix(root)
    except ValueError as error:
        return [], [Issue("review", str(error))]
    pieces, issues, seen = [], [], set()
    stylesheet = any(node.tag == svg("style") for node in root.iter())

    def visit(node, parent, inherited, ancestry, suppressed=False):
        if not isinstance(node.tag, str):
            return
        tag = node.tag.rsplit("}", 1)[-1]
        attributes = {key.strip(): value.strip() for key, value in style_of(node).items()}
        get = lambda key, default=None: attributes.get(key, node.get(key, default))
        if (get("display") == "none" or get("visibility") in {"hidden", "collapse"}
                or zero_paint(get("opacity", "1")) or node.get(meta("role")) in {
                    "guide", "diagnostic", "decoration", "opening"
                } or tag in {"defs", "metadata", "namedview", "title", "desc", "text", "style"}):
            return
        local_id = node.get("id", "")
        occ = node.get(meta("occ"), "")
        ids = (occ or local_id,)
        if occ:
            if occ in seen:
                issues.append(Issue("error", "Duplicate occurrence ID. Review and repair on a copy", ids))
            seen.add(occ)
        try:
            matrix = parent if node is root else parent @ transform(node.get("transform", ""))
            matrix.inverse()
        except ValueError as error:
            issues.append(Issue("review", str(error), ids))
            return
        inherited = dict(inherited)
        for key in inherited:
            value = get(key, "inherit").removesuffix("!important").strip()
            if value != "inherit":
                inherited[key] = value
        if (get("clip-path", "none") != "none" or get("mask", "none") != "none"
                or attributes.get("transform", "none") != "none"):
            suppressed = True
        ancestry = ancestry + ((occ, node.get(meta("source"), "")),) if occ and tag == "g" else ancestry
        if node is root or tag in {"g", "a"}:
            for child in node:
                visit(child, matrix, inherited, ancestry, suppressed)
            return
        if tag in {"use", "image", "svg", "polyline", "line", "switch"}:
            issues.append(Issue("review", f"Unsupported {tag}. Resolve it before counting this artwork", ids))
            return
        if tag not in {"path", "rect", "circle", "ellipse", "polygon"}:
            return
        known_glass = bool(occ or node.get(meta("source")) or node.get(meta("role")) == "glass")
        painted_fill = inherited["fill"] != "none" and not zero_paint(inherited["fill-opacity"])
        painted_stroke = inherited["stroke"] != "none" and not (
            zero_paint(inherited["stroke-opacity"]) or zero_paint(inherited["stroke-width"])
        )
        if not (known_glass or painted_fill or painted_stroke):
            return
        candidate = not painted_fill and not known_glass
        if suppressed or stylesheet or node.get(f"{{{INK}}}path-effect"):
            issues.append(Issue("review", "Resolve clipping, stylesheet or live effect before measuring", ids))
            return
        try:
            d = path_data(node)
            rule = inherited["fill-rule"]
            sx, sy = matrix.scales
            linear = Matrix(matrix.a, matrix.b, matrix.c, matrix.d)
            world = affinity.translate(contour(d, linear, rule), matrix.e, matrix.f)
            local = contour(d, scale(sx, sy), rule)
            dot = matrix.a*matrix.c + matrix.b*matrix.d
            deformed = abs(dot)/(sx*sy) > 1e-8 or not math.isclose(sx, sy, rel_tol=1e-8)
            if candidate:
                issues.append(Issue("review", "Closed stroke-only contour. Register it to include it in the design", ids))
            elif not occ:
                issues.append(Issue("review", "Unregistered glass. Occurrence mapping missing", ids))
            if deformed:
                issues.append(Issue("review", "Nonuniform scale or shear requires contour review", ids))
            declared = numbers(node.get(meta("shared-segments"), ""))
            if len(declared) % 4:
                raise ValueError("Invalid shared-segment metadata")
            shared = tuple((matrix.point(complex(x, y)), matrix.point(complex(X, Y)))
                           for x,y,X,Y in zip(declared[::4],declared[1::4],declared[2::4],declared[3::4]))
            sheet_rotation = numbers(node.get(meta("sheet-rotation"), ""))
            if len(sheet_rotation) > 1:
                raise ValueError("Invalid sheet orientation")
            pieces.append(Piece(local_id, occ, node.get(meta("source"), ""),
                                node.get(meta("material"), ""), node.get(meta("slot"), ""),
                                d, rule, inherited["fill"], matrix, world, local, ancestry,
                                node.get(meta("edges"), "unknown"), matrix.det < 0, shared, sheet_rotation[0] if sheet_rotation else None,
                                deformed, candidate))
        except (ValueError, OverflowError) as error:
            issues.append(Issue("error", str(error), ids))

    visit(root, page, {"fill": "#000000", "fill-rule": "nonzero", "fill-opacity": "1",
                       "stroke": "none", "stroke-width": "1", "stroke-opacity": "1"}, ())
    return pieces, issues


def centered(poly):
    return affinity.translate(poly, -poly.centroid.x, -poly.centroid.y)


def angle_candidates(shape):
    points = list(shape.minimum_rotated_rectangle.exterior.coords)
    return [math.degrees(math.atan2(b[1]-a[1], b[0]-a[0])) for a, b in zip(points, points[1:])]


def compare(left, right, *, mirror=False, normalized=False):
    """Return the best measured boundary deviation among plausible alignments."""
    if len(left.interiors) != len(right.interiors):
        return math.inf
    if normalized:
        right = affinity.scale(right, *(math.sqrt(left.area/right.area),)*2)
    if abs(left.area-right.area) > NEAR*max(left.length, right.length):
        return math.inf
    if abs(left.length-right.length) > NEAR*max(8, left.length/10):
        return math.inf
    left, right = centered(left), centered(right)
    angles = angle_candidates(left)
    score = math.inf
    for candidate in (right, affinity.scale(right, xfact=-1, origin=(0, 0))) if mirror else (right,):
        for heading in angle_candidates(candidate):
            for target in angles[:2]:
                aligned = affinity.rotate(candidate, target-heading, origin=(0, 0))
                deviation = left.boundary.hausdorff_distance(aligned.boundary)
                if deviation < score and left.symmetric_difference(aligned).area <= (
                    deviation + 1e-8
                ) * max(left.length, right.length):
                    score = deviation
        if score <= EXACT:
            break
    return score


def shape_path(polygon):
    rings = [polygon.exterior, *polygon.interiors]
    return " ".join("M " + " L ".join(f"{x:.10g},{y:.10g}" for x, y in ring.coords[:-1]) + " Z"
                    for ring in rings)
