"""Download testers' career reports from the receiver (receiver/README.md) into a folder.

    $env:GM_REPORT_TOKEN = "<the ADMIN_TOKEN secret>"
    py tools\\pull_reports.py D:\\path\\to\\uma-reports

Writes `<out>/<tester>/feedback/career-NN-<run>.json` and `<out>/<tester>/report/career-NN-<run>.md`,
only what is new since the last pull (`<out>/pulled.json`). An install not listed in
`<out>/installs.json` gets its own folder, `<name it gave>-<first 8 of its id>`; map ids to
folders there: {"0123abcd...": "tester-1"}. The name is only what the sender typed. Keep the folder
outside the repo: it is public.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gm.update import _tls  # noqa: E402
from gm.version import REPORT_URL, VERSION  # noqa: E402

MEMBER = re.compile(r"(?:feedback/career-\d{1,6}-\d{1,20}\.json|report/career-\d{1,6}-\d{1,20}\.md)")
MAX_MEMBER = 20 * 1024 * 1024


def fetch(url: str, token: str) -> bytes:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": f"gm-advisor/{VERSION}"})
    with urllib.request.urlopen(req, timeout=60, context=_tls()) as r:
        return r.read()


def read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def folder_for(report: dict, installs: dict) -> str:
    if report["install"] in installs:
        return installs[report["install"]]
    name = re.sub(r"[^a-z0-9]+", "-", report["tester"].lower()).strip("-") or "unknown"
    return f"{name}-{report['install'][:8]}"


def unpack(data: bytes, dest: Path) -> int:
    """Write the zip's known files. The content comes from outside: nothing else gets a path."""
    n = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in z.infolist():
            if not MEMBER.fullmatch(i.filename) or i.file_size > MAX_MEMBER:
                continue
            p = dest / i.filename
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(z.read(i))
            n += 1
    return n


def pull(url: str, token: str, out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    installs, mark = read_json(out / "installs.json"), out / "pulled.json"
    last, total = read_json(mark).get("last", 0), 0
    while True:
        page = json.loads(fetch(f"{url}/v1/reports?after={last}", token))
        for r in page["reports"]:
            folder = folder_for(r, installs)
            try:
                n = unpack(fetch(f"{url}/v1/reports/{int(r['id'])}", token), out / folder)
                print(f"{folder}: run {r['run']} (v{r['version']})" + ("" if n else ": no report files inside"))
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
                print(f"{folder}: run {r['run']} is unreadable ({e})")
            last, total = r["id"], total + 1
            mark.write_text(json.dumps({"last": last}), encoding="utf-8")
        if not page["more"]:
            return total


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--url", default=os.environ.get("GM_REPORT_URL") or REPORT_URL)
    a = ap.parse_args(argv)
    token = os.environ.get("GM_REPORT_TOKEN")
    if not a.url or not token:
        print("Set REPORT_URL in gm/version.py (or --url) and GM_REPORT_TOKEN.")
        return 1
    print(f"{pull(a.url.rstrip('/'), token, a.out)} new reports")
    return 0


if __name__ == "__main__":
    sys.exit(main())
