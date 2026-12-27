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
import time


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


def resume_events(folder: str | None, last: int = 60, max_age_h: float = 12) -> list:
    """Replay recent packets to restore the latest state, including the final skill shop.

    Search up to `last` responses for a run within `max_age_h` hours, then rebuild its
    event and race context so the panel can display it immediately after a restart.
    """
    if not folder:
        return []
    from pathlib import Path
    import msgpack
    from capture.source import SourceEvent, observe_choice, parse_packet
    def ns(p):
        try:
            return int(p.stem[:-1])
        except ValueError:
            return 0
    files = sorted(Path(folder).glob("*[RQ].msgpack"), key=ns)
    # Find this career's start. A chain can begin far earlier than the last
    # 60 responses. Stop at a different career or the end of the search window.
    run = None
    history = []
    responses = 0
    selection = False
    for f in reversed(files):
        if f.stem.endswith("Q"):
            history.append((f, None))
            continue
        if run is None and responses >= last and not selection:
            break
        responses += 1
        try:
            if time.time() - f.stat().st_mtime > max_age_h * 3600 and run is None:
                break
            packet = msgpack.unpackb(f.read_bytes(), raw=False, strict_map_key=False)
            body = packet.get("data", packet)
            context = (body.get("single_mode_start_common") or body.get("end_info")
                       or body.get("progress_info") or body.get("idle_single_mode_load_info") or body)
            chara = context.get("chara_info") or context.get("single_mode_chara_light") or {}
        except Exception:
            continue
        if any((body.get(k) or {}).get("factor_select_info_array") for k in
               ("single_mode_factor_select_common", "single_mode_factor_lottery_common")):
            selection = True
        if selection and "friend_support_card_data" in body and "succession_trained_chara_data" in body:
            break
        if "single_mode_finish_common" in body:
            if run is None:
                history.append((f, packet))
            break
        if chara:
            current = (chara.get("single_mode_chara_id"), chara.get("start_time"))
            if run is not None and any(a and b and a != b for a, b in zip(current, run)):
                break
            if any(current):
                run = tuple(a or b for a, b in zip(current, run or (None, None)))
        history.append((f, packet))
    found = None
    replay = None
    lineage = None
    career_id = ''
    additions = {}
    for f, packet in reversed(history):
        try:
            if packet is None:
                observe_choice(f.read_bytes())
                continue
            ev = parse_packet(packet, f.name)
        except Exception:       # noqa: BLE001  (a damaged file: skip it)
            continue
        # Room matches and Team Trials are often "skip" events for the career
        # panel. Keep their latest valid batch independently of career state.
        if ev.races and time.time() - f.stat().st_mtime <= max_age_h * 3600:
            replay = SourceEvent("skip", f.name, message="Restored race replay",
                                 at=f.stat().st_mtime, races=ev.races)
        if ev.agendas is not None and found and found.phase == "setup":
            found.agendas = ev.agendas
        if ev.veterans:
            additions.clear()
        for row in ev.added_veterans or []:
            if isinstance(row, dict) and isinstance(row.get("trained_chara_id"), int):
                additions[row["trained_chara_id"]] = row
        if ev.career_id:
            career_id = ev.career_id
        if ev.lineage:
            lineage = ev.lineage
        if ev.offers or ev.training:
            ev.lineage = lineage
            ev.career_id = career_id
            if ev.offers and ev.lottery_remaining and found and lineage and found.lineage == lineage:
                if found.kind == "state":
                    ev.offer_state = found.state
                elif found.offers and all(o in ev.offers for o in found.offers):
                    ev.offer_state = found.offer_state
                    ev.rank_score = ev.rank_score or found.rank_score
            ev.at = f.stat().st_mtime
            found = ev
        elif ev.phase == "idle" and ev.kind != "finish":
            found = None
            lineage = None
            career_id = ""
        elif ev.phase == "career" and ev.kind != "state":
            ev.at = f.stat().st_mtime
            found = ev
        elif ev.phase == "setup":
            lineage = None
            career_id = ""
            found = SourceEvent("skip", f.name, message="Career setup", at=f.stat().st_mtime,
                                phase="setup", rentals=ev.rentals, agendas=ev.agendas)
        elif ev.kind == "state":
            found = SourceEvent("state", f"resumed from {f.name}", ev.state, ev.message, f.stat().st_mtime,
                                lineage=lineage)
        elif ev.kind == "finish":           # a career that just ended: show its end screen again
            found = SourceEvent("finish", f"resumed from {f.name}", None, ev.message, f.stat().st_mtime, ev.finish, veterans=ev.veterans)
    if (found is None or time.time() - found.at > max_age_h * 3600
            or (found.kind == "state" and found.state.turn >= 78 and not found.state.final_phase)):
        return [replay] if replay else []
    if found.offers and additions:
        found.added_veterans = list(additions.values())
    if replay:
        found.races = replay.races
    return [found]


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
    app = create_app(source, a.config, a.targets, resume=resume_events(a.save), captures=a.save)
    print(f"gm-advisor panel: http://{a.host}:{a.port}   source: {source.describe()}")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
