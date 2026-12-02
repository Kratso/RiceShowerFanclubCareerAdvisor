"""Turn a captured response into a scrubbed JSON test fixture.

    py tools\\make_fixture.py captures\\<ns>R.msgpack tests\\fixtures\\t27_wisdom_tie.json

Drops `data_headers` (viewer_id, session id) and every key that identifies a
player or device anywhere in the tree (viewer ids, trainer names, device/IP/
keychain/steam fields, tokens). Prints what it removed. Never commit raw captures.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PERSONAL = re.compile(
    r"(^|_)(viewer_id|sid|trainer_name|device\w*|ip_address|keychain|steam\w*|dmm\w*|token|session\w*|"
    r"password|email|mail|udid|uuid|adid|idfa|auth\w*)$", re.I)


def scrub(obj, removed: set[str], path: str = ""):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            ks = str(k)
            if (not path and ks == "data_headers") or PERSONAL.search(ks):
                removed.add(f"{path}.{ks}" if path else ks)
                continue
            out[k] = scrub(v, removed, f"{path}.{ks}" if path else ks)
        return out
    if isinstance(obj, list):
        return [scrub(v, removed, path + "[]") for v in obj]
    if isinstance(obj, bytes):
        return obj.hex()
    return obj


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    import msgpack
    data = msgpack.unpackb(a.src.read_bytes(), raw=False, strict_map_key=False)
    removed: set[str] = set()
    clean = scrub(data, removed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {a.out} (removed: {', '.join(sorted(removed)) or 'nothing'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
