# Stock Inkscape 1.5 alpha · integration contract

**Evidence, 30 December 2026.** The chosen target is Windows 11 with stock Inkscape 1.5 alpha, tag INKSCAPE_1_5_ALPHA (short commit 5ebced10). Record the exact executable and version actually found. The links below include development source, which can differ from the released binary. This pack has no Windows run results. Do not assume a third-party bridge, D-Bus daemon, Python package or new action is installed.

[alpha release](https://inkscape.org/release/inkscape-1.5alpha/) · [release tag](https://gitlab.com/inkscape/inkscape/-/tags) · [1.5 release notes](https://wiki.inkscape.org/wiki/Release_notes/1.5) · [original asynchronous extension example](https://gitlab.com/inkscape/inkscape/-/merge_requests/6958)

## Adapter and isolation

Expose capabilities independently for launch, live events, reliable selection, snapshot, selection write, group insertion, material change, save, drag and hover. Represent each as unknown, observed available, passed, failed or unavailable. The state seen by the user should distinguish disconnected, on save, live, stale and conflict. The app must remain usable with an unavailable bridge.

1. Launch a managed copy with QProcess, argument vectors and a child-only environment including an isolated INKSCAPE_PROFILE_DIR. Install the app's INX descriptors and helpers only there and before launch. Offer a visible opt-in for setup. Do not change file associations. Retain editor-created recovery data. Stop only processes owned by this session, and never discard unsaved work.
2. Use a versioned working directory under app-local data and an SVG copy with document UUID and working-session marker. Keep the source, master and recovery copies separate. Never rely on the foreground window. One managed document, page and tab in v1. On additional possible targets, changed file identity, Save As, tab switch, missing marker or helper exit, clear selection-dependent actions and rebind from a fresh snapshot. When binding is impossible, offer user-initiated sync from the intended drawing.
3. Proposed transport from helpers to the desktop is QTcpServer on 127.0.0.1 with an OS-assigned port, private random session token and stdlib sockets on the helper end. Pass session information via child environment only. Use bounded length-prefixed UTF-8 JSON, handle short reads, timeouts, payload limits and reconnect. Never expose remote listening, code execution, arbitrary paths, shell commands or secrets in logs. Carry a protocol version, session, document, request ID, operation, base digest and payload. Only allow known operations. Use a dedicated reader, a bounded queue and an explicit stale/resync path on overflow. No slow work in the pipe reader or GUI event loop.
4. Pass immutable snapshots into geometry analysis. Keep long jobs off the UI thread. Serialize mutations. Tag results with document, session, local generation, profile revision and comparison baseline. Reject late results. A local generation orders observations only. Compute a fresh digest over relevant XML, referenced definitions, identities, transforms and style before changing anything.

[QProcess](https://doc.qt.io/qt-6/qprocess.html) · [INKSCAPE_PROFILE_DIR](https://wiki.inkscape.org/wiki/Environment_variables) · [QTcpServer](https://doc.qt.io/qt-6/qtcpserver.html) · [socket guide](https://docs.python.org/3.12/howto/sockets.html) · [random session token](https://docs.python.org/3.12/library/secrets.html)

## Reading without saving

Register Connect drawing as an effect. Test the INX flags `implements-custom-gui="true"` and `pipe-diffs="true"` together. The first flag by itself does not establish asynchronous mode. Read the initial SVG from the supplied file and selected IDs from arguments. Parse the XML event stream on stdin incrementally. Keep stdout empty in the listener. Do not use normal extension output as a continuous write channel. Start manually through Extensions first. Try automatic startup only after a confirmed manual handshake.

| Observed source signal | Handler |
|---|---|
| <code>&lt;event type="updateSelection"&gt;</code> / <code>selObj id</code> | Refresh selection immediately, including empty or multiple selections. Ignore matching echoes from the last selection command. |
| add, delete | Invalidate parent and referencing groups. Reconcile IDs and duplicated placements. |
| attribute_change | Invalidate geometry, style, metadata or dependencies as appropriate. A parent transform affects descendants. |
| order_change, content_change, element_name_change | Update the relevant tree and rescan uncertain dependencies. |
| Missing ID, unexpected payload, lost message or disconnected editor | Stop relying on incremental state. Show last verified time and require a fresh snapshot. |

The observer attaches to Undo transactions. Both Undo and Redo use the normal change formatter in current source. Do not infer direction from old/new values alone or promise events during every mouse movement. Use mutations to invalidate and request one verified snapshot after a settled burst when automatic dispatch is enabled. Unknown records, malformed XML, lost sequences and a listener timeout require authoritative readback. Selection independently updates the companion immediately. The parser fixtures are constructed from source. Check coexistence, focus, selection, Undo and dirty state on the actual Windows editor. Do not mark an inferred draft as a verified backup. Close or rebind on document replacement. Capture anonymized event samples from fixtures only.

[INX descriptors](https://inkscape.gitlab.io/extensions/documentation/authors/inx-overview.html) · [effect flag implementation](https://inkscape.gitlab.io/inkscape/doxygen/extension_2effect_8cpp_source.html) · [observer source](https://inkscape.gitlab.io/inkscape/doxygen/script_8cpp_source.html) · [undo implementation](https://inkscape.gitlab.io/inkscape/doxygen/document-undo_8cpp_source.html)

### Source comparison for PR #1

The observer functions in the alpha tag `5ebced10d5dc94c813b3d715c6d8e157735267eb` matched the inspected development revision `af2b87f5ec933b246a547c01cbe9bc74975c0a75`. Both serialize a succession of `<event type="…">` records and put selection IDs inside `selObj` elements. The `connect` implementation subscribes to the document's Undo observer and the desktop selection, and suppresses selection notification during reconstruction. The commit formatter walks events in chronological order. Its Undo and Redo callbacks both call that same formatter. An add may contain a serialized subtree, and several variants can omit an ID. Selection-only records leave the geometry schedule intact. A versioned snapshot remains authoritative when direction, identity or transaction boundaries are ambiguous. [Tagged observer](https://gitlab.com/inkscape/inkscape/-/blob/INKSCAPE_1_5_ALPHA/src/extension/implementation/script.cpp) · [Compared development observer](https://gitlab.com/inkscape/inkscape/-/blob/af2b87f5ec933b246a547c01cbe9bc74975c0a75/src/extension/implementation/script.cpp)

## Optional control channel

For automatic commands, probe a session-specific D-Bus connection inherited by the managed Inkscape process only. Check for gdbus.exe, a compatible separately installed dbus-daemon.exe and the actual current action groups. Never install system dependencies silently. Query enabled actions and signatures at runtime. If the bus is absent, keep the manual listener and short menu commands. A companion bridge can be implemented locally without MCP or AI.

| Intention | Source-level candidate | Guard |
|---|---|---|
| Call a helper | Registered application effect ID plus .prefs accepting a{ss}. Define an INX request parameter. | Send a request ID only. Fetch the pending typed operation over the session channel. Test because active document resolution and extension concurrency may differ on Windows. |
| Select | Application select-clear then select-by-id, which adds to a selection | Only in an unambiguous session. Confirm resulting object IDs. |
| Save | Window document-save | Only for a verified, named working copy with a unique target. Verify path and content. Prefer manual Ctrl+S when target identity is uncertain. |
| Thumbnail | Command line on an isolated copy | Never invoke a separate CLI process expecting to access unsaved edits in an arbitrary window. |

### Automatic readback and fallback

The alpha registers `<effect-id>.prefs` as a parameterized application action with signature `a{ss}`. It resolves the active desktop at action time. The opt-in companion route queries `org.stainedglass.refresh.prefs` on a private bus owned by that launch. It sends one correlation ID to a read-only helper, which checks the document marker, editor session and the `DOCUMENT_PATH` set by the editor. It returns the SVG through the authenticated loopback bridge and leaves stdout empty. The companion waits for the matching reply, rejects a capture superseded by an edit, and pauses automatic requests after a dispatch failure or missing verified reply. A fresh listener handshake permits a new attempt. The actual alpha's concurrent listener and effect behavior on Windows remains to be verified. [Tagged action registration](https://gitlab.com/inkscape/inkscape/-/blob/INKSCAPE_1_5_ALPHA/src/inkscape-application.cpp) · [Tagged extension environment](https://gitlab.com/inkscape/inkscape/-/blob/INKSCAPE_1_5_ALPHA/src/extension/extension.cpp)

Incremental mutation records alone are insufficient to trust an SVG mirror for this version. Undo/Redo direction and complete mutation targets are unavailable consistently. The companion keeps the last verified live SVG and a separate saved SVG. A complete save can refresh the report while readback is stale or disconnected. An unchanged older disk copy leaves the live capture available. The inspector identifies its displayed source and **Sync** explicitly chooses the saved SVG.

The Apply pending change effect reads its own current input, verifies the session marker, base digest, target occurrence IDs and preconditions, then returns one valid, minimally changed SVG through normal effect output. Use the same helper via Extensions if automatic dispatch is unavailable. Never replace the file behind the editor. Reject stale writes. One logical change must undo in one step. Read back and compare the actual postcondition before recording success. A dispatch is not a confirmation. On timeout, reconcile by operation ID before any retry. Keep an edit journal for crash recovery.

[Inkscape guide](https://wiki.inkscape.org/wiki/DBus) · [old Windows D-Bus issue](https://gitlab.com/inkscape/inkscape/-/work_items/3897) · [Windows-tested 1.4.4 bridge](https://github.com/aravindev/inkscape_mcp) · [GIO activation](https://docs.gtk.org/gio/method.ActionGroup.activate_action.html) · [.prefs action](https://inkscape.gitlab.io/inkscape/doxygen/inkscape-application_8cpp_source.html) · [select-clear then select-by-id](https://inkscape.gitlab.io/inkscape/doxygen/actions-selection_8cpp_source.html) · [document-save](https://inkscape.gitlab.io/inkscape/doxygen/actions-file-window_8cpp_source.html)

## In-editor affordances

Stock first. Check the Node tool's temporary hover colour through inkscape:highlight-color on a disposable copy. Preserve prior values, including inherited or absent ones. Test selected paths, group membership, Undo, export and dirty state. This changes metadata. Do not continuously write it on scans. Only offer an explicit opt-in if reversible. Optional diagnostic copy with a locked, removable layer is allowed if separate from drawing and manufacturing sources. Exclude that layer from all counts.

The object context menu is built in [C++](https://inkscape.gitlab.io/inkscape/doxygen/contextmenu_8cpp_source.html). Standard INX supports an Extensions submenu. No supported way to inject our own stock canvas right-click command has been established. Add the real context menu in the companion and test a Piece actions extension/shortcut opening a Qt popup at the cursor for the current selection. Validate the selection again when applying. Fallback to a visible inspector if focus or popup placement is unreliable. Do not intercept right-click globally.

[The Node tool](https://inkscape.gitlab.io/inkscape/doxygen/node-tool_8cpp_source.html) · [inkscape:highlight-color](https://inkscape.gitlab.io/inkscape/doxygen/attributes_8cpp_source.html) · [the object’s inherited highlight colour](https://inkscape.gitlab.io/inkscape/doxygen/sp-item_8cpp_source.html) · [Qt popup](https://doc.qt.io/qt-6/qmenu.html)

## Drag and saved-file fallback

Create a temporary self-contained SVG with physical width/height and consistent viewBox. Drag it with QDrag and QMimeData.setUrls using a local file URL and copy action. Keep it available for delayed import. Share true-size group construction, styles, scoped IDs and rewritten references with Insert. Detect cancellation or linked-image import. Do not delete a file still referenced by a drawing. Verify editable occurrence identity, dimensions and material on readback. If lossy, disclose that and offer Insert or Export for import.

Watch both file and parent directory, debounce replacement, reattach lost watches, wait for a complete bounded parse and deduplicate digests. Validate the document UUID and expected session on every capture. A missing marker or changed identity enters Conflict and preserves the previous capture. An explicitly imported external SVG receives a new identity. Never discard last good state on partial writes. Explicit Sync in on-save mode means reading the last saved copy. Keep a separate Save as derived draft route and open that copy deliberately.

[QDrag](https://doc.qt.io/qt-6/qdrag.html) · [QMimeData.setUrls](https://doc.qt.io/qt-6/qmimedata.html) · [Qt’s file watcher](https://doc.qt.io/qt-6/qfilesystemwatcher.html) · [Issue 2252](https://gitlab.com/inkscape/inkscape/-/work_items/2252) · [Issue 2417](https://gitlab.com/inkscape/inkscape/-/work_items/2417) · [Optimized SVG issue 436](https://gitlab.com/inkscape/extensions/-/issues/436)
