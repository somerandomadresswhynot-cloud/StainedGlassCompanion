# How to tell whether the prototype works

## Inputs and independent oracle

The starter contains seed.sql, demo.sqlite3 and two generated SVG drawings under fixtures. Run python tools/check_examples.py from the root. It rebuilds in a temporary directory, compares both drawings and verifies SQLite integrity, relationships, placement IDs, material quantities and baseline counts. Only an intentional --rebuild overwrites the reference fixtures. The app should read demo.sqlite3 as a reference data source in read-only mode and import into its own isolated workspace. The example checker is not an application test.

The SQL uses readable fixture keys. Each group is a placement of the same three-member Butterfly module. Map its left and right to W22 and its body to BODY. Save default A on both wings, C on the body, and B as an allowed upper-level override of the second butterfly's right wing. Map A to both supplier offers. A and D look identical, but D is thicker and front-only. Preserve module identity across both documents. Preserve a frozen cut baseline containing W22 only even though BODY is now in the catalogue. Use a shape baseline containing wing only. No inventory.

The body touches each wing along a 14 mm straight segment. These straight, zero-gap interfaces are purely geometric test cases. They indicate no actual foil allowance. With those contacts explicitly treated as shared seams, there are 28 mm per butterfly and 56 mm per pair. There are no shared contacts between the two butterflies. For a material profile that requires a positive gap, flag the zero clearance. A test of unknown edge intent should report unresolved lengths.

| Metric | single.svg | pair.svg |
|---|---:|---:|
| Leaf count | 3 | 6 |
| Net area in mm² | 900 | 1,800 |
| Distinct physical templates | 2 | 2 |
| Distinct selected components | 2 | 3 |
| Wing A, wing B, body C | 2, 0, 1 | 3, 1, 2 |
| Cut matches against W22-only baseline | 2/3 | 4/6 |
| New distinct templates against that baseline | 1 | 1 |
| Matches in the other design, by template | 3/3 | 6/6 |

W22 measures 422 mm² and BODY measures 56 mm². These areas are independent of material colour. The synthetic test wings are polygonal to permit independent measurement. The implementation must also pass a freshly drawn curved example with new IDs and unrelated filenames. Compute expected values without consulting stored comparison views in application logic.

## Required automated contract tests

- Use disposable directories and a fresh DB. Run migrations twice, restart persisted state, validate FK constraints, prevent circular assemblies, reject deletion of a referenced cut and restore a backup. Import examples twice without duplicating data.
- Compare the imported pair to the table. Resize only pair-1-left uniformly around its body-side reference point by 25/22. Its local width becomes 25 mm, its shape lineage persists, and its W22 cut match is lost. Until approved report one pending cut, not a confirmed template. After saving W25 there are 3 distinct cuts, 4 components, 3/6 cut matches, 4/6 creative matches and 2 new distinct cuts against baseline. Show any seam mismatch separately. Restore the original and verify counts.
- Change pair-2-right from B to A. Component count falls to 2. Cut count and reuse stay unchanged. Restore B. Try D, which shares A's colour but violates allowed material and mirror rules. No automatic material reassignment. A second supplier never adds a piece.
- Verify a parent rotation, translation and reflected group, nested module, duplicated occurrence IDs, missing metadata, cyclically shifted path start, reversed winding, curve, hole, opening and two different contours of equal width. Width 44 mm with viewBox width 440 and matching aspect ratio maps 220 units to 22 mm. Nested scale 0.5 gives 11 mm. Exercise nonzero viewBox origin, px equivalents, transformed layers and ambiguous percentage sizes.
- Check invalid paths, overlap, empty design, unassigned material, hidden guides, unresolved clone and diagnostic exclusion. A 22.01 mm near-match prompts review. A visually wider stroke must not change the cut. Include a deliberate opening that gets no automatic filler recommendation.
- Use a fake clock for debounce and generation handling. Simulate split XML records, bursts, a lost message, duplicate request, stale result, empty selection, Undo, Redo, wrong document and external file replacement after partial save. Ensure only fresh verified state can be published. Verify feedback points to the state when the box opened.
- Verify CSV totals by reading the exported file. Load a blank workspace, open a real fixture copy in file mode, exercise a material edit, save a derived draft, and restart. Test at least one Qt interaction with a real window, offscreen if necessary. Mark any unavailable platform separately.

## Real Windows walkthrough

Use new copies, an isolated profile and no real designs. Complete what the environment permits. Save results with a pass, fail or untested for EACH capability.

1. Open a blank mm drawing. Draw a closed curved wing, 22 mm wide locally. Select, deselect, change fill, group, duplicate, adjust a node, undo twice and redo. Check selection IDs and current SVG against the companion display before saving. Observe focus, dirty state and Undo history.
2. Test readback while listening. Save via the companion if available. Check the intended path and content. Repeat with another tab open and Save As. Ambiguous operations must pause. Verify an unrelated control drawing is unchanged.
3. Register the wing, approve a material, form a module, then insert twice in a second drawing by both Insert and drag. Confirm scale and relative placement after reopen. Each insertion must undo exactly once. Test cancelled drop, edited styles and unavailable drag fallback.
4. Use a real context menu in the companion. Try editor-triggered actions and opt-in Node hover. Check original metadata, placement ID, document visibility, exported artwork and Undo on enabling and disabling diagnostics. If it fails, leave it off and document why.
5. Disable an enabled library and verify pinned records remain available. Save a checkpoint, publish design v1.4 with a note, alter one instance, compare revisions, then restore as a separate draft. Interrupt a checkpoint in an isolated test workspace and recover the previous complete copy.
6. Disconnect the bridge and verify on-save workflow, explicit Sync and reconnect. Verify a feedback comment and redacted timeline. Inspect UI at 100% and 150% Windows scaling, ordinary and narrow widths, and paths containing spaces and non-ASCII characters.
7. Measure median and p95 time from last edit to visible checks and KPIs, longest editor pause, memory and missed updates for fixture copies with 10, 100 and 500 placements. Include trial count. Distinguish waiting for debounce from processing cost. If there is no real Windows session, supply the probe and walkthrough without inventing values.

## Handoff standard

A complete file workflow with untested live actions is a useful partial result. Say which exact steps need testing. A full live pass requires observed selection, verified unsaved geometry, Undo correctness, no wrong-target changes and safe revert or recovery. Do not claim native right-click support, hover, remote save or true drag import from a replay test.

## PR #1 corrective regression checks

- Replay the tagged alpha event wrappers with byte-by-byte fragmentation, Unicode IDs, empty and repeated selections, and real mutation type names. Confirm selection-only events leave a running report job valid. Reject unsupported, incomplete and oversized records and request full readback.
- Use a controlled clock to send ten edits in a burst and confirm one settled automatic request. A dispatch acknowledgement alone produces no fresh report. A superseded response, a missing event, invalid identity or another draft must leave the last good capture in place. Exercise Undo and Redo via independently verified snapshots. Repeat with a native alpha binary during the Windows walk-through.
- While live or stale, save the managed SVG in place and by atomic replacement. Confirm the file watcher still refreshes the saved state and shows its source. Verify that wrong IDs, missing markers or partial saves cannot write under the original draft. Restore to a separate path and import a foreign replacement only as an explicit new draft.
- Draw a 22 × 10 mm stroke-only rectangle with a 2 mm stroke. Check its 220 mm² candidate area. Review inherited and inline styles, curved paths, compound paths with holes and the diagnostic exclusions. Unregistered stroke-only candidates stay outside manufacturing totals until approved. Completely invisible unregistered objects are excluded. Explicit or registered glass remains identifiable when fill is removed, subject to the existing hidden-art policy.
- Advance a fake clock across the 30-second checkpoint interval. Verify recovery after a material edit, geometry edit, draft switch and normal shutdown. Zoom, pan, selection and unchanged content must leave the checkpoint count unchanged. Try a database failure and a corrupted latest checkpoint. Confirm that recovery specifies the earlier point and opens a separate copy.
