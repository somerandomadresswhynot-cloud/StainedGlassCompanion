"""SQLite catalogue and transactional draft history."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
import base64
import json
import sqlite3
import uuid

from .editor import write_copy
from .geometry import meta, parse_svg, scan
from .helpers.wire import digest


def uid():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def connect(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=4000")
    return db


class Catalogue:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "catalogue.sqlite3"
        self.db = connect(self.path)
        self.migrate()

    def migrate(self):
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            raise ValueError("Workspace was created by a newer companion")
        if version == 0:
            schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
            self.db.executescript("BEGIN IMMEDIATE;\n" + schema + "\nPRAGMA user_version=1; COMMIT;")
        with self.transaction():
            if not self.setting("library"):
                library = self.library("My library")
                self.set_setting("library", library)
            if not self.setting("profile"):
                profile = self.profile("Copper foil draft", 0, "Copper foil", "Unspecified")
                self.set_setting("profile", profile)
            if not self.one("SELECT id FROM collection"):
                self.db.execute("INSERT INTO collection VALUES (?,?)", (uid(), "My collection"))

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def one(self, query, parameters=()):
        return self.db.execute(query, parameters).fetchone()

    def rows(self, query, parameters=()):
        return self.db.execute(query, parameters).fetchall()

    def setting(self, name):
        row = self.one("SELECT value FROM setting WHERE key=?", (name,))
        return row[0] if row else None

    def set_setting(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO setting VALUES (?,?)", (key, value))

    def library(self, name):
        key = uid()
        self.db.execute("INSERT INTO library(id,name) VALUES (?,?)", (key, name))
        return key

    def profile(self, name, clearance, foil, solder):
        key = uid()
        self.db.execute("INSERT INTO profile VALUES (?,?,?,?,?)", (key, name, clearance, foil, solder))
        return key

    def entity(self, kind, name, code=None, library=None, category="", tags=""):
        library = library or self.setting("library")
        key = uid()
        self.db.execute(
            "INSERT INTO entity(id,library,kind,code,name,category,tags) VALUES (?,?,?,?,?,?,?)",
            (key, library, kind, code or None, name, category, tags),
        )
        return key

    def revision(self, entity, version, data, note="", *, profile=None, lineage=None,
                 width=None, height=None, material=None, mirror=True, allowed=(), summary="",
                 baseline=None):
        key = uid()
        root = parse_svg(data)
        self.db.execute(
            """INSERT INTO revision(id,entity,version,note,created,data,digest,profile,lineage,
            width,height,material,mirror,summary,baseline) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (key, entity, version, note, now(), data, digest(data), profile or self.setting("profile"),
             lineage, width, height, material, int(mirror), summary, baseline),
        )
        refs, materials = self.references(root)
        self.db.executemany("INSERT INTO dependency VALUES (?,?)", [(key, ref) for ref in refs])
        self.db.executemany("INSERT INTO revision_material VALUES (?,?)",
                            [(key, material_id) for material_id in materials])
        slots = set()
        for node in root.iter():
            child, slot = node.get(meta("source")), node.get(meta("slot"))
            if child and slot and slot not in slots:
                self.db.execute("INSERT INTO slot VALUES (?,?,?,?)",
                                (key, slot, child, node.get(meta("material"))))
                self.db.execute(
                    "INSERT INTO slot_allowed SELECT ?,?,material FROM allowed WHERE revision=?",
                    (key, slot, child),
                )
                slots.add(slot)
        self.db.executemany("INSERT INTO allowed VALUES (?,?)", [(key, item) for item in set(allowed)])
        return key

    def references(self, root):
        revisions, materials = set(), set()
        for node in root.iter():
            for attr, table, refs in (("source", "revision", revisions), ("material", "material", materials)):
                value = node.get(meta(attr))
                if value:
                    if not self.one(f"SELECT 1 FROM {table} WHERE id=?", (value,)):
                        raise ValueError(f"Unknown pinned {attr}. Import required dependencies first")
                    refs.add(value)
        return revisions, materials

    def freeze(self, name, cuts=None, designs=None):
        key = uid()
        self.db.execute("INSERT INTO baseline VALUES (?,?,?,?)", (key, name, now(), self.setting("profile")))
        self.db.execute("INSERT INTO baseline_library SELECT ?,id FROM library WHERE enabled=1", (key,))
        if cuts is None:
            cuts = [row["id"] for row in self.assets("cut")]
        if designs is None:
            designs = [row["id"] for row in self.assets("design")]
        self.db.executemany("INSERT INTO baseline_member VALUES (?,?)", [(key, item) for item in cuts])
        self.db.executemany("INSERT INTO baseline_design VALUES (?,?)", [(key, item) for item in designs])
        return key

    def open_draft(self, name, data, baseline=None, entity=None, profile=None):
        key = uid()
        self.db.execute("INSERT INTO draft VALUES (?,?,?,?,?)", (
            key, name, entity, baseline or self.freeze(name + " baseline"),
            profile or self.setting("profile"),
        ))
        self.checkpoint(key, data, "Opened")
        return key

    def checkpoint(self, draft, data, note):
        root = parse_svg(data)
        revisions, materials = self.references(root)
        key = uid()
        self.db.execute("INSERT INTO checkpoint VALUES (?,?,?,?,?,?)",
                        (key, draft, now(), note, data, digest(data)))
        self.db.executemany("INSERT INTO checkpoint_ref VALUES (?,?)", [(key, ref) for ref in revisions])
        self.db.executemany("INSERT INTO checkpoint_material VALUES (?,?)", [(key, m) for m in materials])
        return key

    def recover(self, draft):
        row = self.one("SELECT * FROM checkpoint WHERE draft=? ORDER BY rowid DESC LIMIT 1", (draft,))
        if not row or digest(row["data"]) != row["digest"]:
            raise ValueError("No verified checkpoint to recover")
        return row

    def assets(self, kind=None, include_hidden=False):
        return self.rows(
            """SELECT r.*, e.name, e.kind, e.code, e.category,e.tags,e.archived, l.name AS library_name
            FROM revision r JOIN entity e ON r.entity=e.id JOIN library l ON e.library=l.id
            WHERE (? IS NULL OR e.kind=?) AND (? OR (l.enabled AND NOT e.archived))
            ORDER BY e.name,r.rowid DESC""", (kind, kind, include_hidden),
        )

    def where_used(self, revision):
        return self.rows(
            """WITH RECURSIVE usage(id) AS (
              SELECT owner FROM dependency WHERE child=? UNION
              SELECT owner FROM dependency JOIN usage ON child=usage.id
            )
            SELECT e.name AS name,r.version AS version FROM usage JOIN revision r ON r.id=usage.id
            JOIN entity e ON e.id=r.entity
            UNION
            SELECT d.name,'Draft' FROM checkpoint_ref ref JOIN checkpoint c ON c.id=ref.checkpoint
            JOIN draft d ON d.id=c.draft WHERE ref.revision=?""", (revision, revision),
        )

    def operation(self, kind, draft, state="confirmed"):
        key = uid()
        self.db.execute("INSERT INTO operation VALUES (?,?,?,?,?)", (key, now(), kind, draft, state))
        return key

    def feedback(self, context, comment):
        self.db.execute("INSERT INTO feedback VALUES (?,?,?)", (uid(), json.dumps(context), comment))

    def export_feedback(self, path):
        # Comments may contain user-entered paths or secrets. Only export the
        # application-generated timeline by default.
        rows = [json.loads(row["context"]) for row in self.rows("SELECT context FROM feedback")]
        write_copy(path, json.dumps(rows, indent=2).encode())

    def backup(self, path):
        import tempfile

        with tempfile.TemporaryDirectory(dir=self.directory) as directory:
            target = Path(directory) / "backup.sqlite3"
            with closing(connect(target)) as archive:
                self.db.backup(archive)
                if archive.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Backup integrity check failed")
            write_copy(path, target.read_bytes())

    @staticmethod
    def restore_backup(path, directory):
        path, directory = Path(path), Path(directory)
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as archive:
            if (archive.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                    or archive.execute("PRAGMA foreign_key_check").fetchone()
                    or archive.execute("PRAGMA user_version").fetchone()[0] != 1):
                raise ValueError("Invalid catalogue backup")
        directory.mkdir(parents=True, exist_ok=True)
        write_copy(directory / "catalogue.sqlite3", path.read_bytes())
        restored = Catalogue(directory)
        restored.db.execute("DELETE FROM setting WHERE key='last_file'")
        return restored

    def export_revision(self, revision, path):
        rows = self.rows(
            """WITH RECURSIVE deps(id) AS (
              SELECT ?
              UNION SELECT child FROM dependency JOIN deps ON owner=deps.id
              UNION SELECT b.revision FROM deps JOIN revision r ON r.id=deps.id
                    JOIN baseline_member b ON b.baseline=r.baseline
              UNION SELECT b.revision FROM deps JOIN revision r ON r.id=deps.id
                    JOIN baseline_design b ON b.baseline=r.baseline
            ) SELECT r.*,e.name,e.code,e.kind FROM deps JOIN revision r ON deps.id=r.id
            JOIN entity e ON e.id=r.entity""", (revision,),
        )
        if not rows:
            raise ValueError("Unknown revision")
        records = []
        material_ids = set()
        for row in rows:
            record = dict(row)
            if digest(record["data"]) != record["digest"]:
                raise ValueError("Revision digest mismatch")
            _, materials = self.references(parse_svg(record["data"]))
            allowed = [item[0] for item in self.rows("SELECT material FROM allowed WHERE revision=?", (row["id"],))]
            material_ids.update(materials | set(allowed))
            if row["material"]:
                material_ids.add(row["material"])
            record["svg"] = base64.b64encode(record.pop("data")).decode()
            record["allowed"] = allowed
            record["slots"] = [dict(item) for item in self.rows("SELECT * FROM slot WHERE revision=?", (row["id"],))]
            records.append(record)
        profiles = [dict(self.one("SELECT * FROM profile WHERE id=?", (key,))) for key in
                    {row["profile"] for row in rows}]
        materials = [dict(self.one("SELECT * FROM material WHERE id=?", (key,))) for key in sorted(material_ids)]
        baselines = []
        for key in {row["baseline"] for row in rows if row["baseline"]}:
            record = dict(self.one("SELECT * FROM baseline WHERE id=?", (key,)))
            for table, field in (("baseline_member", "cuts"), ("baseline_design", "designs")):
                record[field] = [item[0] for item in self.rows(f"SELECT revision FROM {table} WHERE baseline=?", (key,))]
            record["libraries"] = [dict(item) for item in self.rows(
                "SELECT l.id,l.name FROM baseline_library b JOIN library l ON l.id=b.library WHERE b.baseline=?",
                (key,),
            )]
            baselines.append(record)
        offers = [dict(row) for key in material_ids for row in self.rows(
            "SELECT * FROM offer WHERE material=?", (key,))]
        manifest = dict(format=1, revision=revision, records=records, profiles=profiles,
                        materials=materials, offers=offers, baselines=baselines)
        write_copy(path, json.dumps(manifest, indent=2).encode())

    def revision_usage(self, revision):
        return "\n".join(f"{row['name']} · {row['version']}" for row in self.where_used(revision))
