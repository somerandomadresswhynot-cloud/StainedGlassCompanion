# Product and manufacturing rules

## First-use interaction

A glass maker saves useful cuts while drawing, then reuses existing cuts or design ideas. The first intervention should be informative and reversible. Keep supplier, variant, pricing and geometry concepts separate. This is a design library with room for a future production system.

1. Start in a blank workspace or deliberately load the fictional examples. Open a managed copy or create a new mm document. The original stays untouched.
2. Scan the selected paths or current artwork automatically after qualifying edits. Default quiet intervals after the latest relevant change are 300 ms for checks, 500 ms for KPIs, 1 s for duplicates and 2 s for suggestions. Selection updates should feel immediate. Zoom, pan and switching inspector tabs never restart geometry analysis. Reuse one verified capture where possible. These are configurable scheduling targets, not measured latencies.
3. Display candidates with size, status, material and issue. Allow review individually or Approve valid. Exclude unreviewed ambiguities. Scanning by itself never registers, merges, recolours or deletes. A user can save a standalone selection without registering an entire design.
4. Library cards have a generated thumbnail, code, descriptive name, dimensions, source library and status. Search names, codes, category path, tags, material and size. Enable multiple libraries and choose one writable destination. Disable hides candidates and preserves dependencies. Show existing designs and designs usable as modules.
5. On a piece offer Save to library, Save module for multiple members, Assign material, Find compatible pieces, Replace, Where used, Save revision and Restore original. Disable inapplicable actions with reasons. Support companion right-click, keyboard access and a viable editor menu/shortcut route. Drag pieces/modules/designs into Inkscape or use Insert.
6. Keep the current selection and affected pieces linked between inspector, warnings and breakdown. Changes show inherited vs selected values and Reset. Preview substitution and count changes before accepting. Colour plus an icon and a short phrase conveys each warning. Green indicates a verified match, amber a new cut, orange an override, red incompatibility, violet a suggestion and grey uncertainty. Green makes no claim about physical stock.
7. Preserve one editor canvas. No permanent full-size replica. Offer swatches and thumbnails. Live lighting and a finished-panel render may later open on demand. Log feedback from any view with an editable comment, local offset, UTC time, session elapsed time, observed generation, draft, selection, checks, app/editor versions and recent operation IDs. Timestamp on opening the box. Export a redacted local timeline. Never log keys, secrets or unrelated content.

## Identity and persistence

| Concept | Rule |
|---|---|
| Shape | Scale-independent outline lineage. An edited curve creates a local difference. Offer revert, related revision or new shape. |
| Cut or piece | Exact physical contour at a specific size, including holes and handedness when relevant. Width is measured along the saved local reference axis, excluding strokes. |
| Component | A specific cut and actual approved material specification including relevant face, orientation and finish. Supplier offers do not multiply component demand. |
| Assembly | Module and finished design share composition logic. A design can be inserted into another. Pin child revisions, preserve local transforms, reject cycles. |
| Slot | Stable identity of a member inside an assembly, with allowed material set and optional default. |
| Occurrence | Each placement has a distinct UUID. Resolve nested overrides along its placement path. Count every glass leaf once, never its enclosing groups. |
| Family, variant, colourway | A family may contain models of different complexity. Size labels do not imply uniform scaling. A named colourway maps stable slots to materials on a specific revision. |
| Library and collection | A library stores records. A collection groups variants across libraries. Categories and subcategories describe type. Tags allow independent grouping, e.g. character or theme. |
| Revision | An immutable snapshot with pinned geometry, profile, dependencies, author note and readable version label. A draft checkpoint is separately recoverable. |

Use UUIDs independent of editable display names and optional codes. Use versioned XML attributes in a dedicated namespace for document, instance, source revision, slot, role and override references. XML id is an editor handle. Preserve both provenance and the current effective match. New placements get fresh IDs throughout their subtree. Repair duplicate occurrence IDs only via reviewed changes. Flag missing mappings after ungrouping, combining, splitting or lossy export. Keep original SVG and manifest alongside normalized facts.

SQLite is the durable catalogue. Implement migrations, one writer, foreign keys on each connection, uniqueness of version per entity and slot per assembly revision, explicit many-to-many allowed materials and membership records, cycle checks, archive and where-used queries. Reject hard deletion of any referenced entry including references from retained drafts. Keep supplier codes unique within supplier. Avoid one table per UI screen. Fixture SQL is an example interchange format, not the production schema.

Write snapshots atomically, then commit references in one transaction. Journal pending registrations until ID readback confirms them. Keep user workspaces in local app data outside the repository. Include a verified manifest and all pinned dependencies on export. Document backup and restore. Publish v1.4 with notes and a change summary. Restore old revisions into new drafts. Never auto-update existing designs. Unresolved designs may be preserved for design review with issues visible. No production certification.

## Geometry

Support closed SVG paths including straight, quadratic, cubic and arc segments, rectangles, circles, ellipses, polygons and nested groups. Retain analytic source, local coordinates, reference orientation, intentional openings, fill rule and holes. Ignore guides, hidden reference art, diagnostic layers, decoration, text and strokes for cut totals. Surface unsupported clones, live effects, external references, masks, complex clips, invalid rings, disconnected islands or unresolved scale. Preserve unknown content. Do not silently approximate uncertain pieces into a verified match. Reject executable or externally fetching SVG content in previews and bound XML size, entity expansion and recursion.

Resolve root physical size, viewBox, preserveAspectRatio and all ancestor transforms. 96 CSS px = 25.4 mm. Physical size is independent of zoom, screen DPI and rotated bounding boxes. With column vectors and layer mapping L from user units to document mm and desired local-mm pose P, insert via L⁻¹P. Reject singular layers. Apply rotations and translations without changing cut identity. Uniform scaling preserves shape lineage, searches the new size and flags an absent cut. Nonuniform scale, shear or node edits require review. A mirror requires geometric and material permission. Reversing path traversal alone is not a mirror.

For duplicates, shortlist using topology, area, perimeter and orientation-independent dimensions. Compare aligned contours with adaptively flattened curves, sampled boundary discrepancy, holes and symmetric difference. Test cyclic starts, traversal reversal and permitted rigid poses. Verify baked transforms as well as explicit matrices. Keep matching without scaling separate from scale-normalized creative similarity. Tune numerical precision, duplicate review tolerance, production tolerance and clearance separately. Do not collapse near matches transitively. Report measured deviations. A 22.01 mm candidate and 22 mm master require review by default. Limit exact replacement in this release to approved equivalent contours, allowed materials and compatible known edge conditions.

The physical cut is authoritative for pieces. No visible line width changes a stored cut. Preserve separate design intent, cut contours and appearance. Start with copper foil and configurable process assumptions. Model exterior, shared and opening edges independently. Count an internal seam once. If facing edges or profile clearance cannot be established, show the unknown spans. Do not offset existing cuts again. Treat centreline conversion as later work. A slot with the correct width alone does not establish interface compatibility.

## Materials and metrics

Store fictional glass swatches, type, thickness, transmission, texture, permitted face, mirror policy and grain relative to the cut. Support a supplier list and multiple offers for one material. Keep foil and solder profiles separate. Rotation of a whole assembly, rotation on a sheet and preview texture angle are distinct. Selected override takes precedence over colourway, slot default and piece default, subject to allowed set and physical rules. A changed fill suggests candidates and requires confirmation. Show invalid choices and the reason. A single module instance can be recoloured without changing siblings.

Freeze the comparison baseline before a registration session. Record which libraries, designs, revisions, profile and timestamp it uses. Show comparisons against this snapshot separately from current library availability. A new selection of libraries may create a named new baseline. Exclude the current design's own earlier versions from cross-design sharing. Keep every metric traceable to placements.

| Measure | Calculation |
|---|---|
| N | Number of glass leaf occurrences, including known glass with unresolved identity. List unresolved candidates separately. |
| Unique cuts / components | Distinct verified templates / distinct selected component specifications. Show unresolved counts. |
| Creative reuse | Known shape-lineage matches / N. Include scaled versions. |
| Manufacturing reuse | Confirmed cut matches to frozen baseline / N. Report new distinct cuts separately from new placements. |
| Cross-design sharing | Current placements whose cut appears in another included design / N. This measure is directional. |
| Repetition and breakdown | Quantities by cut and selected component, net area minus holes by material, and known internal seam length in mm. |
| Inventory coverage | Unavailable until a stock source exists. Library matches never count as available inventory. |

Show unavailable if denominator is zero. Group material alternatives outside demand totals. Provide CSV with units, source revision, IDs and names. Include a comparison of the current draft versus its last published revision.

## Libraries to evaluate

Candidate baseline Python 3.12, PySide6 6.11.2, SQLite via stdlib, NumPy, Shapely 2.1.2 and an SVG path parser such as svgpathtools. Verify compatible Windows wheels and lock the tested set. Use Inkscape's bundled inkex for helpers. Avoid duplicating Qt or analysis dependencies there. Qt SVG may render a subset. Use an Inkscape-rendered reference for difficult thumbnails. Never derive cut geometry from rendered pixels. If adopting coverage checks, require GEOS 3.12+. Use a conservative journal mode and inspect SQLite runtime before enabling WAL.

[PySide6 6.11.2](https://pypi.org/project/PySide6/6.11.2/) · [Shapely 2.1.2](https://pypi.org/project/shapely/2.1.2/) · [svgpathtools](https://github.com/mathandy/svgpathtools/blob/master/README.md) · [NumPy SVD](https://numpy.org/doc/stable/reference/generated/numpy.linalg.svd.html) · [PyPI inkex](https://pypi.org/project/inkex/)

[SVG coordinate rules](https://www.w3.org/TR/SVG2/coords.html) · [Inkscape units](https://wiki.inkscape.org/wiki/Units_In_Inkscape) · [inkex transform helpers](https://inkscape.gitlab.io/extensions/documentation/source/inkex.elements._base.html) · [Discrete Hausdorff distance](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.hausdorff_distance.html) · [Shapely coverage checks](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.coverage_invalid_edges.html)

[foreign keys](https://sqlite.org/foreignkeys.html) · [online backup](https://www.sqlite.org/backup.html) · [WAL reset bug and fixed releases](https://sqlite.org/wal.html) · [atomic file replacement](https://doc.qt.io/qt-6/qsavefile.html) · [XML handling notes](https://docs.python.org/3/library/xml.html)
