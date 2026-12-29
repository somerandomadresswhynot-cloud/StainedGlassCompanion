-- Read-only example catalogue for tests. Import into an isolated app workspace.
-- Short keys are fixture identifiers. Map them to stable app IDs on first import.
PRAGMA foreign_keys = ON;
BEGIN;
CREATE TABLE library (id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE material (
 id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
 rgb TEXT NOT NULL, thickness_mm REAL NOT NULL, mirror_ok INTEGER NOT NULL,
 rotation_rule TEXT NOT NULL
);
CREATE TABLE offer (
 supplier TEXT, supplier_code TEXT, material_id TEXT NOT NULL REFERENCES material,
 PRIMARY KEY(supplier,supplier_code)
);
CREATE TABLE template (
 id TEXT PRIMARY KEY, shape_id TEXT NOT NULL, library_id TEXT NOT NULL REFERENCES library,
 width_mm REAL NOT NULL, svg_path TEXT NOT NULL, default_material TEXT REFERENCES material
);
CREATE TABLE allowed (
 template_id TEXT REFERENCES template, material_id TEXT REFERENCES material,
 PRIMARY KEY(template_id,material_id)
);
CREATE TABLE baseline (template_id TEXT PRIMARY KEY REFERENCES template);
CREATE TABLE design (id TEXT PRIMARY KEY, title TEXT, drawing TEXT, revision TEXT);
CREATE TABLE placement (
 design_id TEXT REFERENCES design, module_no INTEGER, slot TEXT,
 template_id TEXT, material_id TEXT, xml_id TEXT NOT NULL,
 PRIMARY KEY(design_id,module_no,slot), UNIQUE(design_id,xml_id),
 FOREIGN KEY(template_id,material_id) REFERENCES allowed
);
INSERT INTO library VALUES ('core','Core cuts'),('animals','Animals Mini 2027');
INSERT INTO material VALUES
 ('A','Lagoon A','transparent','#278fa6',3,1,'any'),
 ('B','Lagoon B','transparent','#64bdc7',3,1,'any'),
 ('C','Honey','opaque','#c97c33',3,1,'any'),
 ('D','Lagoon ribbed','front textured','#278fa6',4,0,'0,180');
INSERT INTO offer VALUES ('Fictional North','NT-100','A'),('Fictional South','ST-440','A'),
 ('Fictional North','NT-120','B'),('Fictional North','NT-200','C'),('Fictional South','ST-100','D');
-- Local coordinates in mm. The right wing mirrors the left across the body.
INSERT INTO template VALUES
 ('W22','wing','core',22,'M 22,8 L 4,0 L 0,4 L 2,20 L 14,27 L 22,22 Z','A'),
 ('BODY','body','animals',4,'M 0,8 L 4,8 L 4,22 L 0,22 Z','C');
INSERT INTO allowed VALUES ('W22','A'),('W22','B'),('BODY','C');
-- Frozen before the first butterfly. Neither enabling a library nor importing the
-- second drawing rewrites this historical baseline.
INSERT INTO baseline VALUES ('W22');
INSERT INTO design VALUES ('single','One butterfly','single.svg','1.0'),('pair','Butterfly pair','pair.svg','1.0');
INSERT INTO placement VALUES
 ('single',1,'left','W22','A','single-1-left'),
 ('single',1,'body','BODY','C','single-1-body'),
 ('single',1,'right','W22','A','single-1-right'),
 ('pair',1,'left','W22','A','pair-1-left'),
 ('pair',1,'body','BODY','C','pair-1-body'),
 ('pair',1,'right','W22','A','pair-1-right'),
 ('pair',2,'left','W22','A','pair-2-left'),
 ('pair',2,'body','BODY','C','pair-2-body'),
 ('pair',2,'right','W22','B','pair-2-right');
CREATE VIEW quantities AS
 SELECT design_id,template_id,material_id,count(*) AS quantity
 FROM placement GROUP BY design_id,template_id,material_id;
CREATE VIEW comparison AS
 SELECT p.design_id,count(*) AS pieces,count(DISTINCT p.template_id) AS cuts,
 (SELECT count(*) FROM quantities q WHERE q.design_id=p.design_id) AS components,
 count(b.template_id) AS reused,
 count(DISTINCT CASE WHEN b.template_id IS NULL THEN p.template_id END) AS new_cuts
 FROM placement p LEFT JOIN baseline b ON p.template_id=b.template_id GROUP BY p.design_id;
COMMIT;
