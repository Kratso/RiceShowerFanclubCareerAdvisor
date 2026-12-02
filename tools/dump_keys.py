"""Phase 0 helper: explore captured packets to find the Grand Masters fields.

Works on CarrotJuicer-style dumps (<n>R.msgpack = response, plain msgpack;
<n>Q.msgpack = request with a 170-byte prefix).

    python tools/dump_keys.py <dump_dir>                 # key tree of the latest response
    python tools/dump_keys.py <dump_dir> --grep venus    # paths whose key/value matches
    python tools/dump_keys.py <dump_dir> --diff 2        # what changed across the last 2 responses
    python tools/dump_keys.py <dump_dir> --json out.json # save the latest response as JSON fixture
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import msgpack
except ImportError:
    sys.exit("pip install msgpack")

REQUEST_PREFIX = 170


def load(path: Path):
    raw = path.read_bytes()
    if path.stem.endswith("Q"):
        raw = raw[REQUEST_PREFIX:]
    return msgpack.unpackb(raw, raw=False, strict_map_key=False)


def responses(d: Path) -> list[Path]:
    return sorted(d.glob("*R.msgpack"), key=lambda p: p.stat().st_mtime)


def walk(obj, path=""):
    yield path, obj
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, list) and obj:
        yield from walk(obj[0], f"{path}[0]")


def tree(obj, depth=0, max_depth=4):
    pad = "  " * depth
    if isinstance(obj, dict):
        for k, v in obj.items():
            kind = type(v).__name__ + (f"[{len(v)}]" if isinstance(v, (list, dict)) else f" = {v!r}"[:60])
            print(f"{pad}{k}: {kind}")
            if depth < max_depth:
                tree(v, depth + 1, max_depth)
    elif isinstance(obj, list) and obj and depth < max_depth:
        tree(obj[0], depth + 1, max_depth)


def flat(obj) -> dict[str, object]:
    return {p: v for p, v in walk(obj) if not isinstance(v, (dict, list))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--grep")
    ap.add_argument("--diff", type=int)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--depth", type=int, default=4)
    a = ap.parse_args()

    files = responses(a.dir)
    if not files:
        sys.exit(f"no *R.msgpack in {a.dir}")
    latest = load(files[-1])

    if a.json:
        a.json.write_text(json.dumps(latest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"wrote {a.json}")
    elif a.grep:
        rx = re.compile(a.grep, re.I)
        for p, v in walk(latest):
            if rx.search(p) or (not isinstance(v, (dict, list)) and rx.search(str(v))):
                print(p, "=", repr(v)[:80] if not isinstance(v, (dict, list)) else type(v).__name__)
    elif a.diff:
        snaps = [flat(load(f)) for f in files[-a.diff:]]
        old, new = snaps[0], snaps[-1]
        for k in sorted(set(old) | set(new)):
            if old.get(k) != new.get(k):
                print(f"{k}: {old.get(k)!r} -> {new.get(k)!r}")
    else:
        print(f"# {files[-1].name}")
        tree(latest, max_depth=a.depth)


if __name__ == "__main__":
    main()
