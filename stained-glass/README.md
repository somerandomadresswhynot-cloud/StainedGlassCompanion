# Stained Glass Companion

A local design library and inspector for glass artwork drawn in Inkscape. The companion measures closed contours in millimetres, tracks approved cuts and materials, and keeps draft checkpoints and published revisions in SQLite. Inkscape owns the canvas.

## Install on Windows 11

Use 64-bit Python 3.12 and a local folder on an NTFS drive. Open PowerShell in the folder containing this README. Stock Inkscape 1.5 alpha is the integration target. You can use the saved-file workflow with SVGs from an existing editor.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
.\.venv\Scripts\python.exe -m stainedglass
```

Use `--workspace "C:\path\to\a\new folder"` to keep a disposable workspace separate from your regular app data. The default is the Qt local application data directory for **StainedGlass / Companion**. The workspace contains the catalogue, working copies, private editor profiles and exported drag files. Keep it outside the Git checkout. Use **Drawing → Load examples** for the fictional catalogue and the two reference drawings. If asked to locate the fixture, select `fixtures\demo.sqlite3` with the companion SVG files beside it.

## Try the design loop

1. In **Drawing → Load examples**, open the pair and review **Breakdown**. It has six pieces, two confirmed cuts, three components, 1,800 mm² of net glass and 56 mm of verified shared seam. The frozen W22 baseline matches four placements.
2. In **Selection**, select `pair-2-right` and choose **Material**. Review the proposed change from Lagoon B to Lagoon A. The derived copy has two components. Reset follows the inherited material, and **History → Restore copy** can recover the original override.
3. In **Drawing → Launch isolated Inkscape**, accept installation of the helpers into a private profile and pick your stock Inkscape executable. Save the working drawing in Inkscape. The companion detects complete in-place saves and atomic replacements, including while a connected listener is waiting for fresh readback. **Sync** explicitly selects the saved SVG.
4. For your own artwork, use **New mm drawing** or **Open SVG copy**. Draw a closed path, save it, select it in the companion and use **Save cut**. Closed outlines drawn with only a stroke appear as review candidates. Approving a cut keeps its working SVG appearance, and you can assign glass afterward. You can add materials through **Library → Libraries** and approve choices for a cut. Select multiple pinned pieces and use **Save module**. Right-click a library item to manage its labels, find usage, add it to the collection or archive it.
5. Select a library asset and choose **Insert** to place a true-size group at page coordinates in a separate draft. **Export for import** produces an editable SVG. In Inkscape, choose editable objects if it asks how to import. Drag-out uses the same SVG. If the editor imports a linked image, use Insert or the editable import option and check dimensions after saving.
6. In **History**, save a checkpoint, then use **Publish** with a version label such as `1.4` and a note. Publication creates a revision inside the local library. Use **Compare** to review a draft against a retained item and **Restore copy** to open a new draft from it. **Feedback** captures the context at the time the comment box opened. The redacted timeline export excludes comment text.

The path shown in the freshness label tooltip identifies the current managed SVG. A derived draft has its own working path. Deliberately open that copy in Inkscape to continue drawing. Keep the editor's own Undo for on-canvas edits.

## Try the Windows editor bridge on a copy

Launch a separate private drawing from the companion. Use a single named drawing and tab. Start **Extensions → Stained Glass → Connect drawing**, then try **Sync drawing** while listening. **Piece actions** brings the companion's Selection inspector forward. The helper requires both the session marker and a matching `DOCUMENT_PATH` supplied by Inkscape. A missing or changed path keeps the saved-file workflow available.

If a fresh snapshot and the intended selection are verified, the companion can queue an explicit editor operation. Use the supplied request ID with **Apply pending change** and run **Sync drawing** for confirmation. Use the opt-in Node hover action only on disposable art during testing. Observe Undo, dirty state, export and reversibility before using any live write on artwork you care about. Save from the intended Inkscape tab. Remote save, native selection writes and the Node hover result still require the checks in the verification notes. [Editor contract](docs/inkscape.md) · [Verification](docs/verification.md)

Run the disposable probe from this folder. Replace the executable path with the stock alpha installation on your PC. Each report uses a new filename.

```powershell
$inkscape = "C:\path\to\inkscape.exe"
.\.venv\Scripts\python.exe tools\probe_editor.py --editor "$inkscape" --report "$env:TEMP\glass-cli.json"
.\.venv\Scripts\python.exe tools\probe_editor.py --editor "$inkscape" --launch --seconds 300 --confirm-observations --report "$env:TEMP\glass-listener.json"
```

In the disposable drawing, connect the listener, select and deselect pieces, make an edit, then run **Sync drawing**. Undo and redo the edit with a fresh snapshot after each step. Save the drawing, close it, and reopen that same copy to test reconnecting. Record focus, dirty state and Undo at the prompts. The report records the editor version, supported action information, event counts, verified replies and timings. It excludes artwork, file paths and authentication tokens.

If compatible `gdbus.exe` and `dbus-daemon.exe` are on PATH, the following opt-in commands try automatic unsaved readback on a private bus. Automatic mode needs an enabled `a{ss}` action and a named drawing with a verified listener connection. Start with the probe. Confirm that a settled edit changes the companion without a save or manual Sync, and that using a second tab cannot supply a snapshot for the managed drawing.

```powershell
.\.venv\Scripts\python.exe tools\probe_editor.py --editor "$inkscape" --launch --automatic --seconds 300 --confirm-observations --report "$env:TEMP\glass-automatic.json"
.\.venv\Scripts\python.exe -m stainedglass --workspace "$env:LOCALAPPDATA\StainedGlassAlphaTest" --editor "$inkscape" --automatic-snapshots
```

Native Windows automatic readback is still unverified. If the action is absent, fails, or returns no verified reply, save the drawing in Inkscape. The companion refreshes that saved SVG automatically.

## Recovery and portability

- The companion verifies the managed SVG's document ID and, for a private editor, its session ID. A partial write or mismatched file leaves the prior report visible and blocks writes, publishing and automatic checkpoints. Use **Recover current draft** to open a verified copy, or **Open SVG copy** to import the replacement as a separate draft.
- Automatic checkpoints run every 30 seconds by default and only write changed, verified content. **Drawing → Checkpoint settings** changes the interval and sets optional retention per draft. Zero keeps all automatic checkpoints. Manual checkpoints and published revisions are retained. The status line shows the protected source and last successful checkpoint time.
- With saved-file readback, recovery covers the latest verified save. With connected and verified live readback, it can cover the verified unsaved SVG. Recovering creates a separate draft. If recovery selects an earlier point after finding damage, the companion asks before using it. A saved copy that differs on restart leaves the recovery point available for review.
- **Drawing → Backup workspace** creates a checked SQLite backup including the library, published SVGs and checkpoint SVGs. Save a checkpoint before taking a backup if you want it to include the current capture. Keep a separate copy of active Inkscape files and recovery directories.
- Restore into a fresh local workspace. On reopening, select a checkpoint in History to materialize a new working file.

```powershell
.\.venv\Scripts\python.exe -m stainedglass --workspace "C:\glass\recovered" --restore-backup "C:\glass\backup.sqlite3"
```

- Export CSV from **Breakdown** for quantities and placement-level evidence. Right-click a library item for a JSON bundle containing its verified SVG, pinned dependencies, materials, profiles and comparison baseline. The bundle is for inspection and archive. Use a catalogue backup for workspace restoration.
- To uninstall, close the companion and any isolated editor windows, then remove the local virtual environment. Back up your workspace and copy out any active SVGs or linked drag files before removing workspace data or private profiles. The standard Inkscape profile is separate.

## Verify

```powershell
.\.venv\Scripts\python.exe tools\check_examples.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m stainedglass --workspace "$env:TEMP\glass-smoke" --smoke
```

For an offscreen Qt run, set `$env:QT_QPA_PLATFORM = "offscreen"`. Set `$env:QT_SCALE_FACTOR = "1.5"` to exercise the offscreen layout at 150%. On Linux, use `.venv/bin/python`. Tested versions and the Windows walkthrough are in the verification notes. [Verification](docs/verification.md) · [Acceptance criteria](docs/acceptance.md)
