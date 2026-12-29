"""Narrow desktop inspector for the saved-file design loop."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import base64
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

from PySide6.QtCore import (
    QFileSystemWatcher, QMimeData, QProcess, QProcessEnvironment, QRectF,
    QSize, QStandardPaths, Qt, QTimer, QUrl,
)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QDrag, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from . import __version__
from .analysis import analyze, material_reason
from .catalogue import Catalogue, connect, uid
from .design import (
    blank, blank_document, exchange_svg, insertion, module_svg, pin_cut, register_cut, repair_ids,
    selected_nodes, set_edges, set_material, stamp, write_inherited_colour,
)
from .editor import Bridge, CAPABILITIES, FileAdapter, Schedule, isolated_profile, read_svg, write_copy
from .examples import fixture_directory, import_examples
from .geometry import EXACT, INK, compare, meta, parse_svg, safe_editor_copy, scan, svg, xml
from .helpers.wire import digest

ROLE = Qt.ItemDataRole.UserRole
FAILURES = (ValueError, OSError, sqlite3.Error, KeyError, TypeError)


def thumbnail(polygons, color="#597a87"):
    pixmap = QPixmap(48, 40)
    pixmap.fill(QColor("#edf2f3"))
    if not polygons:
        return QIcon(pixmap)
    left = min(p.bounds[0] for p in polygons)
    top = min(p.bounds[1] for p in polygons)
    right = max(p.bounds[2] for p in polygons)
    bottom = max(p.bounds[3] for p in polygons)
    factor = min(38/max(right-left, .001), 30/max(bottom-top, .001))
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for polygon in polygons:
        for boundary in (polygon.exterior, *polygon.interiors):
            x, y = boundary.coords[0]
            path.moveTo(5+(x-left)*factor, 5+(y-top)*factor)
            for x, y in list(boundary.coords)[1:]:
                path.lineTo(5+(x-left)*factor, 5+(y-top)*factor)
            path.closeSubpath()
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillPath(path, QColor(color))
    painter.end()
    return QIcon(pixmap)


class Assets(QListWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setDragEnabled(True)
        self.setIconSize(QSize(48, 40))

    def startDrag(self, actions):
        self.owner.action(self.drag_asset)

    def drag_asset(self):
        revision = self.owner.asset()
        data = self.owner.exchange(revision)
        path = blank_document(self.owner.store.directory / "exchange", data)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.currentItem().icon().pixmap(48, 40))
        result = drag.exec(Qt.DropAction.CopyAction)
        self.owner.notice("Drop cancelled. Import SVG is available." if result == Qt.DropAction.IgnoreAction
                          else "Drop sent. Save and Sync to verify editable glass and dimensions.")


def background_report(directory, data, draft):
    store = Catalogue.__new__(Catalogue)
    store.directory = directory
    store.db = connect(directory / "catalogue.sqlite3")
    try:
        store.db.execute("BEGIN")
        return analyze(store, data, draft)
    finally:
        store.db.close()


class Window(QMainWindow):
    def __init__(self, workspace, editor=None):
        super().__init__()
        self.setWindowTitle("Stained Glass Companion")
        self.resize(420, 730)
        self.setMinimumWidth(360)
        self.store = Catalogue(workspace)
        self.editor = editor
        self.editor_version = "Not observed"
        self.live_changes = {}
        self.capabilities = dict.fromkeys(CAPABILITIES, "unknown")
        self.adapter = self.bridge = self.draft = self.report = self.future = None
        self.ticket = 0
        self.report_key = None
        self.report_ticket = None
        self.started = time.monotonic()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.schedule = Schedule()
        self.ready_views = set()
        self.schedule.intervals = dict(Schedule.intervals)
        for name in self.schedule.intervals:
            stored = self.store.setting("quiet." + name)
            if stored:
                self.schedule.intervals[name] = float(stored)
        self.watch = QFileSystemWatcher(self)
        self.watch.fileChanged.connect(self.saved_event)
        self.watch.directoryChanged.connect(self.saved_event)
        self.file_timer = QTimer(self, singleShot=True, interval=300)
        self.file_timer.timeout.connect(self.sync_file)
        self.tick = QTimer(self, interval=60)
        self.tick.timeout.connect(self.poll)
        self.tick.start()
        self.icons = {}
        self.piece_icons = {}
        self.build()
        self.refresh_assets()
        self.refresh_history()
        current = self.store.setting("last_draft")
        path = self.store.setting("last_file")
        if current and path and Path(path).is_file():
            self.activate(current, Path(path))
        elif current:
            self.notice("Working copy unavailable. Recover a checkpoint from History.")

    def action(self, callback):
        try:
            return callback()
        except FAILURES as error:
            QMessageBox.warning(self, "Action unavailable", str(error))
            return None

    def button(self, label, callback, layout):
        button = QPushButton(label)
        button.clicked.connect(lambda: self.action(callback))
        layout.addWidget(button)
        return button

    def menu_items(self, menu, entries):
        for label, callback in entries:
            action = QAction(label, menu)
            action.triggered.connect(lambda checked=False, func=callback: self.action(func))
            menu.addAction(action)
            if label == "Open SVG copy…":
                action.setShortcut("Ctrl+O")
            elif label == "Sync":
                action.setShortcut("Ctrl+R")

    def build(self):
        root = QWidget()
        body = QVBoxLayout(root)
        body.setContentsMargins(14, 12, 14, 10)
        header = QHBoxLayout()
        self.title = QLabel("No drawing open")
        self.title.setObjectName("title")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.title, 1)
        menu = QToolButton(text="Drawing")
        items = QMenu(menu)
        self.menu_items(items, [
            ("New mm drawing…", self.new_drawing), ("Open SVG copy…", self.open_drawing),
            ("Load examples…", self.load_examples), ("Launch isolated Inkscape…", self.launch_editor),
            ("Editor capabilities", self.show_capabilities), ("Sync", self.manual_sync),
            ("Save as derived draft…", self.save_derived), ("Backup workspace…", self.backup),
            ("Export feedback timeline…", self.feedback_export),
        ])
        menu.setMenu(items)
        menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        header.addWidget(menu)
        body.addLayout(header)
        self.freshness = QLabel("Disconnected  ·  Create or open a drawing")
        self.freshness.setWordWrap(True)
        self.freshness.setObjectName("subtitle")
        body.addWidget(self.freshness)
        controls = QHBoxLayout()
        self.button("Sync", self.manual_sync, controls)
        self.button("Feedback…", self.feedback, controls)
        controls.addStretch(1)
        self.library_status = QLabel()
        controls.addWidget(self.library_status)
        body.addLayout(controls)

        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 1)
        library = self.tab("Library")
        self.search = QLineEdit(placeholderText="Search name, code, material or size")
        self.search.setAccessibleName("Search library")
        self.search.textChanged.connect(self.refresh_assets)
        library.addWidget(self.search)
        filters = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(["All assets", "Cuts", "Modules", "Designs", "Collection"])
        self.kind.currentIndexChanged.connect(self.refresh_assets)
        filters.addWidget(self.kind, 1)
        self.button("Libraries…", self.libraries, filters)
        library.addLayout(filters)
        self.assets = Assets(self)
        self.assets.setAlternatingRowColors(True)
        self.assets.setWordWrap(True)
        self.assets.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.assets.customContextMenuRequested.connect(self.asset_menu)
        library.addWidget(self.assets, 1)
        buttons = QHBoxLayout()
        self.button("Insert…", self.insert, buttons)
        self.button("Export for import…", self.export_asset, buttons)
        library.addLayout(buttons)

        selection = self.tab("Selection")
        self.pieces = QListWidget()
        self.pieces.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.pieces.setAlternatingRowColors(True)
        self.pieces.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pieces.customContextMenuRequested.connect(self.piece_menu)
        self.pieces.itemSelectionChanged.connect(self.selection_info)
        selection.addWidget(self.pieces, 1)
        self.detail = QLabel("Open a saved drawing or create a new one.")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        selection.addWidget(self.detail)
        material = QHBoxLayout()
        self.button("Material…", self.choose_material, material)
        self.button("Reset material", self.reset_material, material)
        selection.addLayout(material)
        register = QHBoxLayout()
        self.button("Save cut…", self.save_cut, register)
        self.button("Save module…", self.save_module, register)
        selection.addLayout(register)

        checks = self.tab("Checks")
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.itemActivated.connect(self.contributors)
        checks.addWidget(self.issues)
        issue_actions = QHBoxLayout()
        self.button("Review piece", lambda: self.contributors(self.issues.currentItem()), issue_actions)
        self.button("Repair duplicate IDs…", self.repair, issue_actions)
        checks.addLayout(issue_actions)

        breakdown = self.tab("Breakdown")
        self.metrics = QListWidget()
        self.metrics.setWordWrap(True)
        self.metrics.itemActivated.connect(self.contributors)
        breakdown.addWidget(self.metrics)
        metrics_actions = QHBoxLayout()
        self.button("Export CSV…", self.export_csv, metrics_actions)
        self.button("Comparison settings…", self.comparison_settings, metrics_actions)
        breakdown.addLayout(metrics_actions)

        history = self.tab("History")
        self.history = QListWidget()
        self.history.setWordWrap(True)
        history.addWidget(self.history)
        history_actions = QHBoxLayout()
        self.button("Checkpoint…", self.checkpoint, history_actions)
        self.button("Publish…", self.publish, history_actions)
        history.addLayout(history_actions)
        compare_actions = QHBoxLayout()
        self.button("Restore copy", self.restore, compare_actions)
        self.button("Compare…", self.compare_history, compare_actions)
        history.addLayout(compare_actions)

        self.status = QLabel("Create a drawing, browse the library or load the fictional examples.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("subtitle")
        body.addWidget(self.status)
        self.setCentralWidget(root)
        self.setStyleSheet("""
            QWidget { font-size: 13px; }
            QMainWindow { background: #f4f7f7; }
            QLabel#title { color: #183740; font-size: 19px; font-weight: 650; }
            QLabel#subtitle { color: #3f5b63; }
            QPushButton, QToolButton {
                padding: 6px 8px; border: 1px solid #a7bdc1; border-radius: 5px;
                background: #ffffff; color: #173c48;
            }
            QPushButton:hover, QToolButton:hover { background: #e1eef0; }
            QPushButton:focus, QToolButton:focus, QLineEdit:focus { border: 2px solid #0e7787; }
            QListWidget { background: white; alternate-background-color: #f0f5f5; }
            QListWidget::item { padding: 5px; }
            QListWidget::item:selected { background: #246978; color: white; }
            QTabBar::tab { padding: 7px 6px; }
        """)

    def tab(self, name):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        self.tabs.addTab(widget, name)
        return layout

    def notice(self, text):
        self.status.setText(text)

    def item(self, target, text, key=None, icon=None):
        item = QListWidgetItem(text)
        item.setData(ROLE, key)
        if icon:
            item.setIcon(icon)
        target.addItem(item)
        return item

    def path_dialog(self, title, extension="svg"):
        path, _ = QFileDialog.getSaveFileName(self, title, "", f"{extension.upper()} (*.{extension})")
        if not path:
            return None
        return Path(path) if Path(path).suffix else Path(path).with_suffix("." + extension)

    def ask(self, title, label, default=""):
        value, ok = QInputDialog.getText(self, title, label, text=default)
        return value.strip() if ok else None

    def confirm(self, title, text):
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def add_draft(self, name, data, baseline=None, entity=None, profile=None):
        with self.store.transaction():
            draft = self.store.open_draft(name, data, baseline, entity, profile)
            path = blank_document(self.store.directory / "working", stamp(data, draft))
        self.activate(draft, path)
        return draft

    def activate(self, draft, path, *, keep_bridge=False):
        if not keep_bridge:
            self.detach()
        self.draft = draft
        self.adapter = FileAdapter(draft, path)
        self.report = None
        self.report_key = None
        self.report_ticket = None
        self.ticket += 1
        self.pieces.clear()
        self.issues.clear()
        self.metrics.clear()
        self.title.setText(self.store.one("SELECT name FROM draft WHERE id=?", (draft,))[0])
        self.store.set_setting("last_draft", draft)
        self.store.set_setting("last_file", str(path))
        self.reattach_watch(reset=True)
        self.sync_file()
        self.refresh_history()

    def detach(self):
        if self.bridge:
            self.bridge.close()
            self.bridge = None

    def reattach_watch(self, reset=False):
        if reset:
            old = self.watch.files() + self.watch.directories()
            if old:
                self.watch.removePaths(old)
        if self.adapter:
            path = str(self.adapter.path)
            directory = str(self.adapter.path.parent)
            if directory not in self.watch.directories():
                self.watch.addPath(directory)
            if path not in self.watch.files() and self.adapter.path.is_file():
                self.watch.addPath(path)

    def saved_event(self, path):
        self.file_timer.start()

    def sync_file(self):
        if not self.adapter:
            return
        self.reattach_watch()
        # A manual effect can provide newer unsaved content than filesystem events.
        if self.bridge and self.adapter.state in {"Live", "Stale"}:
            self.notice("Editor session active. Use Sync drawing in Inkscape for unsaved readback.")
            return
        capture = self.adapter.sync()
        if capture is None:
            self.ticket += 1
            self.notice("Keep the last good report. Save the full SVG, then Sync or restore a checkpoint.")
        elif capture.hash != self.report_key:
            self.queue_report()
        self.update_state()

    def manual_sync(self):
        if not self.adapter:
            raise ValueError("Open a drawing first")
        changed_state = self.adapter.state != "On save"
        self.adapter.state = "On save"
        if self.bridge:
            self.bridge.stale.set()
        self.sync_file()
        if changed_state and self.adapter.state == "On save" and self.report_ticket != self.ticket:
            self.queue_report()
        self.update_state()

    def update_state(self):
        if self.adapter:
            capture = self.adapter.capture
            if capture:
                observed = datetime.fromtimestamp(self.adapter.last_verified).strftime("%H:%M:%S")
                detail = f"capture {capture.generation} · verified {observed}"
            else:
                detail = "waiting for a complete drawing"
            self.freshness.setText(f"{self.adapter.state}  ·  {detail}")
            self.freshness.setToolTip(str(self.adapter.path))

    def queue_report(self):
        self.ticket += 1
        self.schedule.invalidate()
        self.ready_views.clear()
        self.notice("Checking the drawing…")

    def poll(self):
        if self.bridge:
            self.poll_bridge()
        if self.future and self.future.done():
            job, token, key = self.future, self.future_ticket, self.future_key
            self.future = None
            try:
                report = job.result()
            except FAILURES as error:
                self.notice(f"Analysis failed. {error}")
            else:
                if token == self.ticket and self.adapter and self.adapter.state in {"On save", "Live"}:
                    self.show_report(report, key)
        ready = self.schedule.due()
        self.ready_views.update(ready)
        if (self.report and self.adapter and self.report_key == self.adapter.capture.hash
                and self.adapter.state in {"On save", "Live"}
                and {"kpis", "suggestions", "duplicates"}.intersection(ready)):
            self.show_report_details(self.report)
        if "checks" in ready and self.adapter and self.adapter.capture:
            if self.future:
                self.schedule.pending["checks"] = time.monotonic() + .06
            elif self.adapter.state in {"On save", "Live"}:
                capture = self.adapter.capture
                self.future_ticket, self.future_key = self.ticket, capture.hash
                self.future = self.pool.submit(background_report, self.store.directory, capture.data, self.draft)

    def poll_bridge(self):
        import queue

        if self.bridge.stale.is_set() and self.adapter.state == "Live":
            self.adapter.state = "Stale"
            self.ticket += 1
        while True:
            try:
                event = self.bridge.events.get_nowait()
            except queue.Empty:
                break
            op = event["op"]
            if op in {"snapshot", "piece_actions"}:
                try:
                    data, ids = self.bridge.snapshot(event)
                except FAILURES:
                    self.adapter.state = "Conflict"
                    self.ticket += 1
                    continue
                self.bridge.stale.clear()
                self.confirm_editor_change(data)
                self.adapter.observe(data)
                self.adapter.state = "Live"
                self.capabilities["Unsaved snapshot"] = "observed available"
                self.editor_selection = tuple(ids)
                self.queue_report()
                if op == "piece_actions":
                    self.tabs.setCurrentIndex(1)
                    self.showNormal()
                    self.raise_()
                    self.activateWindow()
            elif op == "invalidate":
                self.capabilities["Live events"] = "observed available"
                self.adapter.state = "Stale"
                self.ticket += 1
                self.select_editor_ids(())
                self.notice("Use Inkscape Extensions → Stained Glass → Sync drawing for verified readback.")
            elif op == "selection" and self.adapter.state == "Live":
                self.capabilities["Selection"] = "observed available"
                self.select_editor_ids(event["payload"])
        self.update_state()

    def select_editor_ids(self, ids):
        selected = {row.target for row in self.report.rows if row.piece.xml_id in ids} if self.report else set()
        self.select_targets(selected, jump=False)

    def new_drawing(self):
        name = self.ask("New mm drawing", "Drawing name", "Untitled glass design")
        if name:
            self.add_draft(name, xml(blank()))

    def open_drawing(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open SVG copy", "", "SVG files (*.svg)")
        if path:
            self.add_draft(Path(path).stem, read_svg(path))

    def load_examples(self):
        location = fixture_directory()
        if location is None:
            path, _ = QFileDialog.getOpenFileName(self, "Find demo.sqlite3", "", "SQLite (*.sqlite3)")
            if not path:
                return
            location = Path(path).parent
        if not self.confirm("Load examples", "Add fictional glass, cuts, the Butterfly module and two draft drawings?"):
            return
        _, pair = import_examples(self.store, location)
        self.open_checkpoint(pair)
        self.refresh_assets()

    def open_checkpoint(self, draft):
        data = self.store.recover(draft)["data"]
        path = blank_document(self.store.directory / "working", stamp(data, draft))
        self.activate(draft, path)

    def verified(self, require_report=False):
        if not self.adapter or not self.adapter.capture:
            raise ValueError("Open and Sync a complete drawing first")
        if self.adapter.state in {"Conflict", "Stale"} or self.file_timer.isActive():
            raise ValueError("Sync the intended drawing before continuing")
        if self.adapter.state == "On save":
            current = self.adapter.sync()
            if current is None:
                self.update_state()
                raise ValueError("The intended file is incomplete or unavailable")
            if current.hash != self.report_key:
                self.queue_report()
        if require_report and (not self.report or self.report_key != self.adapter.capture.hash
                               or self.report_ticket != self.ticket):
            raise ValueError("Wait for the current checks to finish")
        return self.adapter.capture.data

    def derive(self, data, note, *, verify_base=None):
        if verify_base is not None and self.verified() != verify_base:
            raise ValueError("Drawing changed during review. Sync and try again.")
        draft = self.store.one("SELECT * FROM draft WHERE id=?", (self.draft,))
        modified = self.add_draft(draft["name"], data, draft["baseline"], draft["entity"], draft["profile"])
        self.store.operation(note, modified)
        self.notice("Derived copy saved. Open it in isolated Inkscape from the Drawing menu.")

    def save_derived(self):
        data = self.verified()
        path = self.path_dialog("Save separately named SVG")
        if path:
            write_copy(path, data)
            self.notice("Copy saved. Open it deliberately to continue editing.")

    def launch_editor(self):
        data = self.verified()
        safe_editor_copy(parse_svg(data))
        if not self.confirm("Isolated Inkscape",
                            "Install the Stained Glass extensions into a new private profile and open a working copy?"):
            return
        if not self.editor:
            executable, _ = QFileDialog.getOpenFileName(self, "Choose stock Inkscape executable")
            if not executable:
                return
            self.editor = executable
        session = uid()
        profile = isolated_profile(self.store.directory / "editor" / session / "profile")
        path = blank_document(self.store.directory / "editor" / session, stamp(data, self.draft, session))
        self.detach()
        bridge = Bridge(session, self.draft)
        process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("INKSCAPE_PROFILE_DIR", str(profile))
        environment.insert("SG_WORKING", str(path.resolve()))
        for name, value in bridge.environment().items():
            environment.insert(name, value)
        process.setProcessEnvironment(environment)
        process.setProgram(self.editor)
        tag = session.replace("-", "")
        process.setArguments([f"--app-id-tag=sg{tag}", str(path)])
        success, _ = process.startDetached()
        process.deleteLater()
        if not success:
            bridge.close()
            self.capabilities["Launch"] = "failed"
            raise ValueError("Inkscape did not start. Choose an installed executable.")
        self.bridge = bridge
        self.editor_selection = ()
        version_probe = QProcess(self)
        version_probe.setProcessEnvironment(environment)
        version_probe.finished.connect(lambda *_: self.record_editor_version(version_probe))
        version_probe.start(self.editor, ["--version"])
        self.capabilities["Launch"] = "observed available"
        self.activate(self.draft, path, keep_bridge=True)
        self.notice("Use the private drawing. Save to update this inspector or choose Sync drawing in Extensions.")

    def record_editor_version(self, process):
        version = bytes(process.readAllStandardOutput()).decode(errors="replace").strip()
        if version.startswith("Inkscape "):
            self.editor_version = version[:160]
        process.deleteLater()

    def show_capabilities(self):
        text = "\n".join(f"{name} · {state}" for name, state in self.capabilities.items())
        QMessageBox.information(self, "Editor capabilities", text +
                                "\n\nSaved-file workflow is available. Use one tab in the private session.")

    def show_report(self, report, key):
        self.report, self.report_key, self.report_ticket = report, key, self.ticket
        selected = {item.data(ROLE) for item in self.pieces.selectedItems()}
        self.pieces.blockSignals(True)
        self.pieces.clear()
        for row in report.rows:
            override = " · override" if row.piece.material else ""
            name = f"{row.name} · {row.piece.width:.2f} mm\n{row.piece.xml_id or 'New path'} · {row.material_name}{override}"
            icon_key = (row.piece.local.wkb, row.piece.fill)
            if icon_key not in self.piece_icons:
                if len(self.piece_icons) >= 128:
                    self.piece_icons.clear()
                self.piece_icons[icon_key] = thumbnail([row.piece.local], row.piece.fill)
            item = self.item(self.pieces, name, row.target, self.piece_icons[icon_key])
            item.setSelected(row.target in selected)
        self.pieces.blockSignals(False)
        if self.adapter.state == "Live":
            self.select_editor_ids(self.editor_selection)
        self.show_report_details(report)
        self.selection_info()
        self.notice("Checks updated. Double-click a warning or total to inspect its pieces.")

    def show_report_details(self, report):
        self.issues.clear()
        icons = {"error": "✕", "review": "△", "suggestion": "◇", "unknown": "○"}
        for issue in report.issues:
            if issue.level == "suggestion" and "suggestions" not in self.ready_views:
                continue
            if issue.text.startswith("Multiple exact") and "duplicates" not in self.ready_views:
                continue
            entry = self.item(self.issues, f"{icons[issue.level]} {issue.text}", issue.ids)
            entry.setToolTip(issue.text)
            entry.setForeground(QColor({"error": "#a52e37", "review": "#855800",
                                        "suggestion": "#6845a2", "unknown": "#526166"}[issue.level]))
        if not report.issues:
            self.item(self.issues, "✓ No issues in measured pieces" if report.rows else "Draw closed glass paths to begin")
        self.metrics.clear()
        if "kpis" not in self.ready_views:
            self.item(self.metrics, "Waiting for the drawing to settle")
            return
        counts = report.counts
        n = counts["leaves"]
        all_ids = [row.target for row in report.rows]
        self.item(self.metrics, f"{report.baseline}\nFrozen comparison baseline")
        self.item(self.metrics, f"{n} glass pieces · {counts['area']:,.2f} mm²", all_ids)
        self.item(self.metrics, f"{counts['cuts']} confirmed cuts · {counts['pending']} pending",
                  [row.target for row in report.rows if row.cut is None])
        self.item(self.metrics, f"{counts['components']} selected components",
                  [row.target for row in report.rows if row.material and row.cut])
        for key_name, label, field in (("manufacturing", "Manufacturing reuse", "baseline"),
                                       ("creative", "Creative reuse", "creative"),
                                       ("shared", "Cross-design sharing", "shared")):
            value = f"{counts[key_name]}/{n}" if n else "Unavailable"
            self.item(self.metrics, f"{label} · {value}", [row.target for row in report.rows if getattr(row, field)])
        self.item(self.metrics, f"{counts['new_cuts']} new distinct cuts against baseline",
                  [row.target for row in report.rows if row.cut and not row.baseline])
        self.item(self.metrics, f"{report.seams:.2f} mm verified seam · {report.unresolved_edges:.2f} mm unknown edge",
                  [row.target for row in report.rows if row.seam or row.piece.edges == "unknown"])
        for name, quantity, area in report.totals():
            self.item(self.metrics, f"{name} · {quantity} pieces · {area:.2f} mm²",
                      [row.target for row in report.rows if row.material_name == name])
        self.item(self.metrics, "Inventory coverage · unavailable")

    def selected_rows(self, single=False):
        self.verified(require_report=True)
        targets = {item.data(ROLE) for item in self.pieces.selectedItems()}
        rows = [row for row in self.report.rows if row.target in targets]
        if not rows or (single and len(rows) != 1):
            raise ValueError("Select one glass piece" if single else "Select glass pieces first")
        return rows

    def selection_info(self):
        targets = {item.data(ROLE) for item in self.pieces.selectedItems()}
        rows = [row for row in self.report.rows if row.target in targets] if self.report else []
        if len(rows) == 1:
            row = rows[0]
            inherited = self.store.one("SELECT name FROM material WHERE id=?", (row.inherited,))
            default = inherited[0] if inherited else "Unassigned"
            self.detail.setText(f"{row.piece.width:.3f} × {row.piece.height:.3f} mm · {row.area:.2f} mm²\n"
                                f"Inherited {default} · Selected {row.material_name}")
        else:
            self.detail.setText(f"{len(rows)} pieces selected" if rows else "Select a piece to inspect its cut and material.")

    def select_targets(self, targets, *, jump=True):
        for index in range(self.pieces.count()):
            item = self.pieces.item(index)
            item.setSelected(item.data(ROLE) in targets)
        if jump:
            self.tabs.setCurrentIndex(1)
            if self.pieces.selectedItems():
                self.pieces.scrollToItem(self.pieces.selectedItems()[0])
                self.pieces.setFocus()

    def contributors(self, item):
        if item and item.data(ROLE):
            self.select_targets(item.data(ROLE))

    def piece_menu(self, position):
        if not self.pieces.selectedItems():
            return
        menu = QMenu(self)
        self.menu_items(menu, [
            ("Save cut to library…", self.save_cut), ("Save module…", self.save_module),
            ("Assign material…", self.choose_material), ("Reset material", self.reset_material),
            ("Queue editor material…", lambda: self.choose_material(live=True)),
            ("Queue Node hover…", lambda: self.queue_hover(False)),
            ("Restore Node hover…", lambda: self.queue_hover(True)),
            ("Find compatible cuts…", self.compatible), ("Set edge intent…", self.edge_intent),
            ("Set sheet orientation…", self.sheet_orientation),
            ("Where used", self.piece_usage), ("Checkpoint…", self.checkpoint),
            ("Restore original piece…", self.restore_piece),
        ])
        menu.exec(self.pieces.viewport().mapToGlobal(position))

    def choose_material(self, live=False):
        row, = self.selected_rows(single=True)
        before = self.verified()
        all_materials = self.store.rows("SELECT * FROM material ORDER BY name")
        if not all_materials:
            if self.confirm("No materials", "Add a material to the catalogue?"):
                self.add_material()
            return
        reasons = [material_reason(item, row.allowed, row.piece, mirrored=row.reflected) for item in all_materials]
        options = [f"{item['name']} · {item['thickness']:g} mm · {reason or 'Allowed'}"
                   for item, reason in zip(all_materials, reasons)]
        text, ok = QInputDialog.getItem(self, "Assign material", "Material for this occurrence", options, editable=False)
        if not ok:
            return
        index = options.index(text)
        if reasons[index]:
            raise ValueError(reasons[index])
        material = all_materials[index]
        if live:
            self.queue_live({"op": "material", "occ": row.target, "material": material["id"],
                             "fill": material["rgb"]}, "Material change", row)
            return
        data = set_material(before, row.target, material)
        after = analyze(self.store, data, self.draft)
        if self.confirm("Review material override",
                        f"{row.material_name} → {material['name']}\n"
                        f"Selected components {self.report.counts['components']} → {after.counts['components']}\n"
                        "Save a derived copy with this override?"):
            self.derive(data, "Material override", verify_base=before)

    def reset_material(self):
        row, = self.selected_rows(single=True)
        before = self.verified()
        material = self.store.one("SELECT * FROM material WHERE id=?", (row.inherited,))
        self.derive(write_inherited_colour(before, row.target, material), "Reset material", verify_base=before)

    def piece_usage(self):
        row, = self.selected_rows(single=True)
        if not row.cut:
            raise ValueError("Approve a cut to inspect catalogue usage")
        self.usage(row.cut)

    def usage(self, revision):
        QMessageBox.information(self, "Where used", self.store.revision_usage(revision) or "No retained placements")

    def queue_live(self, command, capability, row=None):
        if not self.bridge or self.adapter.state != "Live" or self.bridge.stale.is_set():
            raise ValueError("Use the private editor's Sync drawing effect first, or save a derived copy")
        data = self.verified(require_report=True)
        if row and (not row.piece.occurrence or row.piece.xml_id not in self.editor_selection):
            raise ValueError("Select the same registered piece in the private editor and Sync drawing")
        if any(change["expires"] > time.monotonic() for change in self.live_changes.values()):
            raise ValueError("One editor operation is pending. Sync readback before another operation")
        if not self.confirm("Queue editor operation",
                            f"{capability} in the private working drawing. Apply using the Extensions menu "
                            "in the intended tab, then run Sync drawing to verify. Continue?"):
            return
        if self.verified(require_report=True) != data:
            raise ValueError("Snapshot changed before dispatch")
        request = self.store.operation(capability, self.draft, "pending")
        command.update(request=request, base=digest(data), expires=time.monotonic()+90, capability=capability)
        with self.bridge.lock:
            self.bridge.pending[request] = command
        self.live_changes[request] = command
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Apply pending change")
        dialog.setLabelText("Copy this request ID into the editor effect, then Sync drawing")
        dialog.setTextValue(request)
        dialog.exec()

    def queue_hover(self, restore):
        row, = self.selected_rows(single=True)
        command = {"op": "restore_hover" if restore else "hover", "occ": row.target, "color": "#da540b"}
        self.queue_live(command, "Node hover", row)

    def confirm_editor_change(self, data):
        root = parse_svg(data)
        request = root.get(meta("operation"))
        command = self.live_changes.get(request)
        if not command:
            return
        matches = [node for node in root.iter() if node.get(meta("occ")) == command["occ"]]
        if len(matches) != 1:
            return
        node, = matches
        op = command["op"]
        verified = (
            op == "material" and node.get(meta("material")) == command["material"]
            and node.get("fill") == command["fill"]
            or op == "insert" and node.tag == svg("g") and bool(len(node))
            or op == "hover" and node.get(f"{{{INK}}}highlight-color") == command["color"]
            or op == "restore_hover" and meta("previous-highlight") not in node.attrib
        )
        if verified:
            self.store.db.execute("UPDATE operation SET state='confirmed' WHERE id=?", (request,))
            self.capabilities[command["capability"]] = "observed available"
            self.live_changes.pop(request)

    def restore_piece(self):
        row, = self.selected_rows(single=True)
        before = self.verified()
        from copy import deepcopy
        origins = self.store.rows(
            """SELECT c.data FROM checkpoint c JOIN draft d ON c.draft=d.id
            WHERE d.baseline=(SELECT baseline FROM draft WHERE id=?) ORDER BY c.rowid""", (self.draft,),
        )
        root = parse_svg(before)
        current, = selected_nodes(root, [row.target])
        for origin in origins:
            old = parse_svg(origin["data"])
            try:
                previous, = selected_nodes(old, [row.target])
                break
            except ValueError:
                continue
        else:
            raise ValueError("No source checkpoint for this piece. Restore a full checkpoint in History.")
        parent = next(node for node in root.iter() if current in list(node))
        previous_parent = next(node for node in old.iter() if previous in list(node))
        if parent.get("id") != previous_parent.get("id") or parent.get("transform") != previous_parent.get("transform"):
            raise ValueError("Parent frame changed. Restore the full checkpoint from History")
        if self.confirm("Restore piece", "Use the original contour and material in a separate draft?"):
            index = list(parent).index(current)
            parent.remove(current)
            parent.insert(index, deepcopy(previous))
            self.derive(xml(root), "Restored occurrence", verify_base=before)

    def save_cut(self):
        row, = self.selected_rows(single=True)
        before = self.verified()
        if row.cut:
            existing = self.store.one("SELECT name FROM entity JOIN revision ON entity.id=revision.entity "
                                      "WHERE revision.id=?", (row.cut,))[0]
            if self.confirm("Exact cut available", f"Pin {existing} for this occurrence?"):
                self.derive(pin_cut(before, row.target, row.cut, row.piece.material or None),
                            "Pinned existing cut", verify_base=before)
            return
        name = self.ask("Save new cut", "Descriptive name")
        if not name:
            return
        code = self.ask("Save new cut", "Optional code")
        if code is None or self.verified() != before:
            return
        mirror = self.confirm("Mirror permission", "Allow mirrored geometry when the glass also permits it?")
        # Preserve existing applicable material restrictions on a related cut.
        initial = row.allowed if row.piece.source else ((row.material,) if row.material else ())
        restrictions = self.approve_materials(initial)
        if restrictions is None:
            return
        if self.verified(require_report=True) != before:
            raise ValueError("The drawing changed during cut review")
        prior = self.store.one("SELECT * FROM draft WHERE id=?", (self.draft,))
        with self.store.transaction():
            cut = register_cut(self.store, row, name, code, mirror=mirror, allowed=restrictions)
            data = pin_cut(before, row.target, cut, row.piece.material or None)
            draft = self.store.open_draft(prior["name"], data, prior["baseline"],
                                          prior["entity"], prior["profile"])
            request = self.store.operation("Registered cut", draft, "pending")
            working = stamp(data, draft)
            path = blank_document(self.store.directory / "working", working)
            if read_svg(path) != working:
                raise ValueError("Registration copy failed readback")
            self.store.db.execute("UPDATE operation SET state='confirmed' WHERE id=?", (request,))
        self.activate(draft, path)
        self.refresh_assets()

    def save_module(self):
        rows = self.selected_rows()
        before = self.verified()
        if len(rows) < 2 or any(not row.cut for row in rows):
            raise ValueError("Select two or more pieces with confirmed cuts")
        name = self.ask("Save module", "Module name")
        if not name:
            return
        prepared = before
        for row in rows:
            prepared = pin_cut(prepared, row.target, row.cut, row.piece.material or None)
        # Newly stamped XML IDs still identify the selected piece by occurrence.
        interim = analyze(self.store, prepared, self.draft)
        selected_xml = {row.piece.xml_id for row in rows}
        selected_occ = {row.target for row in rows}
        new_targets = [row.target for row in interim.rows if row.piece.xml_id in selected_xml
                       or row.target in selected_occ]
        data = module_svg(prepared, new_targets)
        with self.store.transaction():
            self.store.revision(self.store.entity("module", name), "1.0", data, "Registered module")
        self.refresh_assets()
        self.notice("Module saved. Select it in Library to insert it into a new drawing.")

    def compatible(self):
        row, = self.selected_rows(single=True)
        before = self.verified()
        options = {}
        for revision in self.store.assets("cut"):
            pieces, _ = scan(revision["data"])
            if len(pieces) != 1 or compare(row.piece.local, pieces[0].polygon,
                                            mirror=bool(revision["mirror"])) > EXACT:
                continue
            if row.piece.reflected and not revision["mirror"]:
                continue
            allowed = [item[0] for item in self.store.rows(
                "SELECT material FROM allowed WHERE revision=?", (revision["id"],))]
            material = self.store.one("SELECT * FROM material WHERE id=?", (row.material,))
            if material_reason(material, allowed, row.piece, mirrored=row.reflected):
                continue
            options[f"{revision['name']} · v{revision['version']} · {revision['library_name']}"] = revision
        if not options:
            raise ValueError("No exact cut passes current material and mirror restrictions")
        label, ok = QInputDialog.getItem(self, "Compatible cuts", "Approved contour matches",
                                         list(options), editable=False)
        if not ok:
            return
        data = pin_cut(before, row.target, options[label]["id"], row.material)
        preview = analyze(self.store, data, self.draft)
        proposed = next((candidate for candidate in preview.rows
                         if candidate.target == row.target or candidate.piece.xml_id == row.piece.xml_id), None)
        if not proposed or not proposed.material:
            raise ValueError("The replacement does not pass the slot's material and face rules")
        if any(issue.level == "error" and row.target in issue.ids and
               ("Clearance" in issue.text or "Overlapping" in issue.text) for issue in preview.issues):
            raise ValueError("Repair the known clearance or overlap before approving an exact replacement")
        fit = ("Edge clearance requires review." if row.piece.edges == "unknown"
               else "The current contour and measured contact are preserved.")
        if self.confirm("Review replacement",
                        f"{row.name} → {options[label]['name']}\n{fit}\n"
                        f"Confirmed cuts {self.report.counts['cuts']} → {preview.counts['cuts']}\n"
                        "Save in a derived draft?"):
            self.derive(data, "Cut substitution", verify_base=before)

    def sheet_orientation(self):
        row, = self.selected_rows(single=True)
        before = self.verified()
        angle, ok = QInputDialog.getDouble(self, "Sheet orientation", "Cut angle on the sheet in degrees",
                                          row.piece.sheet_rotation or 0., 0., 359.99, 2)
        if ok:
            root = parse_svg(before)
            node, = selected_nodes(root, [row.target])
            node.set(meta("sheet-rotation"), f"{angle:g}")
            self.derive(xml(root), "Sheet orientation", verify_base=before)

    def edge_intent(self):
        rows = self.selected_rows()
        before = self.verified()
        intent, ok = QInputDialog.getItem(self, "Edge intent", "Boundary intent",
                                          ["unknown", "shared", "exterior", "opening"], editable=False)
        if ok:
            self.derive(set_edges(before, [row.target for row in rows], intent),
                        "Edge intent", verify_base=before)

    def repair(self):
        before = self.verified()
        if self.confirm("Repair IDs", "Keep the first occurrence and assign fresh IDs to duplicates on a copy?"):
            self.derive(repair_ids(before), "Reconciled occurrence IDs", verify_base=before)

    def refresh_assets(self):
        self.assets.clear()
        active = self.store.one("SELECT name FROM library WHERE id=?", (self.store.setting("library"),))
        self.library_status.setText(active[0][:20] if active else "No library")
        if active:
            self.library_status.setToolTip("Write library · " + active[0])
        choice = self.kind.currentIndex()
        collection = {row[0] for row in self.store.rows("SELECT entity FROM collection_member")}
        term = self.search.text().strip().casefold()
        assets = self.store.assets({1: "cut", 2: "module", 3: "design"}.get(choice))
        for row in assets:
            if choice == 4 and row["entity"] not in collection:
                continue
            size = f"{row['width']:g} × {row['height']:g} mm" if row["width"] is not None else row["kind"]
            material = self.store.one("SELECT name,rgb FROM material WHERE id=?", (row["material"],))
            searchable = " ".join((row["name"], row["code"] or "", size, row["category"], row["tags"],
                                   material["name"] if material else "", row["library_name"])).casefold()
            if not all(word in searchable for word in term.split()):
                continue
            if row["id"] not in self.icons:
                pieces, _ = scan(row["data"])
                self.icons[row["id"]] = thumbnail([piece.polygon for piece in pieces],
                                                  material["rgb"] if material else "#597a87")
            self.item(self.assets, f"{row['name']} {row['code'] or ''}\n"
                      f"{size} · v{row['version']} · {row['library_name']}",
                      row["id"], self.icons[row["id"]])

    def asset(self):
        item = self.assets.currentItem()
        if not item:
            raise ValueError("Select an asset in Library")
        return self.store.one("SELECT * FROM revision WHERE id=?", (item.data(ROLE),))

    def asset_menu(self, pos):
        if not self.assets.currentItem():
            return
        menu = QMenu(self)
        self.menu_items(menu, [
            ("Insert…", self.insert), ("Queue editor insert…", lambda: self.insert(live=True)),
            ("Export for import…", self.export_asset),
            ("Open as new draft", self.open_asset), ("Where used", lambda: self.usage(self.asset()["id"])),
            ("Toggle collection membership", self.collection_member), ("Archive…", self.archive),
            ("Export revision bundle…", self.export_bundle), ("Edit catalogue labels…", self.rename_asset),
            ("Revise cut materials…", self.revise_cut_materials),
        ])
        menu.exec(self.assets.viewport().mapToGlobal(pos))

    def approve_materials(self, initial):
        materials = self.store.rows("SELECT * FROM material ORDER BY name")
        dialog = QDialog(self, windowTitle="Approve cut materials")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Select approved glass choices for this cut revision."))
        options = QListWidget()
        options.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        for material in materials:
            item = self.item(options, f"{material['name']} · {material['thickness']:g} mm · {material['face']}",
                             material["id"])
            item.setSelected(material["id"] in initial)
        layout.addWidget(options)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            return [item.data(ROLE) for item in options.selectedItems()]
        return None

    def revise_cut_materials(self):
        asset = self.asset()
        if asset["width"] is None:
            raise ValueError("Select a cut revision")
        initial = [row[0] for row in self.store.rows("SELECT material FROM allowed WHERE revision=?",
                                                     (asset["id"],))]
        allowed = self.approve_materials(initial)
        if allowed is None:
            return
        version = self.ask("Revise cut materials", "Version label")
        if not version:
            return
        note = self.ask("Revise cut materials", "Revision note", "Approved materials updated")
        if note is None:
            return
        with self.store.transaction():
            self.store.revision(asset["entity"], version, asset["data"], note, profile=asset["profile"],
                                lineage=asset["lineage"], width=asset["width"], height=asset["height"],
                                material=asset["material"] if asset["material"] in allowed else None,
                                allowed=allowed, mirror=asset["mirror"])
        self.refresh_assets()

    def rename_asset(self):
        asset = self.asset()
        entity = self.store.one("SELECT * FROM entity WHERE id=?", (asset["entity"],))
        dialog = QDialog(self, windowTitle="Catalogue labels")
        form = QFormLayout(dialog)
        fields = {key: QLineEdit(entity[key] or "") for key in ("name", "code", "category", "tags")}
        for key, field in fields.items():
            form.addRow(key.title(), field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() and fields["name"].text().strip():
            self.store.db.execute("UPDATE entity SET name=?,code=?,category=?,tags=? WHERE id=?",
                                  (fields["name"].text().strip(), fields["code"].text().strip() or None,
                                   fields["category"].text().strip(), fields["tags"].text().strip(), entity["id"]))
            self.refresh_assets()

    def open_asset(self):
        revision = self.asset()
        entity = self.store.one("SELECT * FROM entity WHERE id=?", (revision["entity"],))
        self.add_draft(entity["name"], revision["data"], revision["baseline"],
                       entity["id"] if entity["kind"] == "design" else None, revision["profile"])

    def collection_member(self):
        revision = self.asset()
        collection = self.store.one("SELECT id FROM collection ORDER BY rowid LIMIT 1")[0]
        key = collection, revision["entity"]
        if self.store.one("SELECT 1 FROM collection_member WHERE collection=? AND entity=?", key):
            self.store.db.execute("DELETE FROM collection_member WHERE collection=? AND entity=?", key)
            self.notice("Removed from My collection.")
        else:
            self.store.db.execute("INSERT INTO collection_member VALUES (?,?)", key)
            self.notice("Added to My collection.")
        self.refresh_assets()

    def archive(self):
        revision = self.asset()
        if self.confirm("Archive asset", "Hide this asset from Library while keeping pinned placements available?"):
            self.store.db.execute("UPDATE entity SET archived=1 WHERE id=?", (revision["entity"],))
            self.refresh_assets()

    def export_bundle(self):
        asset = self.asset()
        path = self.path_dialog("Export revision bundle", "json")
        if path:
            self.store.export_revision(asset["id"], path)

    def libraries(self):
        rows = list(self.store.rows("SELECT * FROM library ORDER BY name"))
        options = [f"{row['name']} · {'enabled' if row['enabled'] else 'hidden'}" for row in rows]
        tasks = ["New library…", "Set write library…", "Enable or disable a library…", "Add a material…",
                 "Restore an archived asset…"]
        choice, ok = QInputDialog.getItem(self, "Libraries", "Action", tasks, editable=False)
        if not ok:
            return
        if choice == tasks[0]:
            name = self.ask("New library", "Library name")
            if name:
                self.store.library(name)
        elif choice == tasks[3]:
            self.add_material()
        elif choice == tasks[4]:
            archived = self.store.rows("SELECT id,name FROM entity WHERE archived=1 ORDER BY name")
            if not archived:
                raise ValueError("No archived assets")
            options = [f"{item['name']} · {item['id'][:8]}" for item in archived]
            name, ok = QInputDialog.getItem(self, "Restore asset", "Archived asset", options, editable=False)
            if ok:
                self.store.db.execute("UPDATE entity SET archived=0 WHERE id=?",
                                      (archived[options.index(name)]["id"],))
        else:
            label, ok = QInputDialog.getItem(self, "Choose library", "Library", options, editable=False)
            if ok:
                row = rows[options.index(label)]
                if choice == tasks[1]:
                    self.store.db.execute("UPDATE library SET enabled=1 WHERE id=?", (row["id"],))
                    self.store.set_setting("library", row["id"])
                elif row["id"] == self.store.setting("library"):
                    raise ValueError("Choose a different write library before hiding this one")
                else:
                    self.store.db.execute("UPDATE library SET enabled=1-enabled WHERE id=?", (row["id"],))
        self.refresh_assets()
        if self.adapter:
            self.queue_report()

    def add_material(self):
        name = self.ask("New material", "Descriptive glass name")
        if not name:
            return
        color = self.ask("New material", "Swatch hex colour", "#597a87")
        if color is None:
            return
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Use a six-digit hex colour")
        thickness, ok = QInputDialog.getDouble(self, "New material", "Thickness in mm", 3., .01, 100., 2)
        if not ok:
            return
        mirror = self.confirm("Material face", "Allow mirror cuts and both faces?")
        self.store.db.execute(
            """INSERT INTO material(id,name,kind,rgb,thickness,mirror,rotation,face)
               VALUES (?,?,?,?,?,?,?,?)""",
            (uid(), name, "Glass", color, thickness, mirror, "any", "both" if mirror else "front"),
        )
        if self.adapter:
            self.queue_report()

    def exchange(self, asset):
        material = self.store.one("SELECT * FROM material WHERE id=?", (asset["material"],))
        return exchange_svg(asset, material)

    def export_asset(self):
        revision = self.asset()
        path = self.path_dialog("Export editable SVG for Inkscape import")
        if path:
            write_copy(path, self.exchange(revision))
            self.notice("Import this SVG as editable objects. Save in Inkscape and Sync to verify scale.")

    def insert(self, live=False):
        revision = self.asset()
        before = self.verified()
        x, ok = QInputDialog.getDouble(self, "Insert at true size", "Page x in mm", 5, -10000, 10000, 2)
        if not ok:
            return
        y, ok = QInputDialog.getDouble(self, "Insert at true size", "Page y in mm", 5, -10000, 10000, 2)
        if ok:
            material = self.store.one("SELECT * FROM material WHERE id=?", (revision["material"],))
            data = insertion(before, revision, x, y, material=material)
            if live:
                group = parse_svg(data)[-1]
                from xml.etree import ElementTree
                encoded = base64.b64encode(ElementTree.tostring(group)).decode("ascii")
                self.queue_live({"op": "insert", "group": encoded, "occ": group.get(meta("occ"))},
                                "Group insertion")
            else:
                self.derive(data, "Inserted asset", verify_base=before)

    def comparison_settings(self):
        before = self.verified()
        choices = ["Freeze new comparison baseline", "Set minimum clearance for a new draft",
                   "Configure quiet intervals"]
        choice, ok = QInputDialog.getItem(self, "Comparison settings", "Action", choices, editable=False)
        if not ok:
            return
        draft = self.store.one("SELECT * FROM draft WHERE id=?", (self.draft,))
        if choice == choices[0]:
            name = self.ask("Freeze comparison baseline", "Baseline name")
            if name:
                self.add_draft(draft["name"], before, entity=draft["entity"], profile=draft["profile"])
                self.store.db.execute("UPDATE baseline SET name=? WHERE id=(SELECT baseline FROM draft WHERE id=?)",
                                      (name, self.draft))
                self.queue_report()
        elif choice == choices[1]:
            gap, ok = QInputDialog.getDouble(self, "Minimum clearance", "Millimetres", 0., 0., 20., 3)
            if ok:
                profile = self.store.profile(f"Copper foil · {gap:g} mm clearance", gap, "Copper foil", "Unspecified")
                self.add_draft(draft["name"], before, draft["baseline"], draft["entity"], profile)
        else:
            name, ok = QInputDialog.getItem(self, "Quiet intervals", "Result group",
                                           list(self.schedule.intervals), editable=False)
            if ok:
                value, accepted = QInputDialog.getDouble(self, "Quiet intervals", "Seconds",
                                                         self.schedule.intervals[name], .05, 10., 2)
                if accepted:
                    self.schedule.intervals = dict(self.schedule.intervals)
                    self.schedule.intervals[name] = value
                    self.store.set_setting("quiet." + name, str(value))
                    self.queue_report()

    def export_csv(self):
        self.verified(require_report=True)
        path = self.path_dialog("Export placement breakdown", "csv")
        if path:
            latest = self.store.one(
                """SELECT version FROM revision WHERE entity=(SELECT entity FROM draft WHERE id=?)
                   ORDER BY rowid DESC LIMIT 1""", (self.draft,),
            )
            self.report.csv(path, self.draft, f"draft after {latest[0]}" if latest else "draft")

    def refresh_history(self):
        self.history.clear()
        if self.draft:
            for row in self.store.rows(
                """SELECT r.id,r.version,r.note,r.created FROM revision r
                   WHERE entity=(SELECT entity FROM draft WHERE id=?) ORDER BY rowid DESC""", (self.draft,),
            ):
                self.item(self.history, f"Revision v{row['version']} · {row['note']}\n{row['created']}",
                          ("revision", row["id"]))
        for row in self.store.rows(
            """SELECT c.id,d.name,c.note,c.created FROM checkpoint c JOIN draft d ON c.draft=d.id
               ORDER BY c.rowid DESC LIMIT 150"""
        ):
            self.item(self.history, f"{row['name']} · {row['note']}\n{row['created']}",
                      ("checkpoint", row["id"]))

    def checkpoint(self):
        data = self.verified(require_report=True)
        note = self.ask("Save checkpoint", "Note", "Checkpoint")
        if note is not None and self.verified(require_report=True) == data:
            with self.store.transaction():
                self.store.checkpoint(self.draft, data, note)
                self.store.operation("checkpoint", self.draft)
            self.refresh_history()
            self.notice("Checkpoint saved. Restore copy recovers it as a separate draft.")

    def publish(self):
        data = self.verified(require_report=True)
        if self.adapter.state == "Live":
            raise ValueError("Save the intended working file in Inkscape and Sync before publication")
        draft = self.store.one("SELECT * FROM draft WHERE id=?", (self.draft,))
        version = self.ask("Publish design revision", "Version label", "1.4")
        if not version:
            return
        note = self.ask("Publish design revision", "Revision note")
        if note is None:
            return
        counts = self.report.counts
        if not self.confirm("Publish immutable revision",
                            f"v{version} · {counts['leaves']} pieces · {counts['pending']} pending cuts\n"
                            f"{len(self.report.issues)} checks are recorded by the current analysis. Publish for review?"):
            return
        if self.verified(require_report=True) != data:
            raise ValueError("The drawing changed. Review it again before publishing")
        with self.store.transaction():
            entity = draft["entity"] or self.store.entity("design", draft["name"])
            self.store.revision(entity, version, data, note, baseline=draft["baseline"],
                                profile=draft["profile"], summary=json.dumps(counts))
            self.store.db.execute("UPDATE draft SET entity=? WHERE id=?", (entity, self.draft))
            self.store.operation("publication", self.draft)
        self.refresh_history()
        self.refresh_assets()

    def history_data(self):
        item = self.history.currentItem()
        if not item:
            raise ValueError("Select a checkpoint or revision in History")
        table, key = item.data(ROLE)
        row = self.store.one(f"SELECT * FROM {table} WHERE id=?", (key,))
        if digest(row["data"]) != row["digest"]:
            raise ValueError("History digest mismatch")
        if table == "checkpoint":
            draft = self.store.one("SELECT * FROM draft WHERE id=?", (row["draft"],))
            return row["data"], draft["name"], draft["baseline"], draft["entity"], draft["profile"]
        title = self.store.one("SELECT name FROM entity WHERE id=?", (row["entity"],))[0]
        return row["data"], title, row["baseline"], row["entity"], row["profile"]

    def restore(self):
        data, title, baseline, entity, profile = self.history_data()
        self.add_draft(title + " · restored", data, baseline, entity, profile)
        self.notice("Recovered a separate draft. The retained snapshot is available in History.")

    def compare_history(self):
        self.verified(require_report=True)
        if self.history.currentItem():
            data, *_ = self.history_data()
        else:
            previous = self.store.one(
                """SELECT r.data FROM revision r JOIN draft d ON r.entity=d.entity
                   WHERE d.id=? ORDER BY r.rowid DESC LIMIT 1""", (self.draft,),
            )
            if not previous:
                raise ValueError("Select a checkpoint or publish a revision first")
            data = previous["data"]
        old = analyze(self.store, data, self.draft)
        count = self.report.counts
        keys = ("leaves", "cuts", "components", "manufacturing", "creative", "area", "seams")
        before = {row.target: (row.cut, row.material, round(row.area, 5)) for row in old.rows}
        after = {row.target: (row.cut, row.material, round(row.area, 5)) for row in self.report.rows}
        changed = sum(before.get(key) != after.get(key) for key in before.keys() | after.keys())
        QMessageBox.information(self, "History → current draft",
                                "\n".join(f"{key.title()}  {old.counts[key]:g} → {count[key]:g}" for key in keys)
                                + f"\n{changed} changed occurrence records")

    def feedback(self):
        opened = datetime.now().astimezone()
        # Capture context before opening the modal box. Paths, names and SVG are excluded.
        context = dict(
            local_time=opened.isoformat(), utc=opened.astimezone(timezone.utc).isoformat(),
            elapsed_seconds=round(time.monotonic()-self.started, 3), draft=self.draft,
            generation=self.adapter.generation if self.adapter else None,
            selection=[item.data(ROLE) for item in self.pieces.selectedItems()
                       if re.fullmatch(r"[0-9a-f-]{36}", item.data(ROLE) or "")],
            checks=dict(self.report.counts) if self.report else None, app=__version__,
            editor=self.editor_version, operations=[row[0] for row in self.store.rows(
                "SELECT id FROM operation ORDER BY rowid DESC LIMIT 10")],
        )
        comment, ok = QInputDialog.getMultiLineText(self, "Timestamped feedback", "Comment kept in this workspace")
        if ok:
            self.store.feedback(context, comment)
            self.notice("Feedback saved with the time and context from when the box opened.")

    def backup(self):
        path = self.path_dialog("Backup workspace catalogue and checkpoints", "sqlite3")
        if path:
            self.store.backup(path)
            self.notice("Verified backup saved. Restore it into an empty workspace.")

    def feedback_export(self):
        path = self.path_dialog("Export redacted feedback timeline", "json")
        if path:
            self.store.export_feedback(path)

    def closeEvent(self, event):
        self.tick.stop()
        self.detach()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.store.db.close()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--editor", help="Path to stock Inkscape executable")
    parser.add_argument("--restore-backup", type=Path, help="Restore a backup to a fresh workspace")
    parser.add_argument("--smoke", action="store_true", help="Show and render a window, then exit")
    args = parser.parse_args(argv)
    app = QApplication([])
    app.setOrganizationName("StainedGlass")
    app.setApplicationName("Companion")
    workspace = args.workspace or Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation))
    if args.restore_backup:
        if not args.workspace:
            parser.error("--restore-backup requires an explicit --workspace directory")
        restored = Catalogue.restore_backup(args.restore_backup, workspace)
        restored.db.close()
    window = Window(workspace, args.editor)
    window.show()
    if args.smoke:
        def smoke():
            ok = not window.grab().isNull() and window.tabs.count() == 5
            window.close()
            app.exit(0 if ok else 1)

        QTimer.singleShot(350, smoke)
    return app.exec()
