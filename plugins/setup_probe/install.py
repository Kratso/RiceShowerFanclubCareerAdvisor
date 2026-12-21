"""Install only the optional setup probe. Never edit a running game's configuration."""
import argparse
import ctypes
import json
from pathlib import Path
import os
import shutil
import subprocess
import time

DLL = "RiceSetupProbe.dll"
ENTRY = "hachimi\\" + DLL


def change(game, source, remove=False, *, upgrade=False):
    cfg = game / "hachimi" / "config.json"
    target = cfg.parent / DLL
    original = cfg.read_bytes()
    settings = json.loads(original.decode("utf-8-sig"))
    libraries = settings.setdefault("load_libraries", [])
    if not isinstance(libraries,list) or not all(isinstance(s,str) for s in libraries):
        raise ValueError("Invalid Hachimi load_libraries. No changes made.")
    def ours(s):
        return s.replace("/", "\\").casefold() == ENTRY.casefold()
    if remove:
        settings["load_libraries"] = [s for s in libraries if not ours(s)]
    elif not any(map(ours,libraries)):
        libraries.append(ENTRY)
    if not remove and not source.is_file():
        raise FileNotFoundError(source)
    replacing = target.exists() and (not source.exists() or target.read_bytes()!=source.read_bytes())
    if replacing and (remove or not upgrade or not any(map(ours,libraries))):
        raise RuntimeError("Existing DLL differs. Remove it with its original uninstaller first.")
    changed = settings != json.loads(original.decode("utf-8-sig"))
    if changed:
        backup = cfg.with_name(f"config.json.before-setup-probe-{time.time_ns()}.bak")
        with backup.open("xb") as f:
            f.write(original)
        print("Saved",backup)
    saved = None
    if replacing:
        saved = target.with_name(f"{DLL}.{time.time_ns()}.bak")
        shutil.copy2(target, saved)
    created = False
    try:
        if replacing:
            staged = target.with_name(f"{DLL}.{time.time_ns()}.tmp")
            try:
                shutil.copy2(source, staged)
                os.replace(staged, target)
            finally:
                staged.unlink(missing_ok=True)
        if not remove and not target.exists():
            with target.open("xb") as dst, source.open("rb") as src:
                created = True
                shutil.copyfileobj(src,dst)
        if changed:
            tmp = cfg.with_name(f"config.json.setup-probe-{time.time_ns()}.tmp")
            with tmp.open("x", encoding="utf-8") as f:
                json.dump(settings,f,ensure_ascii=False,indent=2)
            if cfg.read_bytes()!=original:
                raise RuntimeError("Config changed during installation. Please retry.")
            os.replace(tmp,cfg)
    except Exception:
        if saved and target.read_bytes()!=saved.read_bytes():
            os.replace(saved,target)
        if created:
            target.unlink(missing_ok=True)
        raise
    if remove and target.exists():
        target.unlink()
    print("Probe removed." if remove else "Probe installed. Open the advisor and start the game normally.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("game",type=Path)
    parser.add_argument("--remove",action="store_true")
    args = parser.parse_args()
    exe = "UmamusumePrettyDerby.exe"
    if not (args.game/exe).is_file():
        raise SystemExit("Check your Steam game directory.")
    processes = subprocess.check_output(["tasklist","/FI","IMAGENAME eq "+exe,"/FO","CSV","/NH"])
    if exe.lower().encode() in processes.lower():
        raise SystemExit("Close Umamusume first. No changes made.")
    if not args.remove:
        warning = ("This experimental Hachimi plugin runs inside Umamusume. Mods can cause crashes "
                   "or account penalties. Install the setup diagnostic and back up the plugin list?")
        if ctypes.windll.user32.MessageBoxW(None,warning,"Rice setup diagnostic",0x134)!=6:
            raise SystemExit("Cancelled.")
    build = Path(__file__).resolve().parents[2] / "build"
    source = build / "setup_probe" / DLL
    if args.remove:
        target = args.game / "hachimi" / DLL
        race = build / "probe-race" / DLL
        if target.is_file() and race.is_file() and target.read_bytes() == race.read_bytes():
            source = race
    change(args.game, source, args.remove)


if __name__=="__main__":
    main()
