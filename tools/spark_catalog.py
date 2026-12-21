"""Extract all skills and inheritance targets from the local English game master."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

if __package__ in (None, ""):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gm.master import DEFAULT_PATH as DEFAULT_MASTER
from gm.spark_catalog import extract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, default=DEFAULT_MASTER)
    parser.add_argument("--out", type=Path, default=Path("runs/spark_builder/catalog.json"))
    args = parser.parse_args()
    with closing(sqlite3.connect(args.master.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = extract(db)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(len(rows), "entries written to", args.out)


if __name__ == "__main__":
    main()

