"""Run the live advice panel.

    py -m gm.serve --source json examples\\turn_classic_june.json
    py -m gm.serve --source json examples\\                 # newest / last-edited file in a folder
    py -m gm.serve --source dump <CarrotJuicer dump dir>
    py -m gm.serve --source carrotblender [--save captures] [--forward-udp 17230]   # Steam Global
    py -m gm.serve --source relay [--forward http://127.0.0.1:17230] [--save captures]

Then open http://127.0.0.1:8765 (put it on a second monitor).
"""
from __future__ import annotations

import argparse
import sys


def build_source(a: argparse.Namespace):
    from capture.source import CarrotBlenderUdp, DumpDirWatcher, JsonReplay, Relay
    if a.source == "json":
        if not a.path:
            sys.exit("--source json needs a state JSON file or folder")
        return JsonReplay(a.path)
    if a.source == "dump":
        if not a.path:
            sys.exit("--source dump needs the dump folder")
        return DumpDirWatcher(a.path)
    if a.source == "carrotblender":
        return CarrotBlenderUdp(port=a.relay_port, save=a.save, forward_udp=a.forward_udp)
    return Relay(port=a.relay_port, forward=a.forward, save=a.save)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="py -m gm.serve", description="gm-advisor live panel")
    ap.add_argument("--source", choices=["json", "dump", "carrotblender", "relay"], default="json")
    ap.add_argument("path", nargs="?", help="state JSON file/folder (json) or dump folder (dump)")
    ap.add_argument("--config", help="config.yaml (re-read on every new state)")
    ap.add_argument("--targets", help="target overrides JSON (default: config targets.store, runs/targets.json)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--forward", help="relay: forward every packet to this URL (UmaLauncher)")
    ap.add_argument("--save", help="relay/carrotblender: save every decoded packet to this folder")
    ap.add_argument("--forward-udp", type=int, help="carrotblender: re-send raw datagrams to this local UDP port (UmaLauncher)")
    ap.add_argument("--relay-port", type=int, default=17229, help="default 17229 (Global companion feed)")
    a = ap.parse_args(argv)

    try:
        import uvicorn
        from web.app import create_app
    except ImportError as e:
        sys.exit(f"{e}. Run: pip install -r requirements.txt")

    source = build_source(a)
    app = create_app(source, a.config, a.targets)
    print(f"gm-advisor panel: http://{a.host}:{a.port}   source: {source.describe()}")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
