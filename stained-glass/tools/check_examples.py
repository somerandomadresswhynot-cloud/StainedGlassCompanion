"""Build and verify the reference data with Python 3.12 standard library only."""
import argparse
import sqlite3
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

FIX = Path(__file__).resolve().parents[1] / "fixtures"
SVG = "{http://www.w3.org/2000/svg}"

def require(value, message):
    if not value:
        raise ValueError(message)

def rebuild(directory):
    target = directory / "demo.sqlite3"
    with sqlite3.connect(target) as db:
        db.executescript((FIX / "seed.sql").read_text(encoding="utf-8"))
        for key, label, name, version in db.execute("SELECT * FROM design ORDER BY id"):
            root = ET.Element(SVG+"svg", {"width":"110mm", "height":"36mm",
                              "viewBox":"0 0 110 36"})
            ET.SubElement(root, SVG+"title").text = label
            groups = {}
            for no, slot, xml_id, path, rgb in db.execute("""
                SELECT p.module_no,p.slot,p.xml_id,t.svg_path,m.rgb
                FROM placement p JOIN template t ON t.id=p.template_id
                JOIN material m ON m.id=p.material_id
                WHERE p.design_id=? ORDER BY p.module_no,p.slot""", (key,)):
                if no not in groups:
                    groups[no] = ET.SubElement(root, SVG+"g", {
                        "id":f"{key}-{no}", "transform":f"translate({4+54*(no-1)} 4)"})
                att = {"id": xml_id, "d":path, "fill":rgb}
                if slot == "right":
                    att["transform"] = "translate(48 0) scale(-1 1)"
                if slot == "body":
                    att["transform"] = "translate(22 0)"
                ET.SubElement(groups[no], SVG+"path",att)
            ET.register_namespace("", SVG[1:-1])
            ET.indent(root)
            ET.ElementTree(root).write(directory/name, encoding="utf-8",xml_declaration=True)
    db.close()

def check(directory):
    db = sqlite3.connect((directory/"demo.sqlite3").as_uri()+"?mode=ro",uri=True)
    try:
        require(db.execute("PRAGMA integrity_check").fetchone()==("ok",),"integrity")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(),"foreign keys")
        require(db.execute("SELECT * FROM comparison ORDER BY design_id").fetchall()
                ==[("pair",6,2,3,4,1),("single",3,2,2,2,1)],"counts")
        require(db.execute("SELECT * FROM quantities WHERE design_id='pair' ORDER BY 2,3").fetchall()
                ==[("pair","BODY","C",2),("pair","W22","A",3),("pair","W22","B",1)],"BOM")
        for name, count in [("single",3),("pair",6)]:
            root=ET.parse(directory/(name+".svg")).getroot()
            paths=list(root.iter(SVG+"path"))
            require(len(paths)==count, "path count")
            require(root.get("width")=="110mm" and root.get("viewBox")=="0 0 110 36","units")
            refs=db.execute("""SELECT p.xml_id,t.svg_path,m.rgb,t.width_mm
               FROM placement p JOIN template t ON p.template_id=t.id
               JOIN material m ON m.id=p.material_id WHERE p.design_id=?""",(name,)).fetchall()
            require({x.get("id") for x in paths}=={r[0] for r in refs},"IDs")
            total_area=0
            for xid,d,fill,width in refs:
                item=next(x for x in paths if x.get("id")==xid)
                require((item.get("d"),item.get("fill"))==(d,fill),"geometry or fill")
                vertices=[tuple(map(float,p.split(","))) for p in d.split() if "," in p]
                xs=[x for x,y in vertices]
                neighbours=zip(vertices, vertices[1:]+vertices[:1])
                area=abs(sum(x*v-y*u for (x,y),(u,v) in neighbours))/2
                require(area==(56 if xid.endswith("-body") else 422), "polygon area")
                total_area+=area
                transforms={"left":None,"right":"translate(48 0) scale(-1 1)","body":"translate(22 0)"}
                require(item.get("transform")==transforms[xid.split("-")[-1]],"placement transform")
                require(max(xs)-min(xs)==width,"reference width")
            require(total_area==count*300, "assembly area")
    finally:
        db.close()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true", help="Regenerate only the three sample files")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp).resolve()
        rebuild(folder)
        check(folder)
        if args.rebuild:
            for filename in ("demo.sqlite3","single.svg","pair.svg"):
                (FIX/filename).write_bytes((folder/filename).read_bytes())
        check(FIX)
        for name in ("single.svg","pair.svg"):
            require((folder/name).read_bytes()==(FIX/name).read_bytes(),"stale "+name)
    print("OK: example database, source SQL, 2 SVGs, 9 placements, 4/6 baseline matches")
if __name__ == "__main__":
    main()
