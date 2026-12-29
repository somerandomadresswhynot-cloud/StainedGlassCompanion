"""Measure saved-file engine cost separately from GUI, editor and debounce."""
import argparse
import json
import math
from pathlib import Path
import statistics
import tempfile
import time
from xml.etree import ElementTree as ET

from stainedglass.analysis import analyze
from stainedglass.catalogue import Catalogue
from stainedglass.design import blank, scoped_group
from stainedglass.examples import import_examples
from stainedglass.geometry import translate, xml


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("At least one trial is required")
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    results = []
    with tempfile.TemporaryDirectory(prefix="glass-timing-") as directory:
        db = Catalogue(directory)
        _, draft = import_examples(db, fixtures)
        module = db.one("SELECT data FROM revision WHERE id=(SELECT id FROM fixture_key WHERE key='butterfly')")[0]
        for count in (10, 100, 500):
            root = blank(650, 2500)
            for index in range(count):
                group = scoped_group(module)
                group.set("transform", translate(55*(index % 10), 43*(index // 10)).text())
                root.append(group)
            data = xml(root)
            elapsed = []
            for trial in range(args.trials):
                start = time.perf_counter()
                report = analyze(db, data, draft)
                duration = (time.perf_counter()-start)*1000
                assert report.counts["leaves"] == count*3
                elapsed.append(duration)
            results.append(dict(modules=count, leaves=3*count, trials=len(elapsed),
                                median_ms=round(statistics.median(elapsed), 1),
                                p95_ms=round(sorted(elapsed)[math.ceil(.95*len(elapsed))-1], 1)))
        db.db.close()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
