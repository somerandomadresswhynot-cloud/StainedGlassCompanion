"""Read-only comparison, material resolution and auditable report rows."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import csv
import io
import math

from shapely import STRtree
from shapely.geometry import LineString

from .editor import write_copy
from .geometry import EXACT, NEAR, Issue, compare, scan


@lru_cache(maxsize=128)
def template(data):
    pieces, _ = scan(data)
    return pieces[0].polygon if len(pieces) == 1 else None


@dataclass
class Row:
    piece: object
    target: str
    cut: str | None
    cut_entity: str | None
    lineage: str | None
    material: str | None
    inherited: str | None
    baseline: bool
    creative: bool
    shared: bool
    reflected: bool
    name: str
    material_name: str
    allowed: tuple
    seam: float = 0.

    @property
    def area(self):
        return self.piece.polygon.area


@dataclass
class Report:
    rows: list
    issues: list
    baseline: str
    seams: float
    unresolved_edges: float
    baseline_ids: frozenset

    @property
    def glass(self):
        return [row for row in self.rows if not row.piece.candidate]

    @property
    def counts(self):
        rows = self.glass
        return dict(
            leaves=len(rows),
            area=sum(row.area for row in rows),
            cuts=len({row.cut_entity for row in rows if row.cut}),
            components=len({(row.cut_entity, row.material) for row in rows if row.cut and row.material}),
            pending=sum(row.cut is None for row in rows),
            manufacturing=sum(row.baseline for row in rows),
            creative=sum(row.creative for row in rows),
            shared=sum(row.shared for row in rows),
            new_cuts=len({row.cut_entity for row in rows if row.cut and not row.baseline}),
            seams=self.seams,
            unknown_edges=self.unresolved_edges,
        )

    def totals(self):
        demand, areas = Counter(), Counter()
        for row in self.glass:
            if row.material:
                demand[row.material_name] += 1
                areas[row.material_name] += row.area
        return [(name, demand[name], areas[name]) for name in sorted(demand)]

    def csv(self, path, draft, revision="draft"):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(("draft", "revision", "occurrence_id", "editor_id", "cut_revision_id",
                         "cut_name", "material_id", "material_name", "quantity", "area_mm2",
                         "seam_mm", "baseline_match", "creative_match", "cross_design_match"))
        for row in self.glass:
            writer.writerow((draft, revision, row.piece.occurrence, row.piece.xml_id, row.cut or "", row.name,
                             row.material or "", row.material_name, 1, f"{row.area:.6f}", f"{row.seam:.6f}",
                             int(row.baseline), int(row.creative), int(row.shared)))
        write_copy(path, stream.getvalue().encode("utf-8-sig"))


def material_reason(material, allowed, piece, *, mirrored=None):
    if not material:
        return "Choose an approved material"
    reflected = piece.reflected if mirrored is None else mirrored
    problems = []
    if allowed is not None and material["id"] not in allowed:
        problems.append("material is outside the allowed set")
    if reflected and (not material["mirror"] or material["face"] == "front"):
        problems.append("material disallows a mirrored or rear face")
    rule = material["rotation"]
    if rule != "any":
        if piece.sheet_rotation is None:
            problems.append("confirm sheet orientation for this material")
        else:
            try:
                allowed_angles = [float(angle) % 360 for angle in rule.split(",")]
            except ValueError:
                problems.append("sheet orientation rule is unresolved")
            else:
                angle = piece.sheet_rotation % 360
                if not any(abs((angle - option + 180) % 360 - 180) < .01 for option in allowed_angles):
                    problems.append(f"sheet orientation {angle:g}° is outside the allowed angles")
    return "; ".join(problems)


def analyze(store, data, draft, *, suggestions=True):
    draft_row = store.one("SELECT * FROM draft WHERE id=?", (draft,))
    baseline = store.one("SELECT * FROM baseline WHERE id=?", (draft_row["baseline"],))
    baseline_ids = frozenset(item[0] for item in store.rows(
        "SELECT revision FROM baseline_member WHERE baseline=?", (baseline["id"],)
    ))
    cut_assets = store.assets("cut", include_hidden=True)
    cuts = {row["id"]: row for row in cut_assets}
    enabled = {row["id"] for row in store.assets("cut")}
    shapes = {cuts[cut]["lineage"] for cut in baseline_ids}
    materials = {row["id"]: row for row in store.rows("SELECT * FROM material")}
    allowed = {}
    for item in store.rows("SELECT * FROM allowed"):
        allowed.setdefault(item["revision"], []).append(item["material"])
    slot_defaults = {(row["revision"], row["id"]): row["material"] for row in store.rows("SELECT * FROM slot")}
    slot_allowed = {}
    for item in store.rows("SELECT * FROM slot_allowed"):
        slot_allowed.setdefault((item["revision"], item["slot"]), set()).add(item["material"])
    shared_ids = {row[0] for row in store.rows(
        """WITH RECURSIVE other(id) AS (
           SELECT r.id FROM baseline_design b JOIN revision r ON b.revision=r.id
           WHERE b.baseline=? AND r.entity IS NOT ?
           UNION SELECT child FROM dependency JOIN other ON owner=other.id
        ) SELECT other.id FROM other JOIN revision r ON r.id=other.id
        JOIN entity e ON e.id=r.entity WHERE e.kind='cut'""", (baseline["id"], draft_row["entity"]),
    )}
    colourways = {(row["id"], row["slot"]): (row["revision"], row["material"])
                  for row in store.rows(
                      "SELECT c.id,c.revision,s.slot,s.material FROM colourway c JOIN colourway_slot s ON s.colourway=c.id")}
    from .geometry import meta, parse_svg
    root = parse_svg(data)
    occurrence_colourways = {node.get(meta("occ")): node.get(meta("colourway"))
                            for node in root.iter() if node.get(meta("colourway"))}
    # Older imported designs may not have pinned cuts. Resolve their contours by
    # geometry as well, without comparing filenames or nominal dimensions.
    shared_geometry = []
    for other in store.rows(
        """SELECT r.data FROM baseline_design b JOIN revision r ON b.revision=r.id
           WHERE b.baseline=? AND r.entity IS NOT ?""", (baseline["id"], draft_row["entity"]),
    ):
        shared_geometry.extend(p.local for p in scan(other["data"])[0] if not p.source)
    pieces, issues = scan(data)
    counts = Counter(piece.occurrence or piece.xml_id for piece in pieces)
    rows = []

    @lru_cache(maxsize=1024)
    def distance(piece_wkb, candidate, normalized=False, permit_mirror=True):
        from shapely import from_wkb
        polygon = template(cuts[candidate]["data"])
        if polygon is None:
            return math.inf
        return compare(from_wkb(piece_wkb), polygon, mirror=permit_mirror and bool(cuts[candidate]["mirror"]),
                       normalized=normalized)

    for piece in pieces:
        target = piece.occurrence or piece.xml_id
        ids = (target,)
        pin = cuts.get(piece.source)
        candidates = [key for key in cuts if key in enabled or key in baseline_ids or key == piece.source]
        matches, near = [], []
        if not piece.deformed and not piece.candidate:
            for key in candidates:
                if piece.reflected and not cuts[key]["mirror"]:
                    continue
                deviation = distance(piece.local.wkb, key)
                if deviation <= EXACT:
                    matches.append(key)
                elif deviation <= NEAR:
                    near.append((deviation, key))
        if pin and piece.source in matches:
            cut = piece.source
        elif matches and len({cuts[key]["entity"] for key in matches}) == 1 and not pin:
            cut = matches[0]
        else:
            cut = None
        if counts[target] != 1:
            cut = None
        lineage = cuts[cut]["lineage"] if cut else None
        if lineage is None and not piece.deformed:
            related = {cuts[key]["lineage"] for key in candidates if distance(piece.local.wkb, key, True) <= EXACT}
            if len(related) == 1:
                lineage = related.pop()
        if pin and piece.source != cut:
            issues.append(Issue("review", f"{piece.width:.3f} mm wide. Pinned cut expects "
                                f"{pin['width']:.3f} mm. Approve a new cut or restore the contour", ids))
        elif not cut and not piece.candidate:
            reason = "Multiple exact library cuts. Review the identity" if matches else "New or unresolved cut"
            issues.append(Issue("review", f"{reason}. Measured {piece.width:.3f} × {piece.height:.3f} mm", ids))
        if near and suggestions and not cut:
            deviation, key = min(near)
            issues.append(Issue("suggestion", f"{cuts[key]['name']} differs by {deviation:.4f} mm. Review", ids))
        restriction = cut or (piece.source if pin else None)
        eligible = set(allowed.get(restriction, [])) if restriction else set(materials)
        if restriction and not eligible and not cuts[restriction]["material"]:
            # An approved contour can be saved before its first material.
            # Explicit selection is still required and slot rules still apply.
            eligible = set(materials)
        for _, assembly in piece.path:
            slot_rules = slot_allowed.get((assembly, piece.slot))
            if slot_rules is not None:
                eligible &= slot_rules
        inherited = next((value for _, source in reversed(piece.path)
                          if (value := slot_defaults.get((source, piece.slot)))), None)
        for occurrence, revision in reversed(piece.path):
            colorway = occurrence_colourways.get(occurrence)
            rule = colourways.get((colorway, piece.slot))
            if rule and rule[0] == revision:
                inherited = rule[1]
                break
        if not inherited and restriction:
            inherited = cuts[restriction]["material"]
        selected = None if piece.candidate else piece.material or inherited
        material = materials.get(selected)
        reflected = piece.reflected
        if cut and distance(piece.local.wkb, cut, False, False) > EXACT:
            reflected = not reflected
        reason = material_reason(material, eligible, piece, mirrored=reflected)
        if reason:
            issues.append(Issue("error" if selected else "unknown", reason, ids))
        if material and piece.fill.lower() != material["rgb"].lower():
            same_color = [row["name"] for row in materials.values() if row["rgb"].lower() == piece.fill.lower()]
            if same_color and suggestions:
                issues.append(Issue("suggestion", "Fill resembles " + ", ".join(same_color) +
                                    ". Confirm intent in Selection", ids))
        is_baseline = bool(cut and any(distance(piece.local.wkb, key) <= EXACT for key in baseline_ids))
        is_shared = bool(cut and (
            any(distance(piece.local.wkb, key) <= EXACT for key in shared_ids if key in cuts)
            or any(compare(piece.local, shape, mirror=bool(cuts[cut]["mirror"])) <= EXACT
                   for shape in shared_geometry)
        ))
        rows.append(Row(piece, target, cut, cuts[cut]["entity"] if cut else None, lineage,
                        selected if material and not reason else None,
                        inherited, is_baseline, lineage in shapes, is_shared, reflected,
                        cuts[cut]["name"] if cut else ("Stroke-only candidate" if piece.candidate else "Pending cut"),
                        material["name"] if material and not reason else "Unresolved material",
                        tuple(sorted(eligible))))
    clearance = store.one("SELECT clearance FROM profile WHERE id=?", (draft_row["profile"],))[0]
    seams, unresolved = check_edges([row for row in rows if not row.piece.candidate], issues, clearance)
    return Report(rows, issues, baseline["name"], seams, unresolved, baseline_ids)


def check_edges(rows, issues, clearance):
    polygons = [row.piece.polygon for row in rows]
    tree = STRtree(polygons)
    seams = 0.
    known_contact = Counter()
    unresolved = sum(row.piece.polygon.exterior.length for row in rows if row.piece.edges == "unknown")
    for i, first in enumerate(rows):
        polygon = polygons[i]
        neighbors = tree.query(polygon, predicate="dwithin", distance=max(clearance, EXACT))
        for index in neighbors:
            if index <= i:
                continue
            second = rows[index]
            other = polygons[index]
            ids = (first.target, second.target)
            overlap = polygon.intersection(other).area
            if overlap > EXACT**2:
                issues.append(Issue("error", f"Overlapping glass by {overlap:.3f} mm². Inspect fit", ids))
                continue
            distance = polygon.distance(other)
            common = polygon.exterior.intersection(other.exterior).length
            explicit = first.piece.edges == second.piece.edges == "shared"
            if explicit and common > EXACT:
                seams += common
                first.seam += common
                known_contact[i] += common
                known_contact[index] += common
            elif common > EXACT:
                issues.append(Issue("unknown", f"{common:.3f} mm contact has unresolved edge intent", ids))
            if distance + EXACT < clearance:
                issues.append(Issue("error", f"Clearance {distance:.3f} mm. Profile requires {clearance:.3f} mm", ids))
    for index, row in enumerate(rows):
        if row.piece.edges != "shared":
            continue
        expected = sum(LineString(segment).length for segment in row.piece.shared_segments)
        actual = known_contact[index]
        if expected and abs(expected - actual) > EXACT:
            issues.append(Issue("review", f"Shared contact {actual:.3f} mm. Expected {expected:.3f} mm. "
                                "Inspect the unmatched edge", (row.target,)))
            unresolved += max(0., expected - actual)
        elif not actual:
            issues.append(Issue("review", "Expected shared contact is missing. Check edge alignment", (row.target,)))
    return seams, unresolved
