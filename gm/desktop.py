"""gm-advisor as a desktop app (Milestone 10): the live panel as an overlay on the game.

    py -m gm.desktop                     # from a checkout: same files as `gm.serve`
    "Rice Shower Advisor.exe"                     # installed (packaging/build.ps1): per-user files

It starts the panel's server inside the program (CarrotBlender feed, saving to the captures
folder, like `py -m gm.serve --source carrotblender --save captures`) and shows it in a native
overlay window on top of the game (gm/overlay.py: follows the game window, opacity, fold,
hide/show hotkey; its place and settings are remembered in overlay.json).
With --tray, sign-in and setup wait for the game before starting the server and window.
Closing the game hides the window. Quitting the advisor stops everything.

Installed, the program folder is replaced on every update, so the files that change live in
%LOCALAPPDATA%\\GM Advisor (GM_HOME): config.yaml, data\\events.sqlite, captures\\, runs\\
(targets, reports), overlay.json and gm-advisor.log. The shipped data\\*.json are refreshed there
from the program on every start; events.sqlite is copied when missing and merged with the shipped
one after an update, and config.yaml is brought up to date with the shipped one, keeping the
user's own edits (gm/configupdate.py).

Options: --home DIR, --captures DIR, --port N (default 8765), --browser (no window: open the
panel in the default browser). If a panel already answers on the port, the window shows that one.
The packaged exe also runs a tool for the Reports tab's rebuild (--tool report.py ARGS) and
removes itself (--uninstall, gm/install.py).

Nothing here may import gm.* before GM_HOME is set: gm.paths reads it at import.
"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
APP = Path(__file__).resolve().parent.parent           # = gm.paths.APP
from gm.version import APP_NAME as TITLE, LEGACY_NAME
SIZE = (630, 920)                                      # the plain (error) window


def default_home() -> Path | None:
    if os.environ.get("GM_HOME"):
        return Path(os.environ["GM_HOME"])
    if FROZEN:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / LEGACY_NAME
    return None                                        # a checkout works in place


def seed(home: Path) -> None:
    """Copy the shipped data into the per-user folder (see the module docstring)."""
    (home / "data").mkdir(parents=True, exist_ok=True)
    for src in (APP / "data").iterdir():
        dst = home / "data" / src.name
        keep = src.suffix == ".sqlite"                 # grows with every rebuild: never overwrite
        if not dst.exists() or (not keep and src.stat().st_mtime > dst.stat().st_mtime):
            shutil.copy2(src, dst)
        elif keep:                                     # an update ships new odds / secret events: merge them in
            stamp = dst.with_suffix(".shipped")
            mtime = str(int(src.stat().st_mtime))
            if not stamp.exists() or stamp.read_text().strip() != mtime:
                from gm.eventdb import merge_shipped
                try:
                    merge_shipped(src, dst)
                    stamp.write_text(mtime)
                except Exception as e:                 # noqa: BLE001 – the app still runs on the old tables
                    print(f"could not merge the shipped {src.name}: {e}")
    from gm.configupdate import upgrade              # yaml only: safe before gm.paths
    try:
        line = upgrade(APP / "config.yaml", home)
        if line:
            print(line)
    except Exception as e:                             # noqa: BLE001 – the app still runs on the old file
        print(f"could not update config.yaml: {e}")
        if not (home / "config.yaml").exists():
            shutil.copy2(APP / "config.yaml", home / "config.yaml")


def std_streams(home: Path | None) -> None:
    """A windowed exe has no stdout / stderr: send them to gm-advisor.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log = open((home or APP) / "gm-advisor.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} start\n")
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


def run_tool(script: str, args: list[str]) -> None:
    """`--tool report.py ...`: run one of tools/ in this process (the Reports tab's rebuild).
    The caller reads the tool's output from a pipe, which a windowed exe does not attach to
    sys.stdout by itself."""
    import locale
    import runpy
    if sys.stdout is None and os.name == "nt":
        import ctypes
        import msvcrt
        for n, std in ((-11, "stdout"), (-12, "stderr")):
            h = ctypes.windll.kernel32.GetStdHandle(n)
            if h and h != -1:
                fd = msvcrt.open_osfhandle(h, os.O_WRONLY)
                setattr(sys, std, open(fd, "w", encoding=locale.getpreferredencoding(False),  # noqa: SIM115
                                       errors="replace", buffering=1))
    path = APP / "tools" / Path(script).name
    sys.argv = [str(path), *args]
    try:
        runpy.run_path(str(path), run_name="__main__")
    except Exception:           # noqa: BLE001  (uncaught, a windowed exe shows it in a popup over the game)
        import traceback
        traceback.print_exc()
        sys.exit(1)


def panel_at(port: int) -> bool:
    """True when a Rice Shower Advisor panel already answers on this port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1.5) as r:
            head = r.read(4096)
            return b"Rice Shower Advisor" in head or b"GM Advisor" in head
    except OSError:
        return False


def port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


BUSY = """<!doctype html><meta charset="utf-8"><body style="background:#0e1117;color:#e6e9ef;
font:15px/1.5 'Segoe UI',sans-serif;padding:24px"><h2>Rice Shower Advisor can't listen for the game</h2>
<p>{reason}</p>
<p>Close any other Advisor panels and UmaLauncher. If you use UmaLauncher, you can change its
CarrotBlender listening port to a different free port. Leave CarrotBlender sending to {udp}.</p>
<p>Restart Rice Shower Advisor.</p></body>"""


def start_server(port: int, captures: Path, udp: int = 17229):
    """The panel's server on a background thread; returns the uvicorn Server once it listens."""
    import uvicorn
    from gm.serve import build_source, resume_events
    from web.app import create_app
    captures.mkdir(parents=True, exist_ok=True)
    a = argparse.Namespace(source="carrotblender", path=None, save=str(captures), forward_udp=None,
                           relay_port=udp, forward=None)
    source = build_source(a)
    app = create_app(source, None, None, resume=resume_events(str(captures)), captures=str(captures))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None))
    # Bind the actual listener here so the desktop can report conflicts before
    # uvicorn starts. The lifespan's second start is idempotent and owns shutdown.
    source.start()
    threading.Thread(target=server.run, name="panel", daemon=True).start()
    for _ in range(300):
        if server.started:
            break
        time.sleep(0.05)
    print(f"gm-advisor panel: http://127.0.0.1:{port}   source: {source.describe()}   captures: {captures}")
    return server


class Api:
    """What the overlay's toolbar (web/index.html) calls through window.pywebview.api."""

    def __init__(self, overlay, base: str):
        self._ov, self._base, self._win = overlay, base, None

    def state(self) -> dict:
        return {"opacity": self._ov.s["opacity"], "compact": self._ov.s["compact"],
                "hotkey": self._ov.s.get("hotkey") or "", "hotkey_error": self._ov.hotkey_error}

    def set_opacity(self, v: float) -> None:
        self._ov.set_opacity(v)

    def set_compact(self, on: bool) -> None:
        self._ov.set_compact(on)

    def fit(self, h: int) -> None:
        self._ov.fit(h)

    def resize(self, w: int, h: int | None = None) -> None:
        self._ov.resize(w, h)

    def hide(self) -> None:
        self._ov.toggle(show=False)

    def quit(self) -> None:
        self._win.destroy()

    def open_external(self, path: str) -> None:
        import webbrowser
        webbrowser.open(self._base.rstrip("/") + "/" + path.lstrip("/"))

    def open_url(self, url: str) -> None:
        """The update notice's release page: only links into the app's GitHub repo."""
        import webbrowser
        from gm.update import REPO
        if url.startswith(f"https://github.com/{REPO}/"):
            webbrowser.open(url)


def show_window(url: str | None, home: Path, html: str | None = None, *, ov=None) -> bool:
    """The overlay window (WebView2) on top of the game; False when it cannot open.
    With `html` (an error page): a plain window instead."""
    try:
        import webview
    except ImportError as e:
        print(f"no native window ({e}): opening the browser")
        return False
    if html is not None:
        win = webview.create_window(TITLE, html=html, width=SIZE[0], height=360, background_color="#0e1117")
        if ov:
            def on_shown():
                ov.set_handle(win.native.Handle.ToInt64())
            win.events.shown += on_shown
    else:
        api = Api(ov, url)
        page = url + "?overlay=1" + ("&compact=1" if ov.s["compact"] else "")
        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        win = webview.create_window(TITLE, page, js_api=api, frameless=True, easy_drag=False, on_top=True,
                                    hidden=True, width=480, height=700, min_size=(200, 60),
                                    background_color="#0e1117", shadow=True)
        api._win = win

        def attach():
            win.events.before_show.wait(30)
            for _ in range(100):
                native = getattr(win, "native", None)
                if native is not None:
                    try:
                        ov.attach(native.Handle.ToInt64())
                        return
                    except Exception as e:      # noqa: BLE001
                        print(f"overlay: {e}")
                time.sleep(0.1)
            print("overlay: no window handle")
        threading.Thread(target=attach, daemon=True).start()
    try:
        webview.start(icon=str(APP / "packaging" / "gm_advisor.ico"),
                      storage_path=str(home / "webview"), private_mode=False)
    except Exception as e:      # noqa: BLE001  (no WebView2 runtime, ...)
        print(f"native window failed ({type(e).__name__}: {e}): opening the browser")
        return False
    return True


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--tool"] and len(argv) >= 2:
        return run_tool(argv[1], argv[2:])
    if argv[:1] == ["--setup-game"]:                   # Start menu: Rice Shower Advisor - set up CarrotBlender
        from gm.gamesetup import interactive, setup_probe
        from gm.install import message
        interactive(message, quiet_if_ready=False)
        setup_probe(message, quiet_if_ready=False)
        return
    if argv[:1] == ["--uninstall"]:                    # Settings > Apps > Rice Shower Advisor > Uninstall
        from gm.install import uninstall
        uninstall()
        return
    ap = argparse.ArgumentParser(prog="gm-advisor", description="gm-advisor desktop app")
    ap.add_argument("--home", type=Path, help="folder for config, data, captures and runs")
    ap.add_argument("--captures", type=Path, help="where packets are saved and reports rebuilt from")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--browser", action="store_true", help="open the default browser instead of a window")
    ap.add_argument("--tray", action="store_true", help="wait in the Windows tray until the game opens")
    ap.add_argument("--relay-port", type=int, default=17229, help="CarrotBlender's UDP port (default 17229)")
    a = ap.parse_args(argv)

    home = a.home or default_home()
    if home is not None:
        home = home.resolve()
        os.environ["GM_HOME"] = str(home)               # before any gm.* import (gm.paths)
        home.mkdir(parents=True, exist_ok=True)
    std_streams(home)                                   # first, so seed()'s lines reach gm-advisor.log
    root = home or APP
    if a.browser or os.name != "nt":
        a.browser = True
        return run_panel(a, root, home)

    from gm.overlay import Overlay, already_running
    from gm.tray import Tray
    if already_running(show=not a.tray):
        print("Rice Shower Advisor already runs")
        return
    ov = Overlay(root / "overlay.json", tray=a.tray)
    tray = Tray(ov)
    try:
        tray.start()
        if ov.wait_for_game():
            run_panel(a, root, home, ov)
    finally:
        ov.close()
        tray.close()


def run_panel(a, root: Path, home: Path | None, ov=None) -> None:
    if home is not None:
        seed(home)
    if ov and ov.stop.is_set():
        return
    captures = (a.captures or root / "captures").resolve()

    port, server = a.port, None
    if panel_at(port):
        print(f"a panel already runs on port {port}: showing it")
    else:
        if not port_free(port):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
        try:
            server = start_server(port, captures, a.relay_port)
        except OSError as exc:
            import errno
            if exc.errno == errno.EADDRINUSE:
                reason = f"Another program is using CarrotBlender's UDP port {a.relay_port}."
            elif getattr(exc, "winerror", None) == 10013:
                reason = f"Windows denied access to UDP port {a.relay_port}. Another program may have reserved it."
            else:
                raise
            msg = BUSY.format(udp=a.relay_port, reason=reason)
            print(reason)
            if a.browser or not show_window(None, root, html=msg, ov=ov):
                sys.exit(reason + " Close UmaLauncher or other Advisor panels and restart the advisor.")
            return
    url = f"http://127.0.0.1:{port}/"

    if ov and ov.stop.is_set():
        if server is not None:
            server.should_exit = True
        return
    if a.browser or not show_window(url, root, ov=ov):
        import webbrowser
        webbrowser.open(url)
        if server is not None:
            try:
                while not server.should_exit and not (ov and ov.stop.is_set()):
                    time.sleep(1)
            except KeyboardInterrupt:
                pass
    if server is not None:
        server.should_exit = True


if __name__ == "__main__":
    main()
