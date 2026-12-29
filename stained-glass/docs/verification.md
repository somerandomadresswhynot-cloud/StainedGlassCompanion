# Prototype verification

## Environment and results

The automated verification ran on Linux x86-64 with Python 3.12.14, PySide6 6.12.1, pytest 9.2.0, SQLite 3.53.1, Shapely 2.1.2 and GEOS 3.13.1. The available editor was Inkscape 1.4, commit `e7c3feb100` from 2024-10-09. Windows 11 and stock Inkscape 1.5 alpha were unavailable. The locked Windows x64 wheels downloaded successfully for Python 3.12. The app was exercised with Qt's offscreen platform.

| Check | Result |
|---|---|
| Independent fixture checker | Passed. Two SVGs, nine placements and the pair's 4/6 baseline result |
| Dependency consistency | Passed |
| Automated suite | 19 passed |
| Qt launch and interaction | Passed offscreen. Tested at 420 and 740 logical pixels. The suite exercised selection, material changes, a fresh derived draft, publication and restart |
| Isolated Linux Inkscape CLI | Version and saved fixture readback passed. `--query-all` returned five rows. The four extension action IDs and `document-save` were absent from the headless action listing |
| Reference data protection | Passed. The importer reads SQLite in read-only mode. Loading twice retains the edits and record counts |

The pair produced six glass leaves, 1,800 mm² net area, two cuts, three components, 4/6 manufacturing and creative matches, 6/6 cross-design matches and 56 mm of verified shared seam. Scaling the first left wing to 25 mm produced one pending cut and a separate seam discrepancy. Approving W25 produced three cuts, four components, 3/6 manufacturing matches, 4/6 creative matches and two cuts outside the baseline. Reassigning just the second right wing to A reduced the component count to two. Lagoon ribbed was rejected despite sharing A's colour. CSV totals were independently read and checked.

The blank-workspace check registered a freshly drawn 22 mm curved outline, made a module, inserted it twice, applied an override to one leaf and restored a retained version. An interrupted checkpoint transaction recovered the previous complete state. The editor harness tested split fragments, empty selection, edit invalidation, duplicate requests, sequence gaps, wrong document, changed working path, stale digest and guarded hover metadata restoration.

## Editor capabilities

| Capability | Saved-file or local evidence | Windows 11 / Inkscape 1.5 alpha |
|---|---|---|
| Launch | Companion starts offscreen. Linux CLI read the fixture in a private profile | Managed GUI launch and profile isolation untested |
| Live edits and listener | Helper subprocess and framed replay passed | Listener startup, real edit events, Undo/Redo and concurrent effects untested |
| Selection | Qt piece list and simulated selection events, including empty selection, passed | Selection and tab-change readback untested |
| Unsaved snapshot | Authenticated snapshot replay and file binding passed | Snapshot effect, focus, dirty state and Undo preservation untested |
| Selection write | Companion selection works | Native selection write unavailable in the shipped bridge |
| Group insertion | Positioned editable SVG groups and regenerated IDs passed, including a transformed layer | In-editor apply effect and single Undo untested |
| Material change | Reversible local override and guarded effect output passed | Live effect and postcondition in the actual editor untested |
| Save | Saved file readback, atomic replacement and partial-write recovery passed | Save As and wrong-target behavior untested. Companion remote save is unavailable. Use the editor's Save and the companion's Sync |
| Drag | Transfer emits a file URL to a retained true-size SVG. Insert and editable SVG export passed | Editable drop, linked-image outcome and cancelled drop untested |
| Hover | Explicit metadata setting and restoration passed on a disposable DOM | Actual Node highlight, dirty state, Undo and exported artwork untested |
| Piece actions | Companion context menu and Qt inspector route are available | Editor menu focus and handoff untested. Stock canvas right-click injection is outside this build |

The file workflow is the verified route. Guarded live commands require a fresh bound snapshot and an explicit menu effect in the intended tab. The helper rejects an absent or different working path. An invalidation marks readback stale and prompts Sync. No automatic D-Bus dispatch was enabled. The optional native control path remains open pending action signature and target binding checks on Windows. Material and process modelling is for design review. The app reports known contact and clearance, with unresolved fit and grain restrictions requiring review.

## Timings

These are Linux analysis timings from `tools/bench_analysis.py` with five trials per size. A placement here is a Butterfly module with three glass leaves. The timed region covers analysis of the saved snapshot through report construction. It excludes file watching, the quiet interval, Qt painting and editor work.

| Butterfly placements | Leaves | Median | Observed p95 |
|---:|---:|---:|---:|
| 10 | 30 | 16.6 ms | 29.7 ms |
| 100 | 300 | 133.3 ms | 144.6 ms |
| 500 | 1,500 | 555.0 ms | 571.8 ms |

With five samples, the nearest-rank p95 is the slowest observed trial. Real edit-to-visible latency, longest pause, memory and missed editor updates remain unmeasured. The default quiet intervals are 300 ms for checks, 500 ms for metrics, 1 s for duplicate review and 2 s for suggestions. The engine reuses a single analysis job for those views.

## Remaining Windows walkthrough

1. Record the exact executable and version. Using the disposable probe, draw a 22 mm curved wing and test selection, deselection, edits, duplication, Undo twice and Redo. Observe whether Connect drawing and Sync drawing can coexist, and record focus, dirty state and Undo behavior.
2. Save explicitly from the intended tab. Open a second tab and use Save As with the probe copy. Confirm that the original and an unrelated control drawing remain unchanged. Test disconnect, explicit Sync and reconnection.
3. Insert the same module twice in a second drawing. Try the editable import, drag and guarded effect routes separately. Inspect the size, distinct occurrence IDs and material after reopen. Test single-step Undo, a cancelled drag and a linked-image import.
4. Open the real Piece actions effect, then opt in to Node hover on a disposable registered path. Confirm the visible highlight and original metadata after restore. Check export and dirty state before keeping it enabled.
5. Repeat checkpoint, publication, comparison, restore, material override and feedback. Toggle a library and verify pinned references. Confirm recovery after interrupting a checkpoint. Use a workspace with spaces and non-ASCII characters.
6. Inspect ordinary and near-420-pixel widths at native 100% and 150% Windows scaling. Benchmark 10, 100 and 500 module placements in the actual editor. Record trial count, median, p95, longest editor pause, memory and missed updates separately from analysis and quiet intervals.

Use the repository acceptance criteria for detailed expectations and record pass, fail or untested for each Windows capability. [Acceptance criteria](acceptance.md)
