from pathlib import Path
import sqlite3

import pytest

from stainedglass.catalogue import Catalogue, connect, uid
from stainedglass.checkpoints import content_digest
from stainedglass.design import blank, stamp
from stainedglass.geometry import INK, meta, parse_svg, svg, xml
from stainedglass.helpers.wire import digest

from xml.etree import ElementTree as ET


def test_version_one_workspace_migrates_preserving_checkpoint_bytes(tmp_path):
    db = connect(tmp_path / "catalogue.sqlite3")
    schema = Path(__file__).parents[1] / "src/stainedglass/schema.sql"
    db.executescript(schema.read_text())
    db.execute("PRAGMA user_version=1")
    profile, baseline, draft = uid(), uid(), uid()
    data = xml(blank())
    db.execute("INSERT INTO profile VALUES (?,?,?,?,?)", (profile, "Old copper", 0, None, None))
    db.execute("INSERT INTO baseline VALUES (?,?,?,?)", (baseline, "Old baseline", "2026-12-01", profile))
    db.execute("INSERT INTO draft VALUES (?,?,?,?,?)", (draft, "Legacy draft", None, baseline, profile))
    db.execute("INSERT INTO checkpoint VALUES (?,?,?,?,?,?)",
               (uid(), draft, "2026-12-01", "Opened", data, digest(data)))
    db.close()

    workspace = Catalogue(tmp_path)
    workspace.migrate()
    assert workspace.one("PRAGMA user_version")[0] == 2
    record = workspace.recover(draft)
    assert record["kind"] == "Opened"
    assert record["data"] == data and record["digest"] == digest(data)
    assert not workspace.rows("PRAGMA foreign_key_check")
    with workspace.transaction():
        _, written = workspace.checkpoint_if_changed(draft, stamp(data, draft))
    assert not written
    workspace.db.close()


def test_failed_transaction_and_corrupt_latest_preserve_earlier_checkpoint(tmp_path):
    workspace = Catalogue(tmp_path)
    draft = workspace.open_draft("Original", xml(blank()))
    original = workspace.recover(draft)
    updated = stamp(xml(blank(100, 80)), draft)
    workspace.db.execute("CREATE TRIGGER fail_autosave BEFORE INSERT ON checkpoint "
                         "WHEN NEW.kind='Automatic' BEGIN SELECT RAISE(ABORT,'disk unavailable'); END")
    with pytest.raises(sqlite3.IntegrityError, match="disk unavailable"):
        with workspace.transaction():
            workspace.checkpoint_if_changed(draft, updated)
    assert workspace.recover(draft)["id"] == original["id"]
    workspace.db.execute("DROP TRIGGER fail_autosave")
    with workspace.transaction():
        current, written = workspace.checkpoint_if_changed(draft, updated)
    assert written
    workspace.db.execute("UPDATE checkpoint SET data=? WHERE id=?", (b"<partial", current["id"]))
    recovered, skipped = workspace.recovery_point(draft)
    assert skipped == 1 and recovered["id"] == original["id"]
    workspace.db.close()


def test_default_retains_all_and_opt_in_retention_keeps_manual_checkpoints(tmp_path):
    workspace = Catalogue(tmp_path)
    draft = workspace.open_draft("Numbered", xml(blank()))
    with workspace.transaction():
        workspace.checkpoint(draft, stamp(xml(blank(100, 100)), draft), "Keep this")
    for width in (101, 102, 103):
        with workspace.transaction():
            workspace.checkpoint_if_changed(draft, stamp(xml(blank(width, 100)), draft))
    assert workspace.one("SELECT COUNT(*) FROM checkpoint WHERE kind='Automatic'")[0] == 3
    with workspace.transaction():
        workspace.checkpoint_if_changed(draft, stamp(xml(blank(104, 100)), draft), retain=1)
    assert [row[0] for row in workspace.rows("SELECT kind FROM checkpoint ORDER BY rowid")] == [
        "Opened", "Manual", "Automatic",
    ]
    workspace.db.close()


def test_checkpoint_fingerprint_ignores_viewport_and_transient_state_but_keeps_design():
    root = blank()
    ET.SubElement(root, svg("rect"), {"id": "test", "width": "22", "height": "10"})
    viewport = ET.SubElement(root, "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}namedview")
    viewport.set(f"{{{INK}}}zoom", "1.0")
    original = content_digest(xml(root))
    viewport.set(f"{{{INK}}}zoom", "2.0")
    viewport.set(f"{{{INK}}}cx", "800")
    root.set(meta("session"), "temporary")
    root.set(meta("operation"), "another-operation")
    assert content_digest(xml(root)) == original
    root[0].set(meta("material"), "approved-material")
    material = content_digest(xml(root))
    assert material != original
    root[0].set("width", "25")
    assert content_digest(xml(root)) != material


def test_delayed_automatic_checkpoint_cannot_supersede_new_manual_checkpoint(tmp_path):
    workspace = Catalogue(tmp_path)
    draft = workspace.open_draft("Design", xml(blank()))
    marker = workspace.last_explicit_checkpoint(draft)
    with workspace.transaction():
        manual = workspace.checkpoint(draft, stamp(xml(blank(140, 75)), draft), "Reviewed")
    with workspace.transaction():
        _, written = workspace.checkpoint_if_changed(
            draft, stamp(xml(blank(130, 75)), draft), explicit_marker=marker,
        )
    assert not written and workspace.recover(draft)["id"] == manual
    workspace.db.close()
