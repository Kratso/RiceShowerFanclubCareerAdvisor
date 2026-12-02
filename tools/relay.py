"""Optional: sit on CarrotJuicer's notify port, save every response, and forward
it to UmaLauncher so both tools keep working.

Use only if your CarrotBlender build POSTs to 127.0.0.1:17229 (Global) instead of
dumping files. Move UmaLauncher to another port (setting name: VERIFY), then:

    python tools/relay.py --save captures --forward http://127.0.0.1:4694

Thin wrapper around `capture.source.Relay`; to see the advice live as well, run
`python -m gm.serve --source relay --save captures --forward ...` instead.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capture.source import Relay  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=17229)
    ap.add_argument("--save", type=Path, default=Path("captures"))
    ap.add_argument("--forward")
    a = ap.parse_args()
    Relay(port=a.port, forward=a.forward, save=a.save).serve_forever()


if __name__ == "__main__":
    main()
