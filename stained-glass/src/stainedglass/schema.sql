CREATE TABLE library (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE material (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, name TEXT NOT NULL, kind TEXT NOT NULL,
    rgb TEXT NOT NULL, thickness REAL NOT NULL CHECK(thickness > 0),
    mirror INTEGER NOT NULL CHECK(mirror IN (0,1)), rotation TEXT NOT NULL,
    face TEXT NOT NULL DEFAULT 'both', transmission REAL, texture TEXT, grain REAL, finish TEXT
);
CREATE TABLE supplier (name TEXT PRIMARY KEY);
CREATE TABLE offer (
    supplier TEXT REFERENCES supplier, code TEXT, material TEXT NOT NULL REFERENCES material,
    PRIMARY KEY(supplier,code)
);
CREATE TABLE profile (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, clearance REAL NOT NULL CHECK(clearance >= 0),
    foil TEXT, solder TEXT
);
CREATE TABLE entity (
    id TEXT PRIMARY KEY, library TEXT NOT NULL REFERENCES library, kind TEXT NOT NULL
        CHECK(kind IN ('cut','module','design')),
    code TEXT, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '',
    family TEXT, variant TEXT, archived INTEGER NOT NULL DEFAULT 0, UNIQUE(library,code)
);
CREATE TABLE revision (
    id TEXT PRIMARY KEY, entity TEXT NOT NULL REFERENCES entity,
    version TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL,
    data BLOB NOT NULL, digest TEXT NOT NULL, profile TEXT NOT NULL REFERENCES profile,
    baseline TEXT REFERENCES baseline, lineage TEXT,
    width REAL, height REAL, material TEXT REFERENCES material,
    mirror INTEGER NOT NULL DEFAULT 1, author TEXT, summary TEXT NOT NULL DEFAULT '',
    UNIQUE(entity,version)
);
CREATE TRIGGER immutable_revision BEFORE UPDATE ON revision
BEGIN SELECT RAISE(ABORT,'Revisions are immutable'); END;
CREATE TABLE dependency (
    owner TEXT REFERENCES revision ON DELETE CASCADE, child TEXT REFERENCES revision,
    PRIMARY KEY(owner,child)
);
CREATE TRIGGER dependency_cycle BEFORE INSERT ON dependency WHEN EXISTS (
    WITH RECURSIVE ancestors(id) AS (
        SELECT NEW.child UNION SELECT dependency.child FROM dependency JOIN ancestors
        ON dependency.owner=ancestors.id
    )
    SELECT 1 FROM ancestors AS a JOIN revision AS r ON r.id=a.id
    WHERE r.entity=(SELECT entity FROM revision WHERE id=NEW.owner)
)
BEGIN SELECT RAISE(ABORT,'Circular assembly'); END;
CREATE TABLE allowed (
    revision TEXT REFERENCES revision ON DELETE CASCADE, material TEXT REFERENCES material,
    PRIMARY KEY(revision,material)
);
CREATE TABLE slot (
    revision TEXT REFERENCES revision ON DELETE CASCADE, id TEXT,
    child TEXT NOT NULL REFERENCES revision, material TEXT REFERENCES material,
    PRIMARY KEY(revision,id)
);
CREATE TABLE slot_allowed (
    revision TEXT, slot TEXT, material TEXT REFERENCES material,
    PRIMARY KEY(revision,slot,material),
    FOREIGN KEY(revision,slot) REFERENCES slot(revision,id) ON DELETE CASCADE
);
CREATE TABLE baseline (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT NOT NULL, profile TEXT REFERENCES profile
);
CREATE TABLE baseline_member (
    baseline TEXT REFERENCES baseline, revision TEXT REFERENCES revision, PRIMARY KEY(baseline,revision)
);
CREATE TABLE baseline_library (
    baseline TEXT REFERENCES baseline, library TEXT REFERENCES library, PRIMARY KEY(baseline,library)
);
CREATE TABLE baseline_design (
    baseline TEXT REFERENCES baseline, revision TEXT REFERENCES revision, PRIMARY KEY(baseline,revision)
);
CREATE TABLE draft (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, entity TEXT REFERENCES entity,
    baseline TEXT NOT NULL REFERENCES baseline, profile TEXT NOT NULL REFERENCES profile
);
CREATE TABLE checkpoint (
    id TEXT PRIMARY KEY, draft TEXT REFERENCES draft, created TEXT NOT NULL, note TEXT NOT NULL,
    data BLOB NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE checkpoint_ref (
    checkpoint TEXT REFERENCES checkpoint, revision TEXT REFERENCES revision, PRIMARY KEY(checkpoint,revision)
);
CREATE TABLE checkpoint_material (
    checkpoint TEXT REFERENCES checkpoint, material TEXT REFERENCES material, PRIMARY KEY(checkpoint,material)
);
CREATE TABLE collection (id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE collection_member (
    collection TEXT REFERENCES collection, entity TEXT REFERENCES entity, PRIMARY KEY(collection,entity)
);
CREATE TABLE colourway (id TEXT PRIMARY KEY, revision TEXT REFERENCES revision, name TEXT NOT NULL,
    UNIQUE(revision,name));
CREATE TABLE colourway_slot (
    colourway TEXT REFERENCES colourway, slot TEXT, material TEXT REFERENCES material,
    PRIMARY KEY(colourway,slot)
);
CREATE TABLE fixture_key (kind TEXT, key TEXT, id TEXT NOT NULL, PRIMARY KEY(kind,key));
CREATE TABLE operation (
    id TEXT PRIMARY KEY, created TEXT NOT NULL, kind TEXT NOT NULL,
    draft TEXT REFERENCES draft, state TEXT NOT NULL
);
CREATE TABLE feedback (id TEXT PRIMARY KEY, context TEXT NOT NULL, comment TEXT NOT NULL);
CREATE TABLE revision_material (
    revision TEXT REFERENCES revision ON DELETE CASCADE,
    material TEXT REFERENCES material, PRIMARY KEY(revision,material)
);
